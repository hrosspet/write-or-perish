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
            hasNone = (error as? APIError)?.isNotFound == true
            draft = nil
        }
    }

    /// Queues `content` (the form only calls this with non-blank text).
    func save(_ content: String) {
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
        do {
            let saved: Draft = try await api.post(APIPath.drafts, json: .object(body))
            lastSaved = saved.updatedAt ?? Date()
            savedId = saved.id
            if pending == content { pending = nil }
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
        guard pending != nil else { return }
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

    /// Whether text is waiting to be saved.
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
                if self.pending != nil && !self.isSaving { await self.flush() }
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
