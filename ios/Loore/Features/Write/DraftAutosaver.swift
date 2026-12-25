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
    /// What holds here where nothing was chosen: the account's defaults (a new entry), the thread's
    /// settings (a reply), the entry's (an edit).
    var start = ChosenSettings()
    /// What the person chose by hand for this draft (A.245): every save carries it, also what
    /// the draft brought, as another device may have deleted the row meanwhile.
    private(set) var chosen = ChosenSettings()
    /// The settings of the recordings whose words are in the text, nil while there are none. Nothing
    /// more open holds for these words (A.247), also when `start` becomes more open later, unless the
    /// person chooses it.
    private(set) var recorded: ChosenSettings?
    /// The person has emptied the box, and nothing more of those recordings is to come: the form has
    /// its own settings again. The draft has their words until another text is saved.
    private var isEmptied = false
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
        /// What its own draft has: what it began with, and what was chosen for it since.
        var has: ChosenSettings
        /// Chosen in this form since it began, or since "Recover": for its text, whatever it is. A
        /// choice from before was made for something else.
        var chosen = ChosenSettings()
        /// It ended without its text, which may still come later, here or in another form.
        var hasFailed = false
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
            hasNone = found.hasNone
            recordingOnOffer = found.recording
            if let draft = found.draft { hold(draft) }
        } catch {
            draft = nil
            clearsUnchosen = true
        }
    }

    /// What the server has for this place now, `GET /api/drafts/?…` (404: no draft): text for the
    /// box, and a recording that waits for the person, whose text so far is not loaded as if it
    /// were all of it (#389, A.247): what was typed before it is (#1027). The device's key says
    /// which recordings are this phone's. One that this phone records or still sends is left alone.
    func find() async throws -> (draft: Draft?, recording: InterruptedDraft?, hasNone: Bool) {
        let query = query + [URLQueryItem(name: "device_key", value: RecordingDevice.key)]
        do {
            let found: Draft = try await api.get(APIPath.drafts, query: query)
            let isInHand = found.sessionId.map(VoiceRecorder.hasInHand) ?? false
            return (isInHand || found.isUnfinishedRecording ? await typedBefore(query) : found,
                    found.recordingOnOffer.flatMap { VoiceRecorder.hasInHand($0.sessionId) ? nil : $0 }, false)
        } catch APIError.server(status: 404, body: let body) {
            return (nil, InterruptedDraft(heldElsewhere: body?.extra["live_elsewhere"]), true)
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

    /// What the form shows, and sends.
    var settings: ChosenSettings { chosen.after(unlessChosen) }

    /// What it shows where nothing was chosen.
    var unlessChosen: ChosenSettings { start.strictest(with: isEmptied ? nil : recorded) }

    /// What a save says of them: what was chosen, and both for a text with words of a recording.
    private var settingsToSave: ChosenSettings {
        recorded == nil ? chosen : chosen.after(start.strictest(with: recorded))
    }

    /// The person chose a setting: saved at once with the draft's text, and with a recording
    /// whose text is still to come. Without either the first text takes it along.
    /// - Parameters:
    ///   - new: only what was chosen now.
    ///   - held: the recording whose text is in the form. An earlier choice that is still on
    ///     its way there must not be the last to arrive, so this one follows it.
    func choose(_ new: ChosenSettings, held: String? = nil) {
        chosen = new.after(chosen)
        if let before = recording?.chosen {
            recording?.chosen = new.after(before)
            chooseForRecording(new)
        } else if let held, recordingSettings.isOnTheWay(held) {
            recordingSettings.save(new, for: held, api: api)
        }
        saveChosen()
    }

    /// - Parameter beside: chosen for another text, as anything may be once the recording's doesn't
    ///   come: only what is stricter than what the recording has is for it too, by then also as the
    ///   server knows it.
    private func chooseForRecording(_ its: ChosenSettings, beside: Bool = false) {
        guard let recording else { return }
        let beside = beside || recording.hasFailed
        let its = beside ? its.stricter(than: recording.has) : its
        guard its != ChosenSettings() else { return }
        self.recording?.has = its.after(recording.has)
        if let sessionId = recording.sessionId {
            recordingSettings.save(its, for: sessionId, beside: beside, api: api)
        }
    }

    /// The draft's text with what is chosen for it now.
    private func saveChosen() {
        guard let text else { return }
        queue(text)
        Task { await flush() }
    }

    /// A draft's text comes into the form, and with it what was chosen for it, as if it had been
    /// chosen here. What the person has chosen here before was for something else: it counts where it is
    /// stricter, or where nothing was chosen for the draft, and is saved with it.
    /// - Parameters:
    ///   - recorded: for the text of a recording, what that has.
    ///   - isUnsaved: its draft doesn't have all of `its` yet.
    func take(_ its: ChosenSettings, with text: String, recorded words: ChosenSettings? = nil, isUnsaved: Bool = false) {
        let both = chosen.stricter(than: its).after(its)
        self.text = text
        chosen = both
        (recorded, isEmptied) = (nil, false)
        if let words { join(words.after(start)) }
        if isUnsaved || both != its { saveChosen() }
    }

    /// Words of a recording are in the text, or its sound goes with it: from now on the stricter holds
    /// of its settings and the form's, for each of the two, except where one was chosen for it since
    /// it began (A.247).
    private func join(_ its: ChosenSettings, chosenSince: ChosenSettings = ChosenSettings()) {
        beginsAnother(true)
        let both = chosen.strictest(with: its)
        chosen = chosenSince.after(ChosenSettings(privacy: chosen.privacy == nil ? nil : both.privacy,
                                                  aiUsage: chosen.aiUsage == nil ? nil : both.aiUsage))
        recorded = its.strictest(with: recorded)
    }

    /// "Discard draft" and Send: nothing of the draft is saved again, its choice included.
    /// - Parameter keepsChoice: a recording goes on whose text is still to come into the form:
    ///   what was chosen is for that too.
    func forget(keepsChoice: Bool = false) {
        pending = nil
        debounceTask?.cancel()
        text = nil
        (recorded, isEmptied) = (nil, false)
        if keepsChoice { return }
        chosen = ChosenSettings()
        clearsUnchosen = true
    }

    // MARK: A recording's settings

    /// Record was pressed. The recording begins with what the form shows.
    func recordingStarts() { recording = Recording(has: settings) }

    /// `/streaming/init` has answered; a choice made since the press goes out now.
    func recordingStarted(_ sessionId: String) {
        recording?.sessionId = sessionId
        if let its = recording?.chosen { chooseForRecording(its) }
    }

    /// "Recover": a recording that waited here is to be turned into text for this form.
    /// - Parameter has: what its own draft has. After a "Recover" without success it can have got
    ///   more here since.
    func recoveryStarts(_ sessionId: String, has: ChosenSettings) {
        let had = recording?.sessionId == sessionId ? recording?.has : nil
        recording = Recording(sessionId: sessionId, has: had ?? has)
    }

    /// What the server says the recording has now: maybe chosen elsewhere since it was offered here.
    /// What it leaves out (an older one) is no stricter than what a new text starts with there now, which
    /// can have become as strict as the recording: that stays as it was offered. What was chosen here
    /// since "Recover" is in it once it has arrived. Where the two differ then, the stricter one holds.
    func recordingHas(_ its: ChosenSettings) {
        if let before = recording { recording?.has = before.chosen.strictest(with: its).after(before.has) }
    }

    /// Its text is on the way. What was chosen here before "Recover" is for it at once where it is
    /// stricter: also if the form closes before the text is in.
    func recoveryGoesOn() { chooseForRecording(chosen, beside: true) }

    /// Words of the recording are in the form's text, or its sound goes with that.
    func recordingArrives() {
        if let recording { join(recording.has, chosenSince: recording.has.whereGiven(in: recording.chosen)) }
    }

    /// The person emptied the box, and no recording's text is to come.
    func boxIsEmptied() { isEmptied = recorded != nil }

    /// Something comes into the box after it was emptied.
    private func beginsAnother(_ isAnother: Bool) {
        if isEmptied, isAnother { (recorded, clearsUnchosen) = (nil, true) }
        isEmptied = false
    }

    /// What the draft of a recording that this form asked for its text has by now.
    func settings(of sessionId: String) -> ChosenSettings? {
        recording?.sessionId == sessionId ? recording?.has : nil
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
    func recordingFailed() {
        if recording?.sessionId == nil { recording = nil }
        recording?.hasFailed = true
    }

    /// Queues `content` (the form only calls this with non-blank text).
    /// - Parameter isAnother: whether it has none of the words that the box had before it was emptied
    ///   (Undo, for one, brings them back).
    func save(_ content: String, isAnother: Bool = false) {
        beginsAnother(isAnother)
        queue(content)
    }

    private func queue(_ content: String) {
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
        let sent = settingsToSave
        for (field, value) in [("privacy_level", sent.privacy?.rawString), ("ai_usage", sent.aiUsage?.rawString)] {
            if let value { body[field] = .string(value) } else if clearsUnchosen { body[field] = .null }
        }
        do {
            let saved: Draft = try await api.post(APIPath.drafts, json: .object(body))
            lastSaved = saved.updatedAt ?? Date()
            savedId = saved.id
            // A letter typed or a setting chosen meanwhile is still to be saved.
            if pending == content && settingsToSave == sent { pending = nil }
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
