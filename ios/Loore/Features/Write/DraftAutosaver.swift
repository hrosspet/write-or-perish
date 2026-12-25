import Foundation
import Observation
import UIKit

/// Server drafts for the writing form (port of `hooks/useDraft.js`, map D §4.3):
/// one draft per `(user, node_id)` for edits or `(user, parent_id)` for new
/// entries. Typing saves after a 1 s pause; a 3 s interval also flushes;
/// one save at a time; a failed save is retried on the next tick.
/// When the form leaves the screen or the app goes to the background, the
/// pending text is saved at once (`suspend()`, `flushInBackground()`).
@MainActor
@Observable
final class DraftAutosaver {
    private(set) var draft: Draft?
    private(set) var isLoaded = false
    private(set) var lastSaved: Date?
    private(set) var isSaving = false
    /// The server said at `load` that this place has no draft. False when it could not be asked.
    @ObservationIgnored private(set) var hasNone = false

    @ObservationIgnored private let nodeId: Int?
    @ObservationIgnored private let parentId: Int?
    /// An edit: the entry's text the form works on, sent with each save
    /// (#799). The server keeps one draft row per such text and marks one
    /// whose text is no longer the entry's as older than the entry, so a form
    /// opened again offers it instead of loading it. The form sets it to the
    /// entry's current text once it has read it (#799 review).
    @ObservationIgnored var base: String? {
        didSet { if nodeId == nil { base = nil } }
    }
    /// The row this form's text is saved in (the loaded draft's, then each
    /// save's answer): "Discard draft" next to a kept older edit deletes only
    /// it (#766).
    @ObservationIgnored private(set) var savedId: Int?
    /// What the person chose by hand for this draft (A.245): every save carries it, also what
    /// the draft brought, as another device may have deleted the row meanwhile.
    @ObservationIgnored private(set) var chosen = ChosenSettings()
    /// This form's draft text: what a setting chosen without typing is saved with. nil: the
    /// form has no draft, and there is nothing to keep yet.
    @ObservationIgnored private var text: String?
    /// The row a save goes into may hold a choice that isn't this form's: its draft was
    /// discarded or sent here (and that DELETE may have failed), or it could not be read. A
    /// save then says null for what was not chosen; left out, the server keeps what it has.
    @ObservationIgnored private var clearsUnchosen = false
    /// The recording whose text is still to come into the form (A.245, point 6): there may be no
    /// text to save a choice with, so the recording's own draft takes it, and has it when its text
    /// is taken up later, here or in another form.
    private struct Recording {
        /// nil until `/streaming/init` has answered.
        var sessionId: String?
        /// A setting was chosen for its text.
        var chosen = false
        /// The settings it has, once it ended without its text (`recordingFailed`).
        var has: ChosenSettings?
    }
    @ObservationIgnored private var recording: Recording?
    @ObservationIgnored private let recordingSettings: RecordingSettings
    @ObservationIgnored private let api: APIClient
    @ObservationIgnored private var pending: String?
    @ObservationIgnored private var debounceTask: Task<Void, Never>?
    @ObservationIgnored private var intervalTask: Task<Void, Never>?
    /// The save in flight (one at a time).
    @ObservationIgnored private var inFlight: Task<Void, Never>?
    @ObservationIgnored let debounceDelay: TimeInterval
    @ObservationIgnored let autoSaveInterval: TimeInterval

    init(api: APIClient, nodeId: Int?, parentId: Int?, base: String? = nil,
         debounceDelay: TimeInterval = 1, autoSaveInterval: TimeInterval = 3,
         recordingSettings: RecordingSettings? = nil) {
        self.api = api
        self.recordingSettings = recordingSettings ?? RecordingSettings()
        self.nodeId = nodeId
        self.parentId = parentId
        self.base = nodeId == nil ? nil : base
        self.debounceDelay = debounceDelay
        self.autoSaveInterval = autoSaveInterval
    }

    private var query: [URLQueryItem] {
        var items: [URLQueryItem] = []
        if let nodeId { items.append(URLQueryItem(name: "node_id", value: String(nodeId))) }
        if let parentId { items.append(URLQueryItem(name: "parent_id", value: String(parentId))) }
        return items
    }

    /// `GET /api/drafts/?…` (404 = no draft). Starts the flush interval.
    func load() async {
        defer { isLoaded = true }
        startInterval()
        do {
            let loaded: Draft = try await api.get(APIPath.drafts, query: query)
            if let recording = loaded.sessionId, VoiceRecorder.hasInHand(recording) { return }
            draft = loaded
            lastSaved = loaded.updatedAt
            savedId = loaded.id
        } catch {
            hasNone = (error as? APIError)?.isNotFound == true
            draft = nil
            if case .server(status: 404, _)? = error as? APIError {} else { clearsUnchosen = true }
        }
    }

    // MARK: The settings chosen for the draft (A.245)

    /// The person chose a setting: saved at once with the draft's text, and with a recording
    /// whose text is still to come. Without either the first text takes it along.
    /// - Parameter held: the recording whose text is in the form. An earlier choice that is still
    ///   on its way there must not be the last to arrive, so this one follows it.
    func choose(_ settings: ChosenSettings, held: String? = nil) {
        chosen = settings
        if recording != nil {
            recording?.chosen = true
            // One without its text: the choice may be for another text, typed or recorded next. A
            // stricter one is for it too, a more open one never.
            let its = recording?.has.map { settings.stricter(than: $0) } ?? settings
            if let has = recording?.has { recording?.has = its.after(has) }
            if its != ChosenSettings(), let sessionId = recording?.sessionId {
                recordingSettings.save(its, for: sessionId, api: api)
            }
        } else if let held, recordingSettings.isOnTheWay(held) {
            recordingSettings.save(settings, for: held, api: api)
        }
        if let text {
            save(text)
            Task { await flush() }
        }
    }

    /// The form shows a draft (`text` nil: a recording whose text is still to come): what was
    /// chosen for it comes along. A choice made in the form before wins, and is saved with it.
    func take(_ settings: ChosenSettings, with text: String?) {
        let both = chosen.after(settings)
        guard let text else { return chosen = both }
        self.text = text
        if both == settings { chosen = settings } else { choose(both) }
    }

    /// "Discard draft" and Send: nothing of the draft is saved again, its choice included.
    /// - Parameter keepsChoice: a recording goes on whose text is still to come into the form:
    ///   what was chosen is for that too.
    func forget(keepsChoice: Bool = false) {
        pending = nil
        debounceTask?.cancel()
        text = nil
        if keepsChoice { return }
        chosen = ChosenSettings()
        clearsUnchosen = true
        recording?.chosen = false
    }

    /// Record was pressed, or a recording's text (`sessionId`) is being recovered. `unsaved`:
    /// chosen in the form before, and not in its draft.
    func recordingStarts(_ sessionId: String? = nil, unsaved: ChosenSettings? = nil) {
        recording = Recording(sessionId: sessionId)
        if let sessionId, let unsaved { recordingSettings.save(unsaved, for: sessionId, api: api) }
    }

    /// `/streaming/init` has answered; a choice made since the press goes out now.
    func recordingStarted(_ sessionId: String) {
        recording?.sessionId = sessionId
        if recording?.chosen == true { recordingSettings.save(chosen, for: sessionId, api: api) }
    }

    /// The recording's text is in the form, or the form lets go of it: it goes on on another
    /// device, holds nothing, was left behind, sent or discarded. What was chosen for it until now
    /// still arrives; what is chosen from now on is for the form's text.
    func recordingEnds(_ sessionId: String? = nil) {
        if sessionId == nil || recording?.sessionId == sessionId { recording = nil }
    }

    /// The recording ended without its text. If it began, Loore has it, and its text may still
    /// come, here or in the next form: what is chosen from now on is for it too, where that is
    /// stricter than what it has (`shown`: what the form shows now).
    func recordingFailed(_ shown: ChosenSettings) {
        if recording?.sessionId == nil { recording = nil } else { recording?.has = shown }
    }

    /// Queues `content` (the form only calls this with non-blank text).
    func save(_ content: String) {
        text = content
        pending = content
        debounceTask?.cancel()
        debounceTask = Task { [weak self, debounceDelay] in
            try? await Task.sleep(nanoseconds: UInt64(debounceDelay * 1_000_000_000))
            guard !Task.isCancelled else { return }
            await self?.flush()
        }
    }

    /// Saves the pending content now. A save already in flight is awaited
    /// first, then whatever is still pending is saved.
    func flush() async {
        while let running = inFlight { await running.value }
        guard let content = pending else { return }
        let save = Task {
            await self.post(content)
            self.inFlight = nil
        }
        inFlight = save
        await save.value
    }

    private func post(_ content: String) async {
        isSaving = true
        defer { isSaving = false }
        var body: [String: JSONValue] = ["content": .string(content)]
        body["node_id"] = .optional(nodeId)
        body["parent_id"] = .optional(parentId)
        if let base { body["base_content"] = .string(base) }
        let sent = chosen
        for (field, value) in [("privacy_level", sent.privacy?.rawString), ("ai_usage", sent.aiUsage?.rawString)] {
            if let value { body[field] = .string(value) } else if clearsUnchosen { body[field] = .null }
        }
        do {
            let saved: Draft = try await api.post(APIPath.drafts, json: .object(body))
            lastSaved = saved.updatedAt ?? Date()
            savedId = saved.id
            // A letter typed or a setting chosen meanwhile is still to be saved.
            if pending == content && chosen == sent { pending = nil }
        } catch {
            // Kept pending: the next interval tick (or the next flush) retries.
        }
    }

    /// The form left the screen (a tab switch, a screen pushed over it, a sheet
    /// swiped down): save what is pending now and stop the timers until `resume()`.
    func suspend() async {
        debounceTask?.cancel()
        intervalTask?.cancel()
        intervalTask = nil
        await flush()
    }

    /// The form is on screen again: restart the retry interval.
    func resume() {
        if intervalTask == nil { startInterval() }
    }

    /// The app is going to the background: save what is pending inside a
    /// background task, so iOS does not suspend the app mid-save. A choice on its
    /// way to a recording gets the time too.
    func flushInBackground() {
        guard hasPendingChanges || !recordingSettings.isEmpty else { return }
        let application = UIApplication.shared
        final class Token { var id = UIBackgroundTaskIdentifier.invalid }
        let token = Token()
        token.id = application.beginBackgroundTask(withName: "loore.draft-save") {
            application.endBackgroundTask(token.id)
            token.id = .invalid
        }
        Task {
            await flush()
            await recordingSettings.arrived()
            if token.id != .invalid {
                application.endBackgroundTask(token.id)
                token.id = .invalid
            }
        }
    }

    var hasPendingChanges: Bool { pending != nil }

    /// `DELETE /api/drafts/?…` after a send, a transcription or "Discard draft".
    func delete() async {
        pending = nil
        debounceTask?.cancel()
        // A save already on its way (the debounce fired while Send waited for
        // the server) could land after the DELETE and bring the draft back.
        while let running = inFlight { await running.value }
        _ = try? await api.delete(APIPath.drafts, query: query, as: EmptyResponse.self)
        draft = nil
        lastSaved = nil
        savedId = nil
    }

    /// After an edit's Save (#799 review): this form's own row and the older
    /// edit it showed (`shownId`). A row the form never showed (another
    /// device's unsaved edit of the entry) stays, to be offered next time.
    func deleteShown(also shownId: Int?) async {
        pending = nil
        debounceTask?.cancel()
        while let running = inFlight { await running.value }
        let ids = Array(Set([savedId, shownId].compactMap { $0 })).sorted()
        if !ids.isEmpty {
            _ = try? await api.delete(APIPath.drafts,
                                      query: query + ids.map { URLQueryItem(name: "draft_id", value: String($0)) },
                                      as: EmptyResponse.self)
        }
        draft = nil
        lastSaved = nil
        savedId = nil
    }

    /// "Discard draft" while an older edit is kept beside this form's text
    /// (#766): only this form's own row goes; the older edit stays on offer.
    func deleteOwn(keeping keptId: Int) async {
        pending = nil
        debounceTask?.cancel()
        while let running = inFlight { await running.value }
        if let savedId, savedId != keptId { await deleteRow(savedId) }
        draft = nil
        lastSaved = nil
        savedId = nil
    }

    /// `DELETE /api/drafts/?…&draft_id=`: one row of this place (an older
    /// edit the person discards or used, #766).
    func deleteRow(_ id: Int) async {
        _ = try? await api.delete(APIPath.drafts, query: query + [URLQueryItem(name: "draft_id", value: String(id))],
                                  as: EmptyResponse.self)
    }

    private func startInterval() {
        intervalTask?.cancel()
        intervalTask = Task { [weak self, autoSaveInterval] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: UInt64(autoSaveInterval * 1_000_000_000))
                guard !Task.isCancelled, let self else { return }
                if self.hasPendingChanges && !self.isSaving { await self.flush() }
            }
        }
    }

    /// "just now" / "Nm ago" / "Nh ago" (computed when shown, not a live clock).
    static func timeAgo(_ date: Date, now: Date = Date()) -> String {
        let seconds = Int(now.timeIntervalSince(date))
        if seconds < 60 { return "just now" }
        let minutes = seconds / 60
        if minutes < 60 { return "\(minutes)m ago" }
        return "\(minutes / 60)h ago"
    }
}
