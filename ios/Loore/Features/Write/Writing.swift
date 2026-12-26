import Foundation
import Observation

/// Where a form writes (web `placeOf`): a new entry, the reply under an entry, the edit of one.
enum WritingPlace: Hashable, Sendable {
    case newEntry
    case reply(Int)
    case edit(Int)

    init(nodeId: Int?, parentId: Int?) {
        if let nodeId {
            self = .edit(nodeId)
        } else {
            self = parentId.map(WritingPlace.reply) ?? .newEntry
        }
    }

    var nodeId: Int? {
        if case .edit(let id) = self { return id }
        return nil
    }

    var parentId: Int? {
        if case .reply(let id) = self { return id }
        return nil
    }

    var isEdit: Bool { nodeId != nil }
}

/// What holds at a place where nothing was chosen: the account's defaults (a new entry), the thread's
/// settings (a reply), the entry's (an edit). Every form open at the place goes by the same, also for
/// the question before a public reply. So a page that knows less changes nothing for another one: a
/// value gives way only to one that is known better, or as well and later.
struct PlaceSettings {
    /// How a value is known, the least reliable first.
    enum Source: Comparable {
        /// The account's default, as long as the entry's own isn't known.
        case account
        /// As the page had it when it opened the form. Its copy can be old.
        case page
        /// The server was asked for it then, or it was changed on a page then.
        case known(Date)
    }

    private struct Known<Value> {
        var value: Value?
        var from = Source.account

        mutating func take(_ new: Value?, from source: Source) {
            if let new, source >= from { (value, from) = (new, source) }
        }

        /// - Parameter stricter: of the two values. Nobody knows which of two pages' copies is the newer one.
        mutating func take(_ other: Known, stricter: Value?) {
            if value == nil || other.from > from {
                self = other
            } else if from == .page, other.from == .page {
                value = stricter
            }
        }

        var unlessAccounts: Value? { from == .account ? nil : value }
    }
    private var privacy = Known<PrivacyLevel>()
    private var aiUsage = Known<AIUsage>()
    private var isOwn = Known<Bool>()

    var all: ChosenSettings { ChosenSettings(privacy: privacy.value, aiUsage: aiUsage.value) }
    /// What is known of the entry itself: the one above a reply, or the one that is edited.
    var ofEntry: ChosenSettings { ChosenSettings(privacy: privacy.unlessAccounts, aiUsage: aiUsage.unlessAccounts) }
    /// The entry above is the person's own.
    var isUnderOwn: Bool { isOwn.value == true }

    mutating func take(_ settings: ChosenSettings, isOwn: Bool? = nil, from source: Source) {
        privacy.take(settings.privacy, from: source)
        aiUsage.take(settings.aiUsage, from: source)
        self.isOwn.take(isOwn, from: source)
    }

    /// A form that knew `other` goes on here.
    mutating func take(_ other: PlaceSettings) {
        let stricter = all.strictest(with: other.all)
        privacy.take(other.privacy, stricter: stricter.privacy)
        aiUsage.take(other.aiUsage, stricter: stricter.aiUsage)
        isOwn.take(other.isOwn, stricter: isOwn.value)
    }
}

/// What this phone has at a place (docs/DRAFTS.md, web `useDraft.js`): the text in the box, what was
/// chosen for it, the recording it is the text of, and how the server names its draft.
///
/// Every form the app has open at the place shows the same one. So what is written or chosen in one
/// is in the other when that one sends (Text mode behind "Write New Entry"), and one that is opened
/// goes on with it. To the server they are one form (`form_key`).
///
/// Typing saves after a pause of a second, a choice at once; one save at a time. What isn't saved
/// yet is in the care of `Writings`: it stays when its form closes and when the app ends, and is
/// tried again.
@MainActor
@Observable
final class Writing {
    let place: WritingPlace
    /// Whose it is. Somebody else can be signed in by the time it is saved.
    let account: Int?
    /// Which form this is, for the server.
    let key: String

    /// The text in the box.
    var content: String
    /// An edit: the entry's text that the box is an edit of. Each save names it (#799): the server
    /// then knows an edit that was written on an older version of the entry.
    private(set) var base: String?
    /// The draft: the last text the person had in the box. nil: there is none. An emptied box still
    /// has its draft, and the words of a recording are in it once all of them are there.
    private(set) var text: String?
    /// What holds here where nothing was chosen (`start`), and what is known of the entry.
    var placeSettings = PlaceSettings()
    var start: ChosenSettings { placeSettings.all }
    /// What the person chose by hand for it (A.245): every save carries it, also what the draft
    /// brought, as another device may have deleted that one meanwhile.
    private(set) var chosen = ChosenSettings()
    /// The settings of the recordings whose words are in the text; nil while there are none. Nothing
    /// more open holds for it (A.247), also when `start` becomes more open later, unless the person
    /// chooses it.
    private(set) var recorded: ChosenSettings?
    /// A new entry: the strictest of the account's defaults that what is here has been under (A.254).
    /// Where nothing was chosen, nothing more open holds for it. It isn't saved as a choice: this
    /// phone remembers it with the draft (`Writings.note`), also across a restart.
    private(set) var under: ChosenSettings?
    /// The person has emptied the box, and nothing more of those recordings is to come: its settings
    /// are its own again. The draft has their words until another text is written.
    private var isEmptied = false
    private(set) var lastSaved: Date?
    private(set) var isSaving = false

    /// Circles: whom an entry of the author's own is to be shared with. Chosen for this text like the settings, but the
    /// server gets it with the entry only: until then the phone keeps it (`DraftReaders`).
    let audience: CircleAudienceState

    /// Set when a recording's text is in the box: Send makes the entry of the recording, with its audio.
    var sessionId: String? {
        didSet { audience.holdsRecording = !place.isEdit && sessionId != nil }
    }
    /// What the server says about that recording.
    var recordingNote: String?
    /// A dictation into the box runs.
    var isRecording = false
    /// The text of a recording that was left here is on its way into the box, which is closed until then.
    private(set) var isRecovering = false
    /// A recording that waits here for the person.
    var recordingOnOffer: InterruptedDraft?
    /// Not offered again on this phone ("Leave it there").
    @ObservationIgnored var leftThere: Set<String> = []

    /// Another draft that lies at the place, offered below the box. Never loaded into it.
    private(set) var older: Draft.OlderEdit?
    /// An edit: when the entry changed, if `older` was written before that.
    @ObservationIgnored private(set) var entryChangedAt: Date?

    /// The entry that a Send made while the text was changed here: the form says so until the next Send.
    struct SavedMeanwhile: Equatable { var entry: Int? }
    var savedMeanwhile: SavedMeanwhile?

    /// The key of a press of Send with this text (A.244), until the entry is saved or the text is gone.
    @ObservationIgnored var sendKey: String?
    /// Presses of Send with this text that wait for their answer.
    @ObservationIgnored var sending = 0
    /// Their keys, by the moment of the press, until the entry is saved: the automatic reply that is asked
    /// for afterwards needs none.
    @ObservationIgnored var keysOnTheWay: [Date: String] = [:]

    // MARK: For the server

    /// Goes up with each change of the text or of a setting chosen for it, saved or not.
    @ObservationIgnored private(set) var revision = 0
    /// The draft this goes on with, as the server named it when it became the text, or was saved last.
    @ObservationIgnored private(set) var version: String?
    /// Its row. An older server names no version.
    @ObservationIgnored private(set) var savedId: Int?
    /// The revision that was sent or discarded last.
    @ObservationIgnored private var deleted = 0
    /// The server's refusal of the last save stays one: it isn't tried again by itself once the form is closed.
    @ObservationIgnored private(set) var isRefused = false
    /// When the person last changed something here.
    @ObservationIgnored private(set) var changedAt = Date.distantPast
    /// The draft may hold a choice that isn't for this text: that of a text sent or discarded here
    /// before. A save then says null for what was not chosen; left out, the server keeps what it has.
    @ObservationIgnored private var clearsUnchosen = false

    /// The recording whose text is still to come into the box (A.245, point 6): there may be no
    /// text to save a choice with, so the recording's own draft takes it, and has it when its text
    /// is taken up later, here or in another form.
    private struct Recording {
        /// nil until `/streaming/init` has answered.
        var sessionId: String?
        /// What its own draft has: what it began with, and what was chosen for it since.
        var has: ChosenSettings
        /// Chosen here since it began, or since "Recover": for its text, whatever it is. A choice
        /// from before was made for something else.
        var chosen = ChosenSettings()
        /// It ended without its text, which may still come later, here or in another form.
        var hasFailed = false
        /// `recorded` before it, for a box that gets none of its words.
        var before: ChosenSettings?
    }
    @ObservationIgnored private var recording: Recording?
    /// Its words in the box.
    @ObservationIgnored private(set) var spoken = SpokenText(after: "")

    @ObservationIgnored let api: APIClient
    @ObservationIgnored private weak var writings: Writings?
    @ObservationIgnored private let recordingSettings: RecordingSettings
    @ObservationIgnored private let saveDelay: TimeInterval
    @ObservationIgnored private var pause: Task<Void, Never>?
    /// The save on its way (one at a time).
    @ObservationIgnored private var request: Task<Void, Never>?

    /// - Parameter base: an edit: the entry's text.
    init(at place: WritingPlace, account: Int?, base: String? = nil, api: APIClient, in writings: Writings,
         saveDelay: TimeInterval = 1) {
        self.place = place
        self.account = account
        key = UUID().uuidString.lowercased()
        self.base = place.isEdit ? base : nil
        content = place.isEdit ? base ?? "" : ""
        audience = CircleAudienceState(api: api)
        // Editing: the sentence names who can read this very entry.
        audience.entryId = place.nodeId
        self.api = api
        self.writings = writings
        recordingSettings = writings.recordingSettings
        self.saveDelay = saveDelay
    }

    /// A text that has waited on the phone.
    init(_ kept: UnsavedText, api: APIClient, in writings: Writings) {
        place = WritingPlace(nodeId: kept.nodeId, parentId: kept.parentId)
        account = kept.account
        key = kept.key
        content = kept.text
        text = kept.text
        base = kept.base
        chosen = ChosenSettings(privacy: kept.privacy.map(PrivacyLevel.init(rawString:)),
                                aiUsage: kept.aiUsage.map(AIUsage.init(rawString:)))
        under = ChosenSettings(privacy: kept.underPrivacy.map(PrivacyLevel.init(rawString:)),
                               aiUsage: kept.underAIUsage.map(AIUsage.init(rawString:)))
        clearsUnchosen = kept.clearsUnchosen
        revision = kept.revision
        version = kept.version
        savedId = kept.savedId
        audience = CircleAudienceState(api: api)
        audience.entryId = place.nodeId
        sessionId = kept.sessionId
        audience.holdsRecording = !place.isEdit && kept.sessionId != nil
        changedAt = kept.changedAt
        isRefused = kept.isRefused
        onPhone = kept
        self.api = api
        self.writings = writings
        recordingSettings = writings.recordingSettings
        saveDelay = 1
    }

    /// As it waits on the phone. nil: there is nothing to keep, or nobody it belongs to.
    var kept: UnsavedText? {
        guard let account, let text else { return nil }
        return UnsavedText(account: account, server: api.environment.backendOrigin.absoluteString,
                           nodeId: place.nodeId, parentId: place.parentId, text: text,
                           privacy: settingsToSave.privacy?.rawString, aiUsage: settingsToSave.aiUsage?.rawString,
                           clearsUnchosen: clearsUnchosen, base: base, sessionId: sessionId, key: key,
                           revision: revision, version: version, savedId: savedId, changedAt: changedAt,
                           isRefused: isRefused, underPrivacy: under?.privacy?.rawString,
                           underAIUsage: under?.aiUsage?.rawString)
    }

    // MARK: The box

    /// A dictation runs, or a recording's text is still coming into the box: nothing can be sent,
    /// recorded or discarded.
    var isRecordingBusy: Bool { isRecording || isRecovering }

    /// Something stands in the box that isn't the entry's text.
    var isWritten: Bool { !content.jsTrimmed.isEmpty && content != base }

    /// The person wrote in the box. One that was emptied keeps its draft.
    func wrote() {
        if content.jsTrimmed.isEmpty {
            changedAt = Self.moment()
            if !isRecordingBusy, sessionId == nil { isEmptied = recorded != nil }
        } else {
            // Undo, for one, brings the words back that were there.
            if spoken.isIn(content) { isEmptied = false } else { beginsAnother() }
            save(content)
        }
    }

    /// What comes into a box that was emptied is another text.
    private func beginsAnother() {
        if isEmptied { (recorded, clearsUnchosen) = (nil, true) }
        isEmptied = false
    }

    /// The form's text now: a draft. Saved after a pause, or at once.
    func save(_ content: String, atOnce: Bool = false) {
        text = content
        if place == .newEntry { under = writtenUnder }
        changed()
        pause?.cancel()
        if atOnce {
            Task { await flush() }
            return
        }
        pause = Task { [weak self, saveDelay] in
            try? await Task.sleep(nanoseconds: UInt64(saveDelay * 1_000_000_000))
            guard !Task.isCancelled else { return }
            await self?.flush()
        }
    }

    /// The text is another one now, or a setting chosen for it.
    private func changed() {
        revision += 1
        changedAt = Self.moment()
        isRefused = false
        writings?.keep(self)
    }

    /// A box that was emptied, opened again: it has its draft again.
    func openAgain() {
        if content.jsTrimmed.isEmpty, let text { (content, isEmptied) = (text, false) }
    }

    /// The entry's text as the server has it now, which the page may not know yet (#799 review).
    func entryIs(_ entry: String) {
        if content == base { content = entry }
        base = entry
    }

    private static var lastMoment = Date.distantPast

    /// Which came first: a change in a box, or a press of Send. Later each time.
    static func moment() -> Date {
        lastMoment = max(Date(), lastMoment.addingTimeInterval(0.001))
        return lastMoment
    }

    // MARK: Saving

    var isUnsaved: Bool { writings?.isUnsaved(self) ?? false }

    /// As the phone's storage has it (`Writings.write`).
    @ObservationIgnored var onPhone: UnsavedText?

    /// Saves what isn't saved yet, after a save that is on its way.
    func flush() async {
        writings?.write(self)
        while let request { await request.value }
        guard isUnsaved, writings?.maySave(self) == true else { return }
        let save = Task {
            await self.post()
            self.request = nil
        }
        request = save
        await save.value
    }

    /// The form left the screen (a tab switch, a screen pushed over it, a sheet swiped down): what
    /// is still in its pause is saved now.
    func suspend() async {
        pause?.cancel()
        await flush()
    }

    private func post() async {
        guard let text else { return }
        isSaving = true
        defer { isSaving = false }
        let sent = revision
        var body: [String: JSONValue] = ["content": .string(text), "form_key": .string(key), "revision": .int(sent)]
        body["node_id"] = .optional(place.nodeId)
        body["parent_id"] = .optional(place.parentId)
        if let base { body["base_content"] = .string(base) }
        if let account { body["user_id"] = .int(account) }
        if let version { body["continues"] = .string(version) }
        if let sessionId { body["session_id"] = .string(sessionId) }
        let its = settingsToSave
        for (field, value) in [("privacy_level", its.privacy?.rawString), ("ai_usage", its.aiUsage?.rawString)] {
            if let value { body[field] = .string(value) } else if clearsUnchosen { body[field] = .null }
        }
        do {
            let saved: Draft = try await api.post(APIPath.drafts, json: .object(body))
            isRefused = false
            // Not when that text was sent or discarded meanwhile: its draft goes.
            if deleted < sent {
                lastSaved = saved.updatedAt ?? Date()
                savedId = saved.id
                let was = version
                version = saved.version ?? version
                writings?.note(self, was: was)
            }
            // A letter typed or a setting chosen meanwhile is still to be saved.
            if revision == sent { writings?.settle(self) }
        } catch {
            isRefused = Self.isRefusal(error)
            if isRefused { writings?.write(self) }
        }
    }

    /// Asked again it would be refused again. A sign-in that ended (401), a server that was busy
    /// (408, 429) or gave no answer can take it later.
    private static func isRefusal(_ error: Error) -> Bool {
        guard let status = (error as? APIError)?.status else { return false }
        return (400..<500).contains(status) && ![401, 408, 429].contains(status)
    }

    // MARK: What the server has

    struct Found {
        /// A text for the box.
        var draft: Draft?
        /// A recording that waits for the person.
        var recording: InterruptedDraft?
        /// The server says that the place has no draft.
        var isNone = false
    }

    /// What the server has at this place now, `GET /api/drafts/?…`, without what was saved from
    /// here. The text so far of a recording that waits isn't given as if it were all of it (#389,
    /// A.247): what was typed before it is (#1027). The device's key says which recordings are this
    /// phone's; one that it records or still sends is left alone.
    func find() async throws -> Found {
        do {
            let found: Draft = try await api.get(
                APIPath.drafts, query: query([URLQueryItem(name: "device_key", value: RecordingDevice.key)]))
            let isInHand = found.sessionId.map(VoiceRecorder.hasInHand) ?? false
            return Found(draft: isInHand || found.isUnfinishedRecording ? found.olderDraft.map(Draft.init(typed:)) : found,
                         recording: found.recordingOnOffer.flatMap(toOffer))
        } catch APIError.server(status: 404, body: let body) {
            return Found(recording: InterruptedDraft(heldElsewhere: body?.extra["live_elsewhere"]).flatMap(toOffer),
                         isNone: true)
        }
    }

    /// Not the recording whose text is here already, also when it has no words (A.247).
    private func toOffer(_ recording: InterruptedDraft) -> InterruptedDraft? {
        let session = recording.sessionId
        return VoiceRecorder.hasInHand(session) || leftThere.contains(session) || session == sessionId ? nil : recording
    }

    private func query(_ more: [URLQueryItem]) -> [URLQueryItem] {
        var items: [URLQueryItem] = []
        if let nodeId = place.nodeId { items.append(URLQueryItem(name: "node_id", value: String(nodeId))) }
        if let parentId = place.parentId { items.append(URLQueryItem(name: "parent_id", value: String(parentId))) }
        return items + [URLQueryItem(name: "form_key", value: key)] + more
    }

    /// Whether `draft` is an earlier state of what is here, or the same.
    /// - Parameter asked: what was here when the server was asked for it.
    func goesOn(with draft: Draft, asked: State? = nil) -> Bool {
        if let sessionId, draft.sessionId == sessionId { return true }
        if let named = draft.version { return named == version || named == asked?.version }
        // A server from before. Without a text here, that one was sent or discarded since.
        return draft.id == (savedId ?? asked?.savedId) && (isUnsaved || text == nil || draft.content == text)
    }

    /// A draft of the server becomes the text of the box, with what was chosen for it, as if it had
    /// been chosen here. What was chosen here before was for something else: it counts where it is
    /// stricter, or where nothing was chosen for the draft, and is saved with it. The text of a
    /// finished recording keeps its session, so that Send makes the entry of it, with its audio (A.247).
    /// - Parameters:
    ///   - its: what the draft brings, as this place may have it.
    ///   - saved: what of that the server has already.
    ///   - words: for the text of a recording, what that has.
    func show(_ draft: Draft, settings its: ChosenSettings, saved: ChosenSettings, recorded words: ChosenSettings?) {
        content = draft.content
        text = draft.content
        version = draft.version
        savedId = draft.id
        lastSaved = draft.updatedAt
        sessionId = draft.sessionId
        recordingNote = draft.note
        clearsUnchosen = false
        let both = chosen.stricter(than: its).after(its)
        chosen = both
        (recorded, isEmptied) = (nil, false)
        if place == .newEntry {
            under = writings?.noted(draft, for: self)
            under = writtenUnder
            writings?.note(self, was: version)
        }
        if let words { join(words.after(start)) }
        if both != saved { saveChosen() }
    }

    /// A server from before keeps one draft at a place: the next save goes into it. `draft` came
    /// when something was written here already, so both are in the box.
    func showBefore(_ draft: Draft, settings its: ChosenSettings) {
        let written = content
        show(draft, settings: its, saved: its, recorded: draft.sessionId == nil ? nil : its)
        content = draft.content.trimmingCharacters(in: .newlines) + "\n\n" + written
        save(content, atOnce: true)
    }

    /// "Use my edit": the edit on offer becomes the text of the box, with what was chosen for it.
    func use(_ other: Draft.OlderEdit) {
        older = nil
        content = other.content
        chosen = chosen.after(other.chosen)
        save(content)
        // Its own draft goes once this one is there, so that Loore has the text throughout.
        writings?.putUnderWay(Task {
            await suspend()
            if !isUnsaved { await remove(Self.shown(other), row: other.id) }
        }, at: place)
    }

    /// Another draft of the place is offered below the box, unless its text is there.
    func offer(_ other: Draft.OlderEdit?, entryChangedAt: Date? = nil) {
        older = other.flatMap { [content, base].contains($0.content) ? nil : $0 }
        self.entryChangedAt = entryChangedAt
    }

    /// The server could not say what is here.
    func couldNotAsk() { clearsUnchosen = true }

    // MARK: The settings chosen for the draft (A.245)

    /// What the form shows, and sends.
    var settings: ChosenSettings { chosen.after(unlessChosen) }

    /// What it shows where nothing was chosen.
    var unlessChosen: ChosenSettings { writtenUnder.strictest(with: isEmptied ? nil : recorded) }

    /// The same without the words of a recording.
    var writtenUnder: ChosenSettings { start.strictest(with: under) }

    /// What a save says of them: what was chosen, and both for a text with words of a recording.
    private var settingsToSave: ChosenSettings {
        recorded == nil ? chosen : chosen.after(writtenUnder.strictest(with: recorded))
    }

    /// The people chosen for it, while it is one for Circles.
    var readers: DraftReaders? {
        guard settings.privacy == .circles, let account else { return nil }
        return DraftReaders(user: account, circleIds: audience.circleIds, namesText: audience.namesText,
                            threadOnly: audience.readsOnlyThread, sharePath: audience.sharePath)
    }

    /// Those the phone keeps with the draft: once the person has chosen Circles for it. An edit's are on the server.
    var draftReaders: DraftReaders? {
        guard !place.isEdit, chosen.privacy == .circles, !content.jsTrimmed.isEmpty || sessionId != nil else { return nil }
        return readers
    }

    /// The person chose a setting: saved at once with the draft's text, and with a recording
    /// whose text is still to come. Without either the first text takes it along.
    /// - Parameter new: only what was chosen now.
    func choose(_ new: ChosenSettings) {
        chosen = new.after(chosen)
        changedAt = Self.moment()
        if let before = recording?.chosen {
            recording?.chosen = new.after(before)
            chooseForRecording(new)
        } else if let sessionId, recordingSettings.isOnTheWay(sessionId) {
            // Its text is in the box, and an earlier choice is still on its way there: that must
            // not be the last to arrive, so this one follows it.
            recordingSettings.save(new, for: sessionId, api: api)
        }
        saveChosen()
    }

    /// A new entry: the account's defaults are these now, which can have changed on another device
    /// (A.254). What is here already, also an audio file in one of the open forms, never becomes more
    /// open by that. Nothing is saved for it: the text can have been sent or changed on another device
    /// meanwhile.
    func defaultsAre(_ defaults: ChosenSettings) {
        let before = start
        placeSettings.take(defaults, from: .known(Self.moment()))
        guard isHeld else { return }
        under = before.strictest(with: under)
        if isUnsaved { writings?.keep(self) }
        // An unsaved one that has no draft yet has it beside it.
        if !isUnsaved || version != nil { writings?.note(self, was: version) }
    }

    /// An emptied box still has its draft: Undo brings the text back, and so does opening it again.
    private var isHeld: Bool {
        !content.jsTrimmed.isEmpty || text != nil || isRecordingBusy || sessionId != nil
            || writings?.hasFile(beside: self) == true
    }

    /// A recording or an audio file has left the form. With nothing else in it, a new entry's starts
    /// again with what the account has now.
    func holdsNothing() {
        if !isHeld { under = nil }
    }

    /// What was chosen in a form before it had this text was for something else: it counts where it is
    /// stricter, or where nothing was chosen for the text.
    func chosenBefore(_ its: ChosenSettings) {
        let stricter = its.stricter(than: recorded == nil ? chosen : settings)
        if stricter != ChosenSettings() { choose(stricter) }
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
        if let text { save(text, atOnce: true) }
    }

    /// The thread says who reads a reply here: Circles, with people of its own, is no choice for it.
    func threadDecides() {
        guard chosen.privacy == .circles else { return }
        chosen.privacy = nil
        audience.restart()
    }

    private func forgetChoice() {
        chosen = ChosenSettings()
        clearsUnchosen = true
    }

    /// Words of a recording are in the text, or its sound goes with it: from now on the stricter
    /// holds of its settings and those of the box, for each of the two, except where one was chosen
    /// for it since it began (A.247).
    private func join(_ its: ChosenSettings, chosenSince: ChosenSettings = ChosenSettings()) {
        beginsAnother()
        let both = chosen.strictest(with: its)
        chosen = chosenSince.after(ChosenSettings(privacy: chosen.privacy == nil ? nil : both.privacy,
                                                  aiUsage: chosen.aiUsage == nil ? nil : both.aiUsage))
        recorded = its.strictest(with: recorded)
    }

    private func recordingArrives() {
        if let recording { join(recording.has, chosenSince: recording.has.whereGiven(in: recording.chosen)) }
    }

    // MARK: A recording's text

    /// Record was pressed. The recording begins with what the form shows.
    func dictationBegins() {
        if recordingNote == SpokenText.atTheEnd { recordingNote = nil }
        spoken = SpokenText(after: content)
        isRecording = true
        offerKeepsChoice()
        recording = Recording(has: settings, before: recorded)
    }

    /// `/streaming/init` has answered; a choice made since the press goes out now.
    func dictationStarted(_ sessionId: String) {
        recording?.sessionId = sessionId
        if let its = recording?.chosen { chooseForRecording(its) }
    }

    /// The dictation's text so far, for a box that the person may have changed (A.247).
    func dictated(_ words: String) {
        content = spoken.put(words, into: content)
        if spoken.hasWords { recordingArrives() }
        if spoken.isMoved { recordingNote = SpokenText.atTheEnd }
    }

    /// All of it: the box has the text of this recording from here on.
    func dictated(all words: String, in sessionId: String) {
        isRecording = false
        recordingNote = nil
        dictated(words)
        // Without words its sound goes with what is there.
        recordingArrives()
        recording = nil
        self.sessionId = sessionId
        save(content)
    }

    /// "Recover": a recording that waited here is turned into text for the box, which is closed until
    /// all of it is there. What it shows of it until then is in no draft, and has no part in its
    /// settings.
    /// - Parameter has: what its own draft has. After a "Recover" without success it can have got
    ///   more here since.
    func recoveryBegins(_ sessionId: String, has: ChosenSettings) {
        let had = recording?.sessionId == sessionId ? recording?.has : nil
        recording = Recording(sessionId: sessionId, has: had ?? has, before: recorded)
        recordingOnOffer = nil
        isRecovering = true
        spoken = SpokenText(after: content)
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

    /// Its text so far.
    func recovering(_ words: String) { content = spoken.put(words, into: content) }

    /// The recording was made for Circles, and nothing else is in the box: it is still for its people, as a draft is, also
    /// where Everyone was chosen here. Beside a text for the author alone the whole is Private.
    var recoversForCircles: Bool {
        recording?.has.privacy == .circles && (chosen.privacy == nil || chosen.privacy == .public) && spoken.beganEmpty
    }

    /// All of it: its settings come with it, and with its sound alone too. The recording's own draft
    /// has the box from now on, also what was typed beside one without words.
    func recovered(_ words: String, note: String?) {
        isRecovering = false
        if recoversForCircles { chosen.privacy = .circles }
        recovering(words)
        recordingArrives()
        sessionId = recording?.sessionId
        recordingNote = note
        // Nothing may be saved here with a choice made from now on.
        if words.isEmpty { recording?.hasFailed = true } else { recording = nil }
        if !content.jsTrimmed.isEmpty { save(content, atOnce: true) }
    }

    /// The recording's text doesn't come, or its form was closed: the box has again what the person
    /// wrote, and its settings where none of the words are left in it.
    /// - Parameter offered: the recording, if it can be offered again. What is chosen from now on is
    ///   for it too where that is stricter.
    func recordingLeft(_ offered: InterruptedDraft? = nil) {
        isRecording = false
        isRecovering = false
        let left = spoken.without(in: content)
        if left != content || left.jsTrimmed.isEmpty { recorded = recording?.before }
        content = left
        spoken = SpokenText(after: content)
        if place == .newEntry { holdsNothing() }
        recordingOnOffer = offered ?? recordingOnOffer
        offerKeepsChoice()
        if offered == nil { recording = nil } else { recordingFailed() }
    }

    /// The form lets go of the recording: it goes on on another device, holds nothing, or was
    /// discarded. What was chosen for it until now still arrives.
    func recordingEnds(_ sessionId: String? = nil) {
        if sessionId == nil || recording?.sessionId == sessionId { recording = nil }
    }

    /// The recording ended without its text. If it began, Loore has it, and its text may still
    /// come, here or in the next form: what is chosen from now on is for it too, where that is
    /// stricter than what it has.
    func recordingFailed() {
        isRecording = false
        if recording?.sessionId == nil { recording = nil }
        recording?.hasFailed = true
    }

    /// What the draft of a recording that was to become text here has by now.
    func settings(of sessionId: String) -> ChosenSettings? {
        recording?.sessionId == sessionId ? recording?.has : nil
    }

    /// A recording that goes on waiting has what was chosen for it here.
    private func offerKeepsChoice() {
        if let its = recordingOnOffer.flatMap({ settings(of: $0.sessionId) }) { recordingOnOffer?.chosen = its }
    }

    /// Sent or discarded: what is chosen from now on is for the next text.
    private func letGoOfRecording() {
        offerKeepsChoice()
        recording = nil
        (recorded, under, isEmptied) = (nil, nil, false)
    }

    // MARK: Sent or discarded

    /// The text as it is at a moment, for the server: Send and "Discard draft" delete the draft of
    /// that, not of what is written after.
    struct State: Equatable {
        var revision: Int
        var version: String?
        var savedId: Int?
    }

    var state: State { State(revision: revision, version: version, savedId: savedId) }

    /// The draft of the text as it was at `state` goes: it was sent, or is discarded.
    /// - Parameters:
    ///   - session: the recording it is the text of, which is discarded with it. One that was sent is
    ///     part of the entry already.
    ///   - entry: the entry that a new text was saved as. The server then also deletes an earlier state
    ///     of it that lies here.
    /// - Returns: the deletion on its way.
    @discardableResult
    func delete(_ state: State, discarding session: String? = nil, sentAs entry: Int? = nil) -> Task<Void, Never>? {
        // Nothing was written since the last deletion, or at all, and no draft was taken over.
        guard state.revision != deleted || state.version != nil || state.savedId != nil || session != nil else { return nil }
        deleted = state.revision
        // What the text was written under is remembered until the server has deleted the draft: without
        // that, or changed on another device, it can come back. One whose save was never answered has
        // no version.
        var versions = [state.version]
        if revision == deleted {
            if version == nil { writings?.note(self, was: nil) } else { versions.append(version) }
            pause?.cancel()
            text = nil
            version = nil
            savedId = nil
            lastSaved = nil
            writings?.settle(self)
        }
        var more = [URLQueryItem(name: "revision", value: String(state.revision))]
        if let version = state.version { more.append(URLQueryItem(name: "shown", value: version)) }
        if let session { more.append(URLQueryItem(name: "session_id", value: session)) }
        if let entry { more.append(URLQueryItem(name: "entry_id", value: String(entry))) }
        let deleting = Task { [request, more, versions] in
            // A save on its way could land after the deletion and bring the draft back.
            await request?.value
            let isDeleted = await remove(more, row: state.savedId)
            if isDeleted == true || isDeleted == false && versions == [nil] { writings?.forget(versions, of: self) }
        }
        writings?.putUnderWay(deleting, at: place)
        return deleting
    }

    /// "Discard" at the draft offered below the box: only that one goes.
    func discard(_ other: Draft.OlderEdit) {
        if older == other { older = nil }
        writings?.putUnderWay(Task { await remove(Self.shown(other), row: other.id) }, at: place)
    }

    private static func shown(_ other: Draft.OlderEdit) -> [URLQueryItem] {
        other.version.map { [URLQueryItem(name: "shown", value: $0)] } ?? []
    }

    /// - Returns: false: the server has none like that. nil: no answer; the draft stays there and is
    ///   offered again.
    @discardableResult
    private func remove(_ more: [URLQueryItem], row: Int?) async -> Bool? {
        var query = query(more)
        // For a server from before, which would take every draft of the place, also another device's.
        // An edit without a row takes none.
        if let row = row ?? (place.isEdit ? 0 : nil) { query.append(URLQueryItem(name: "draft_id", value: String(row))) }
        do {
            _ = try await api.delete(APIPath.drafts, query: query, as: EmptyResponse.self)
            return true
        } catch { return (error as? APIError)?.status == 404 ? false : nil }
    }

    /// The recording of the text can't become an entry any more: the text is one of its own.
    func recordingIsGone(_ session: String?) {
        if sessionId == session { sessionId = nil }
    }

    /// "Discard draft": the text goes, what was chosen for it, and the recording it is the text of.
    /// A recording whose text is still to come goes on: all of it comes, with what was chosen for it.
    func discard() {
        delete(state, discarding: sessionId)
        sessionId = nil
        recordingNote = nil
        savedMeanwhile = nil
        content = base ?? ""
        spoken = SpokenText(after: content)
        if isRecordingBusy {
            (recorded, under, isEmptied) = (nil, nil, false)
            return
        }
        letGoOfRecording()
        forgetChoice()
        audience.restart()
    }

    /// Whether the person has something else here than what was sent: a recording, or a text or a
    /// setting changed since, or other people it is to be shared with.
    func holdsAnother(than sent: SentText) -> Bool {
        if isRecordingBusy { return true }
        if !content.jsTrimmed.isEmpty, let readers, let shared = sent.sharing?.readers, readers != shared { return true }
        guard changedAt > sent.at, !content.jsTrimmed.isEmpty else { return false }
        return content.jsTrimmed != sent.content.jsTrimmed || chosen.without(sent.settings) != ChosenSettings()
    }

    /// They do, and what was sent is saved: this stays, for an entry (or an edit) of its own.
    /// - Parameter stored: an edit: the entry's text now.
    func stayOpen(after sent: SentText, entry: Int?, stored: String) {
        // Not the key of a Send of its own that is on its way.
        if sending == 0 { sendKey = nil }
        // The sound belongs to the entry.
        if sessionId == sent.sessionId {
            sessionId = nil
            recordingNote = nil
        }
        if place.isEdit {
            base = stored
            placeSettings.take(sent.settings, from: .known(Self.moment()))
            chosen = chosen.without(sent.settings)
            audience.saved(sent.sharing?.readers)
        }
        savedMeanwhile = SavedMeanwhile(entry: entry)
        // A draft at once: the first one's was deleted.
        if !isRecordingBusy, !content.jsTrimmed.isEmpty { save(content, atOnce: true) }
    }

    /// They don't, and what was sent is saved: the box is empty again. What was changed since
    /// without being another text (a space, a setting chosen and taken back) goes too.
    func letGo(after sent: SentText, stored: String) {
        delete(state)
        if sending == 0 { sendKey = nil }
        sessionId = nil
        recordingNote = nil
        letGoOfRecording()
        if place.isEdit {
            base = stored
            placeSettings.take(sent.settings, from: .known(Self.moment()))
            audience.saved(sent.sharing?.readers)
        }
        content = base ?? ""
        forgetChoice()
        audience.restart()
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

/// What a press of Send sends. Its answer is for this, whatever the form holds by then.
struct SentText {
    /// When it was pressed (`Writing.moment`).
    let at: Date
    let content: String
    let settings: ChosenSettings
    /// Circles: whom an entry of the author's own is shared with. nil: with nobody, or it is a reply in a shared thread,
    /// whose people read it.
    let sharing: Sharing?
    /// An audio file is sent, and the text beside it is not.
    let file: PickedAudioFile?
    let sessionId: String?
    let state: Writing.State
    /// The other draft that was on offer.
    let older: Draft.OlderEdit?
    /// Which press it was (A.244). An edit has none.
    let sendKey: String?

    struct Sharing {
        let readers: DraftReaders
        /// As the server takes them (`CircleAudienceState.fields`).
        let fields: [String: JSONValue]
        /// The same people have the same (`CircleAudienceState.key`).
        let key: String
        /// The discussion above the entry is shared with it.
        let sharesPath: Bool
    }
}
