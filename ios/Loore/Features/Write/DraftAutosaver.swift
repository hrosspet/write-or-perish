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
    /// A recording of this place that waits for the person (`find`), when the form opened.
    private(set) var recordingOnOffer: InterruptedDraft?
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
        /// Where its text may not come into this form (it is being recovered, or ended without its
        /// text): the settings its own draft has, and what holds where that has none.
        var has: ChosenSettings?
        var start = ChosenSettings()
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

    /// Asks for this place's draft when the form opens. Starts the flush interval.
    func load() async {
        defer { isLoaded = true }
        startInterval()
        do {
            let found = try await find()
            recordingOnOffer = found.recording
            if let draft = found.draft { hold(draft) }
        } catch {
            hasNone = (error as? APIError)?.isNotFound == true
            draft = nil
            clearsUnchosen = true
        }
    }

    /// What the server has for this place now, `GET /api/drafts/?…` (404: no draft): text for the
    /// box, and a recording that waits for the person, whose text so far is not loaded as if it
    /// were all of it (#389, A.247): what was typed before it is (#1027). The device's key says
    /// which recordings are this phone's. One that this phone records or still sends is left alone.
    func find() async throws -> (draft: Draft?, recording: InterruptedDraft?) {
        let query = query + [URLQueryItem(name: "device_key", value: RecordingDevice.key)]
        do {
            let found: Draft = try await api.get(APIPath.drafts, query: query)
            let isInHand = found.sessionId.map(VoiceRecorder.hasInHand) ?? false
            return (isInHand || found.isUnfinishedRecording ? await typedBefore(query) : found,
                    found.recordingOnOffer.flatMap { VoiceRecorder.hasInHand($0.sessionId) ? nil : $0 })
        } catch APIError.server(status: 404, body: let body) {
            return (nil, InterruptedDraft(heldElsewhere: body?.extra["live_elsewhere"]))
        }
    }

    /// The text that lies under the recording `find` was answered. The server names it only to a
    /// form that names itself (docs/DRAFTS.md). This form's other requests don't do that, so that
    /// they mean the drafts it was given.
    private func typedBefore(_ query: [URLQueryItem]) async -> Draft? {
        // Nothing is recorded into an edit.
        guard nodeId == nil else { return nil }
        let form = URLQueryItem(name: "form_key", value: UUID().uuidString)
        let answer: Draft? = try? await api.get(APIPath.drafts, query: query + [form])
        return answer?.olderDraft.map(Draft.init(typed:))
    }

    /// `draft` is the form's now.
    func hold(_ draft: Draft) {
        self.draft = draft
        lastSaved = draft.updatedAt
        savedId = draft.id
    }

    // MARK: The settings chosen for the draft (A.245)

    /// The person chose a setting: saved at once with the draft's text, and with a recording
    /// whose text is still to come. Without either the first text takes it along.
    /// - Parameters:
    ///   - new: only what was chosen now.
    ///   - held: the recording whose text is in the form. An earlier choice that is still on
    ///     its way there must not be the last to arrive, so this one follows it.
    func choose(_ new: ChosenSettings, held: String? = nil) {
        chosen = new.after(chosen)
        if let held = recording {
            recording?.chosen = true
            // One whose text may not come: the choice may be for another text, typed or recorded
            // next. A stricter one is for it too, a more open one never.
            let its = held.has.map { new.stricter(than: $0.after(held.start)) } ?? chosen
            if let has = held.has { recording?.has = its.after(has) }
            if its != ChosenSettings(), let sessionId = held.sessionId {
                recordingSettings.save(its, for: sessionId, api: api)
            }
        } else if let held, recordingSettings.isOnTheWay(held) {
            recordingSettings.save(chosen, for: held, api: api)
        }
        saveChosen()
    }

    /// The draft's text with what is chosen for it now.
    private func saveChosen() {
        guard let text else { return }
        save(text)
        Task { await flush() }
    }

    /// A text comes into the form, a draft's or a recording's, and with it the settings the form
    /// has from here on.
    /// - Parameters:
    ///   - text: the draft's; nil: a recording's, which the form saves itself.
    ///   - saved: what the server has for the form's text. Something else is saved at once.
    func take(_ settings: ChosenSettings, with text: String?, saved: ChosenSettings) {
        if let text { self.text = text }
        chosen = settings
        if settings != saved { saveChosen() }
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

    /// Record was pressed.
    func recordingStarts() { recording = Recording() }

    /// A recording that waited here is being turned into text for this form. It gets the form's
    /// settings with that text; what was chosen here is for it at once where it is stricter.
    /// - Parameters:
    ///   - has: the settings its own draft has.
    ///   - start: what the form shows where nothing was chosen.
    func recoveryStarts(_ sessionId: String, has: ChosenSettings, start: ChosenSettings) {
        let stricter = chosen.stricter(than: has.after(start))
        recording = Recording(sessionId: sessionId, has: stricter.after(has), start: start)
        if stricter != ChosenSettings() { recordingSettings.save(stricter, for: sessionId, api: api) }
    }

    /// What the draft of a recording that this form asked for its text has by now.
    func settings(of sessionId: String) -> ChosenSettings? {
        recording?.sessionId == sessionId ? recording?.has : nil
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
    /// stricter than what it has.
    /// - Parameter shown: what the form shows now, and dictated with.
    func recordingFailed(_ shown: ChosenSettings) {
        guard recording?.sessionId != nil else { return recording = nil }
        if recording?.has == nil { recording?.has = shown }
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
