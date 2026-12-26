import UIKit

/// The writing forms the app has open, what they have that the server doesn't, and what they have
/// on the way to it (docs/DRAFTS.md; web `openForms.js`, `unsavedDrafts.js`).
///
/// A text that isn't saved yet stays until the server has it, or until the person sends or discards
/// it: also when its form is closed, and on the phone also when the app ends. It is saved when its
/// form closes and when the app leaves the screen, tried again every three seconds and as soon as
/// the connection is back, and the next form at the place goes on with it. It belongs to the account
/// that wrote it, like recorded audio that waits (`ChunkUploader`).
@MainActor
final class Writings {
    /// INTRODUCED HEURISTIC (the web's): a form that opens waits so long for what the last one still
    /// has on the way.
    static let longestWait: TimeInterval = 5

    let recordingSettings: RecordingSettings
    /// Between two tries, and between two saves while somebody writes.
    var again: TimeInterval = 3
    /// The account that is signed in. nil: nobody, and nothing is saved.
    private(set) var account: Int?
    private var api: APIClient?

    private struct OpenForm { weak var form: NodeFormModel? }
    private var openForms: [OpenForm] = []
    /// By form key.
    private var unsaved: [String: Writing] = [:]
    /// nil in tests: then in memory only.
    private let files: UnsavedTextFiles?
    private let now: () -> Date
    private var tries: Task<Void, Never>?
    private var underWay: [WritingPlace: [UUID: Task<Void, Never>]] = [:]
    /// What the texts for a new entry were written under, by their drafts' versions, the one noted
    /// last at the end.
    private var notes: [WrittenUnder] = []
    /// INTRODUCED HEURISTIC (the web's and Android's): of more drafts for a new entry nobody
    /// remembers what they were under.
    static let mostNotes = 20
    private var notices = Notices()

    init(files: UnsavedTextFiles? = nil, recordingSettings: RecordingSettings, now: @escaping () -> Date = Date.init) {
        self.files = files
        self.recordingSettings = recordingSettings
        self.now = now
        notices.on(NetworkStatus.cameBack) { [weak self] in self?.tryAgain() }
        notices.on(UIApplication.didBecomeActiveNotification) { [weak self] in self?.lookAgain() }
        notices.on(UIApplication.didEnterBackgroundNotification) { [weak self] in self?.saveInBackground() }
    }

    // MARK: The forms

    func opened(_ form: NodeFormModel) { openForms.append(OpenForm(form: form)) }

    /// The form went away for good. What isn't saved of its text is saved now, or waits on the phone.
    func closed(_ form: NodeFormModel) {
        openForms.removeAll { $0.form == nil || $0.form === form }
        if isUnsaved(form.writing), !isOpen(form.writing) { saveClosed(form.writing) }
    }

    func forms(at place: WritingPlace) -> [NodeFormModel] {
        openForms.compactMap(\.form).filter { $0.writing.place == place }
    }

    private func isOpen(_ writing: Writing) -> Bool { openForms.contains { $0.form?.writing === writing } }

    // MARK: What a new entry's text was written under (A.254)

    private func keepNotes(_ all: [WrittenUnder]) {
        let kept = Array(all.suffix(Self.mostNotes))
        guard kept != notes else { return }
        notes = kept
        if let account, let server { files?.write(kept, of: account, at: server) }
    }

    private var server: String? { api?.environment.backendOrigin.absoluteString }

    /// The server has the text of `writing`: what that is under stays on this phone.
    /// - Parameter was: its draft's version before; nil: it had none, and a note without one is another draft's.
    func note(_ writing: Writing, was: String?) {
        guard writing.place == .newEntry, writing.account == account, writing.text != nil else { return }
        let isIts = { (note: WrittenUnder) in (was != nil && note.version == was) || note.version == writing.version }
        let under = notes.filter(isIts).reduce(writing.writtenUnder) { $1.under.strictest(with: $0) }
        keepNotes(notes.filter { !isIts($0) } + [WrittenUnder(version: writing.version, under)])
    }

    /// What the text of `draft` was written under here, for `writing`, which takes it. One that has
    /// another version now was changed elsewhere, or no answer came to its save. Which one it was isn't
    /// known, so the strictest counts of those that aren't another draft's, and of the texts here that
    /// are of this one, or can be: no answer has named their draft yet.
    func noted(_ draft: Draft, for writing: Writing) -> ChosenSettings? {
        guard writing.place == .newEntry else { return nil }
        if let its = notes.first(where: { $0.version == draft.version }) { return its.under }
        let here = newHere.filter { $0 !== writing && $0.account == writing.account }
        let hasAnother = { (one: Writing) in one.savedId != nil && one.savedId != draft.id }
        let known = here.filter(hasAnother).map(\.version) + [draft.olderDraft?.version]
        let isAnothers = { (note: WrittenUnder) in note.version != nil && known.contains(note.version) }
        let its = notes.filter { !isAnothers($0) }.map(\.under)
        keepNotes(notes.filter(isAnothers))
        return (its + here.filter { !hasAnother($0) && $0.text != nil }.compactMap(\.under))
            .reduce(nil) { $1.strictest(with: $0) }
    }

    /// The draft of `writing` that had these versions is gone: sent or discarded.
    func forget(_ versions: [String?], of writing: Writing) {
        guard writing.place == .newEntry, writing.account == account else { return }
        keepNotes(notes.filter { !versions.contains($0.version) })
    }

    /// The server has no draft for a new entry but those of the forms that are open here.
    func noneElse() {
        let known = newHere.map(\.version)
        keepNotes(notes.filter { $0.version != nil && known.contains($0.version) })
    }

    /// The texts for a new entry that the forms here have, or had.
    private var newHere: [Writing] {
        forms(at: .newEntry).map(\.writing) + unsaved.values.filter { $0.place == .newEntry }
    }

    /// Whether an open form that shows `writing` has an audio file, which is sent in its place. The
    /// others at the place show the same settings.
    func hasFile(beside writing: Writing) -> Bool {
        openForms.compactMap(\.form).contains { $0.writing === writing && $0.isBesideFile && !$0.isGone }
    }

    /// What a form that opens goes on with at once, instead of `own`: the text that was changed last
    /// among those that aren't saved (an edit only on the same text of the entry), else what another
    /// open form has that the server doesn't know of, an empty box or a recording that becomes text.
    /// Other texts left there are saved now, so that the server can offer them.
    func next(insteadOf own: Writing) -> Writing? {
        let left = unsaved.values.filter { $0.place == own.place && $0.account == own.account }
            .sorted { $0.changedAt > $1.changedAt }
        let next = left.first { $0.base == own.base }
            ?? other(than: own) { $0.text == nil || $0.isRecordingBusy }
        for other in left where other !== next && !isOpen(other) { saveClosed(other) }
        // One that was refused is tried again now that a form has it.
        if !left.isEmpty { startTries() }
        return next
    }

    /// What another form at the place has, if it is what is looked for.
    func other(than own: Writing, where isIt: (Writing) -> Bool) -> Writing? {
        forms(at: own.place).map(\.writing).first {
            $0 !== own && $0.account == own.account && $0.base == own.base && isIt($0)
        }
    }

    func hasUnsaved(at place: WritingPlace) -> Bool {
        unsaved.values.contains { $0.place == place && $0.account == account }
    }

    /// Whether an entry sent with this key from the place isn't saved yet, as far as the app knows.
    func isOnTheWay(_ key: String?, at place: WritingPlace) -> Bool {
        forms(at: place).contains { form in form.writing.keysOnTheWay.values.contains { $0 == key } }
    }

    // MARK: What isn't saved

    func isUnsaved(_ writing: Writing) -> Bool { unsaved[writing.key] === writing }

    /// The text is another one now, or what was chosen for it. Not of an account that has signed out.
    func keep(_ writing: Writing) {
        guard writing.account == account else { return }
        unsaved[writing.key] = writing
        startTries()
    }

    /// Before each try to save it, and when the app leaves the screen: the phone's storage has it from
    /// then on. Not with each letter, which takes too long in a long text.
    func write(_ writing: Writing) {
        guard isUnsaved(writing), let kept = writing.kept, kept != writing.onPhone else { return }
        files?.write(kept)
        writing.onPhone = kept
    }

    /// The server has the text, or it was sent or discarded.
    func settle(_ writing: Writing) {
        // Read from the phone again after a sign-out: that one has it now.
        guard (unsaved[writing.key] ?? writing) === writing else { return }
        unsaved[writing.key] = nil
        guard writing.onPhone != nil else { return }
        files?.remove(writing.key)
        writing.onPhone = nil
    }

    /// Only with the sign-in of the account it belongs to.
    func maySave(_ writing: Writing) -> Bool { writing.account == account && writing.api === api }

    private func saveClosed(_ writing: Writing) {
        putUnderWay(Task { await writing.flush() }, at: writing.place)
    }

    private func startTries() {
        guard tries == nil else { return }
        tries = Task { [weak self] in
            while let wait = self?.again {
                try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                guard self?.tryAgain() == true else { break }
            }
            self?.tries = nil
        }
    }

    /// - Returns: whether there was anything to try. What the server refused is tried again only while
    ///   its form is open.
    @discardableResult
    private func tryAgain() -> Bool {
        let all = unsaved.values.filter { maySave($0) && (isOpen($0) || !$0.isRefused) }
        for writing in all where !writing.isSaving {
            if isOpen(writing) { Task { await writing.flush() } } else { saveClosed(writing) }
        }
        return !all.isEmpty
    }

    // MARK: On the way

    /// A form that opens at the place asks for its draft after this.
    func putUnderWay(_ request: Task<Void, Never>, at place: WritingPlace) {
        let id = UUID()
        underWay[place, default: [:]][id] = request
        Task { [weak self] in
            await request.value
            self?.underWay[place]?[id] = nil
        }
    }

    /// Waits for what is on the way at the place, but not forever.
    func arrived(at place: WritingPlace) async { await Self.wait(for: Array((underWay[place] ?? [:]).values)) }

    /// Saves everything now, and waits for that and for whatever else is on the way.
    func saveAll() async {
        for writing in unsaved.values where maySave(writing) { saveClosed(writing) }
        await Self.wait(for: underWay.values.flatMap(\.values))
    }

    private static func wait(for requests: [Task<Void, Never>]) async {
        guard !requests.isEmpty else { return }
        let (over, end) = AsyncStream<Void>.makeStream()
        let last = Task {
            try? await Task.sleep(nanoseconds: UInt64(longestWait * 1_000_000_000))
            end.finish()
        }
        Task {
            for request in requests { await request.value }
            end.finish()
        }
        for await _ in over {}
        last.cancel()
    }

    /// The app leaves the screen. Inside a background task, so that iOS doesn't suspend it in the
    /// middle. Choices on their way to a recording get the time too.
    private func saveInBackground() {
        unsaved.values.forEach(write)
        guard !unsaved.isEmpty || !underWay.values.allSatisfy(\.isEmpty) || !recordingSettings.isEmpty else { return }
        let application = UIApplication.shared
        final class Token { var id = UIBackgroundTaskIdentifier.invalid }
        let token = Token()
        token.id = application.beginBackgroundTask(withName: "loore.draft-save") {
            application.endBackgroundTask(token.id)
            token.id = .invalid
        }
        Task {
            await saveAll()
            await recordingSettings.arrived()
            if token.id != .invalid {
                application.endBackgroundTask(token.id)
                token.id = .invalid
            }
        }
    }

    // MARK: Whose they are

    /// An account is signed in: what waits of its texts is saved, also what an app that has ended
    /// left on the phone. Those of another account stay, unsaved and unseen, until that one is.
    func signedIn(account: Int?, api: APIClient) {
        if account != self.account { notes = [] }
        self.account = account
        self.api = api
        lookAgain()
    }

    /// Reads what lies on the phone (not everything can be read before it was unlocked).
    private func lookAgain() {
        removeEnded()
        guard let api else { return }
        for kept in files?.all() ?? [] where kept.account == account && unsaved[kept.key] == nil
            && kept.server == api.environment.backendOrigin.absoluteString {
            unsaved[kept.key] = Writing(kept, api: api, in: self)
        }
        if let account, let server, let left = files?.notes(of: account, at: server) {
            notes = left.filter { one in !notes.contains { $0.version == one.version } } + notes
        }
        if tryAgain() { startTries() }
    }

    /// The sign-in ended: with what waits on the phone happens the same as with recorded audio that
    /// does (`AudioCenter.signedOut`).
    func signedOut(_ unsent: AudioCenter.UnsentAudio) {
        switch unsent {
        case .keep: hold()
        case .keepUntilDeleted(let deleted):
            hold()
            accountDeleted(deleted)
        case .delete(let account): reset(account: account)
        }
    }

    /// The sign-in ended without the person asking for it. Nothing is saved until the account is
    /// signed in again (`ChunkUploader.hold`).
    private func hold() {
        for writing in unsaved.values {
            write(writing)
            // The save arrives, and its answer finds nobody signed in.
            if writing.isSaving { note(writing, was: writing.version) }
        }
        account = nil
        notes = []
    }

    /// The person signed out: the texts of `account` go with the sign-in, those of every account when
    /// it isn't known whose it was (`ChunkUploader.reset`). `holdsUnsaved` lets the screen say so first.
    func reset(account owner: Int?) {
        account = nil
        notes = []
        guard let owner else {
            unsaved = [:]
            files?.removeAll()
            return
        }
        unsaved = unsaved.filter { $1.account != owner }
        for kept in files?.all() ?? [] where kept.account == owner { files?.remove(kept.key) }
        files?.removeNotes(of: owner)
    }

    /// Whether the phone has a text of `owner` (of anybody when nil) that Loore doesn't.
    func holdsUnsaved(account owner: Int?) -> Bool {
        unsaved.values.contains { owner == nil || $0.account == owner }
            || (files?.all() ?? []).contains { owner == nil || $0.account == owner }
    }

    /// The account is deleted (#777). Its texts stay while it can be restored, as its audio does.
    func accountDeleted(_ deleted: DeletedAccount) {
        guard let end = deleted.audioRemovedAt, deleted.account != account else { return }
        files?.endNotes(of: deleted.account, at: end)
        for var kept in files?.all() ?? [] where kept.account == deleted.account {
            kept.removedAt = end
            files?.write(kept)
        }
        removeEnded()
    }

    /// Never those of the account that is signed in: it isn't deleted.
    func removeEnded() {
        files?.removeEndedNotes(except: account, now: now())
        for kept in files?.all() ?? [] where kept.account != account {
            guard let end = kept.removedAt, end <= now() else { continue }
            unsaved[kept.key] = nil
            files?.remove(kept.key)
        }
    }
}

/// Observes notifications on the main thread for as long as it lives.
private final class Notices {
    private var observers: [NSObjectProtocol] = []

    func on(_ name: Notification.Name, _ act: @escaping @MainActor () -> Void) {
        observers.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { act() }
        })
    }

    deinit { observers.forEach { NotificationCenter.default.removeObserver($0) } }
}
