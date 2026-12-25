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
    /// A recording whose text is still to come (A.245, point 6): there may be no text to save a
    /// choice with, so the recording's own draft takes it, and has it when its text is taken up
    /// later, here or in another form.
    private struct Recording {
        /// nil until `/streaming/init` has answered.
        var sessionId: String?
        /// Chosen for its text, and not in its draft yet.
        var unsaved: ChosenSettings?
        /// The form waits for its text, so a later choice is for it too.
        var awaited = true
        /// A choice is to be sent, and can be.
        var isWaiting: Bool { sessionId != nil && unsaved != nil }
    }
    /// At most one is awaited. The others the form has let go of; they stay until what was
    /// chosen for them has gone out.
    @ObservationIgnored private var recordings: [Recording] = []
    @ObservationIgnored private let api: APIClient
    @ObservationIgnored private var pending: String?
    @ObservationIgnored private var debounceTask: Task<Void, Never>?
    @ObservationIgnored private var intervalTask: Task<Void, Never>?
    /// The save in flight (one at a time).
    @ObservationIgnored private var inFlight: Task<Void, Never>?
    @ObservationIgnored let debounceDelay: TimeInterval
    @ObservationIgnored let autoSaveInterval: TimeInterval

    init(api: APIClient, nodeId: Int?, parentId: Int?, base: String? = nil,
         debounceDelay: TimeInterval = 1, autoSaveInterval: TimeInterval = 3) {
        self.api = api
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
            draft = nil
            if case .server(status: 404, _)? = error as? APIError {} else { clearsUnchosen = true }
        }
    }

    // MARK: The settings chosen for the draft (A.245)

    /// The person chose a setting: saved at once with the draft's text, and with a recording
    /// whose text is still to come. Without either the first text takes it along.
    func choose(_ settings: ChosenSettings) {
        chosen = settings
        if let at = awaited() { recordings[at].unsaved = settings }
        if let text { save(text) }
        if hasPendingChanges { Task { await flush() } }
    }

    /// The form shows a draft (`text` nil: a recording whose text is still to come): what was
    /// chosen for it comes along. A choice made in the form before wins, and is saved with it.
    func take(_ settings: ChosenSettings, with text: String?) {
        let both = ChosenSettings(privacy: chosen.privacy ?? settings.privacy, aiUsage: chosen.aiUsage ?? settings.aiUsage)
        guard let text else { return chosen = both }
        self.text = text
        if both == settings { chosen = settings } else { choose(both) }
    }

    /// "Discard draft" and Send: nothing of the draft is saved again, its choice included.
    func forget() {
        pending = nil
        debounceTask?.cancel()
        text = nil
        chosen = ChosenSettings()
        clearsUnchosen = true
        if let at = awaited() { recordings[at].unsaved = nil }
    }

    /// The recording the form waits for (nil: whichever it is).
    private func awaited(_ sessionId: String? = nil) -> Int? {
        recordings.firstIndex { $0.awaited && (sessionId == nil || $0.sessionId == sessionId) }
    }

    /// Record was pressed, or a recording's text (`sessionId`) is being recovered. `unsaved`:
    /// chosen in the form before, and not in its draft.
    func recordingStarts(_ sessionId: String? = nil, unsaved: ChosenSettings? = nil) {
        recordingLeaves()
        recordings.append(Recording(sessionId: sessionId, unsaved: unsaved))
        if hasPendingChanges { Task { await flush() } }
    }

    /// `/streaming/init` has answered; a choice made since the press goes out now.
    func recordingStarted(_ sessionId: String) {
        if let at = awaited() { recordings[at].sessionId = sessionId }
        if hasPendingChanges { Task { await flush() } }
    }

    /// The recording's text is in the form, or was sent or discarded: a choice goes with the
    /// text from now on, also one still waiting.
    func recordingEnds(_ sessionId: String? = nil) {
        if let at = awaited(sessionId) { recordings.remove(at: at) }
    }

    /// The recording ends for this form without a text: it failed, goes on on another device or
    /// was left behind. What was chosen for it until now still goes to its draft; what is chosen
    /// from now on is for the form's next text.
    func recordingLeaves(_ sessionId: String? = nil) {
        guard let at = awaited(sessionId) else { return }
        recordings[at].awaited = false
        if !recordings[at].isWaiting { recordings.remove(at: at) }
        if hasPendingChanges { Task { await flush() } }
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
        guard hasPendingChanges else { return }
        let content = pending
        let save = Task {
            if let content { await self.post(content) }
            await self.postRecordingSettings()
            self.inFlight = nil
        }
        inFlight = save
        await save.value
    }

    /// Every setting chosen for a recording's text so far, to the recording's own draft.
    private func postRecordingSettings() async {
        for recording in recordings {
            guard let sessionId = recording.sessionId, let settings = recording.unsaved else { continue }
            var body: [String: JSONValue] = [:]
            if let privacy = settings.privacy { body["privacy_level"] = .string(privacy.rawString) }
            if let aiUsage = settings.aiUsage { body["ai_usage"] = .string(aiUsage.rawString) }
            do {
                let _: EmptyResponse = try await api.post(APIPath.streamingSettings(sessionId), json: .object(body))
            } catch {
                // Refused (404: it is an entry already, was discarded, or the server is older): not
                // sent again, the choice goes with the next save of the text. No answer or a server
                // error: the next interval tick tries again.
                guard let status = (error as? APIError)?.status, (400..<500).contains(status) else { continue }
            }
            // One chosen meanwhile is still to be sent.
            guard let at = recordings.firstIndex(where: { $0.sessionId == sessionId && $0.unsaved == settings }) else { continue }
            recordings[at].unsaved = nil
            if !recordings[at].awaited { recordings.remove(at: at) }
        }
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
    /// background task, so iOS does not suspend the app mid-save.
    func flushInBackground() {
        guard hasPendingChanges else { return }
        let application = UIApplication.shared
        final class Token { var id = UIBackgroundTaskIdentifier.invalid }
        let token = Token()
        token.id = application.beginBackgroundTask(withName: "loore.draft-save") {
            application.endBackgroundTask(token.id)
            token.id = .invalid
        }
        Task {
            await flush()
            if token.id != .invalid {
                application.endBackgroundTask(token.id)
                token.id = .invalid
            }
        }
    }

    /// Whether text is waiting to be saved, or a choice to go to a recording's draft.
    var hasPendingChanges: Bool { pending != nil || recordings.contains(where: \.isWaiting) }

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
