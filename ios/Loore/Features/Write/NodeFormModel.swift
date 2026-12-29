import Foundation
import Observation

/// What the host passes to a writing form (web `NodeForm` props, map D §4.1).
struct NodeFormConfig {
    struct Edit {
        var nodeId: Int
        var initialContent: String
        var initialPrivacy: PrivacyLevel?
        var initialAIUsage: AIUsage?
        /// The node has a pinned prompt: a text change detaches it.
        var detachPrompt = false
        var hasGeneratedTTS = false
        var hasChildren = false
        /// The node is an AI reply (Circles: in a shared thread it is read by
        /// the one who generated it or by the thread's people, never by everyone).
        var isAIReply = false
        /// Fetched through the X API: the AI usage select offers no Train (#689).
        var trainRefused = false
    }

    var parentId: Int?
    /// The parent's privacy as the host shows it now (a reply). The form follows
    /// it when it changes (an edit of the parent above the form).
    var parentPrivacy: PrivacyLevel?
    /// The AI usage a reply starts with there, as the host shows it now; followed
    /// in the same way.
    var parentAIUsage: AIUsage?
    /// Who reads the shared thread (Circles), as the host shows it now: when it changes, the
    /// form asks for the parent again.
    var parentAudience: NodeAudience?
    /// The parent is the viewer's own (they wrote it, or asked for the AI reply),
    /// as the host knows it; the form's own request for the parent replaces it.
    var parentOwned: Bool?
    var edit: Edit?
    var hidePowerFeatures = false
    var hideAudioUpload = false
    var compact = false
    /// The caret is shown again once the text is laid out (`NodeFormBody.showCaretAgain`);
    /// not in the reply form of a long thread, whose page is as it was (`ThreadRows`).
    var showsCaretAgain = true
    var placeholder: String?
    /// The Write New Entry modal: Agentic Reply and Auto-generate toggles.
    var allowAgenticPrompt = false
    /// A page-specific submit (Text mode, read replies). Skips `POST /nodes/`.
    var submitOverride: ((NodeFormSubmission) async throws -> NodeFormResult)?
    /// A form in a sheet: closes the sheet before another node's page opens from
    /// the form (a quoted entry in the "Not public yet" dialog).
    var leaveForNode: (() -> Void)?

    var isEdit: Bool { edit != nil }
}

/// What a custom submit receives.
struct NodeFormSubmission {
    var content: String
    var parentId: Int?
    var privacy: PrivacyLevel
    var aiUsage: AIUsage
    var streamingSessionId: String?
    /// Goes along as `send_key`: Send pressed again after a lost answer gets the entry that is there (#1008).
    var sendKey: String?
    /// Which form saves a recording, and at which change of its text (docs/DRAFTS.md).
    var formKey: String?
    var revision: Int?
}

/// What the form hands to its host after a successful send (the web's `onSuccess(data)`).
struct NodeFormResult {
    /// The node to open (for an audio upload: the transcribed node).
    var id: Int?
    /// The saved entry, where `id` is the reply to it.
    var entryId: Int?
    /// A pending reply to watch (`?awaitLlm=`).
    var awaitLLM: Int?
    var userNodeId: Int?
    var llmNodeId: Int?
    var promptNodeId: Int?
    var tipId: Int?
    /// Edit: the node's own fields after the save.
    var editedNode: NodeDetail?
    var descendantsUpdated = 0
    /// Replies "apply to my replies" left at Chat: written from X posts (#689).
    var keptFromTrain = 0
    var keptFromTrainMessage: String?
    var spendCapped = false
    /// The cap only the first payment lifts (#438), from the answer.
    var spendCapLiftsWithPayment = false
    /// The day the cap resets, from the answer.
    var spendCapLiftsOn: Date?
    /// A free period's cap: the server's sentence, from the answer.
    var spendCapFreePeriodMessage: String?
    var llmError: String?
    /// Payments on, no AI replies (#438): why the reply was skipped.
    var subscriptionMessage: String?
    /// Why the reply was skipped, as a code. `thread_too_long` (#648) is not
    /// toasted: the entry's page shows the thread's limit and offers a new thread.
    var llmErrorCode: String?
    /// The saved entry's privacy (the answer's, else what was sent): a public or
    /// circles entry gets no automatic reply from the host.
    var privacy: PrivacyLevel?
    /// The press this entry was saved by, where the host asks for the automatic reply (`ReplyOnce`).
    var sendKey: String?
    /// A page-specific submit: `audience_set` of the server's answer.
    var audienceSet = false
}

/// An audio file picked for upload (craft mode).
struct PickedAudioFile: Equatable {
    var url: URL
    var name: String
    var size: Int

    static let maxBytes = 200 * 1024 * 1024
    static let chunkedAbove = 10 * 1024 * 1024
    static let allowedExtensions = [".webm", ".wav", ".m4a", ".mp3", ".mp4", ".mpeg", ".mpga", ".ogg", ".oga", ".flac", ".aac"]
}

/// The writing form's state and its submit decision tree (port of
/// `NodeForm.handleSubmit`, map D §4.5). The view is `NodeFormView`.
@MainActor
@Observable
final class NodeFormModel {
    let config: NodeFormConfig
    @ObservationIgnored private let app: AppState
    /// The sign-in the form was opened in.
    @ObservationIgnored private let signIn: Int
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored var onSuccess: (NodeFormResult) -> Void = { _ in }
    /// Called instead when a form at this place stays open, because something else was written there
    /// after Send (#1014): the host does what the saved entry needs and stays where it is.
    @ObservationIgnored var onSavedMeanwhile: (NodeFormResult) -> Void = { _ in }

    /// What the app has at this place: the text, what was chosen for it, its draft. Every form that
    /// is open here shows the same (`Writing`).
    private(set) var writing: Writing
    /// What was sent, once it is saved: the form goes on showing it, its settings too, until its host
    /// has closed or replaced it. Nothing can be written in it or sent from it any more.
    private var gone: (sent: SentText, showsSelectors: Bool)?
    var isGone: Bool { gone != nil }
    /// The form went away for good (`closed`).
    @ObservationIgnored private var isClosed = false

    /// The text in the box. Beside a file it is empty: "Remove" brings back what was there.
    var content: String {
        get { gone?.sent.content ?? (isBesideFile ? "" : writing.content) }
        set { if gone == nil, !isBesideFile { writing.content = newValue } }
    }
    var error: String?
    var loading = false
    /// A recording without words is one too: "Discard draft" deletes its sound.
    var hasDraft: Bool { gone == nil && (writing.text != nil || writing.sessionId != nil) }
    /// What the person chose, else what the form starts with, or the settings of the recordings whose
    /// words are in the box where these are stricter (A.247).
    /// Only me where a reply can be nothing else.
    var privacy: PrivacyLevel { gone == nil && onlyMe ? .private : settings.privacy ?? .private }
    var aiUsage: AIUsage { settings.aiUsage ?? .off }
    private var settings: ChosenSettings { gone?.sent.settings ?? writing.settings }
    /// The parent's privacy (replying): a public parent of someone else's makes
    /// the reply public.
    var parentPrivacy: PrivacyLevel? { isReply ? writing.placeSettings.ofEntry.privacy : nil }
    /// Circles. What the author picks for an entry of their own (circles and
    /// names for this entry only), and who that resolves to.
    var audience: CircleAudienceState { writing.audience }
    /// Set instead when the node is a reply in a shared thread: its readers
    /// are the thread's, named before sending.
    private(set) var threadAudience: NodeAudience?
    /// A reply under the user's own node that only they read, in a thread
    /// someone else shared (`reply_only_private`): Only me is the one choice.
    private(set) var replyOnlyPrivate = false
    /// Editing an AI reply: what Loore wrote it with, in one sentence (the
    /// server's), shown once somebody else is to read the reply.
    private(set) var writtenWith: String?
    /// The parent is the viewer's own: under a public one the reply may be Private
    /// or Circles (Peter, 2026-11-24: "they should adhere to the form's selection").
    var parentOwned: Bool { writing.placeSettings.isUnderOwn }
    private var isReply: Bool { !config.isEdit && config.parentId != nil }
    @ObservationIgnored private var parentReads = 0
    /// The person changed the privacy / AI usage selector, here or when they wrote
    /// the draft (A.245): the parent's settings arriving later (the form's request
    /// for the parent, an edit of the parent) leave that choice alone (the user's
    /// edit wins). It belongs to the draft, which carries it (`Writing.chosen`).
    var privacyChosen: Bool { writing.chosen.privacy != nil }
    var aiUsageChosen: Bool { writing.chosen.aiUsage != nil }
    /// The simplified form has no selectors, except for a draft that brings a setting (A.245) and for
    /// what was spoken or written under a stricter one than the form starts with (A.247, A.254): the
    /// person sees what will be used and can change it.
    var showsSelectors: Bool {
        gone?.showsSelectors ?? (!config.hidePowerFeatures || writing.chosen != ChosenSettings()
            || writing.unlessChosen != writing.start)
    }
    /// The account's Default AI usage is None (read when the form opens).
    private(set) var accountAIOff = false
    /// The AI usage is the account's Default AI usage (not the parent's or the
    /// entry's): with the selector hidden, Account is where it changes
    /// (`audioDisabledReason`).
    var aiUsageIsAccountDefault: Bool {
        !aiUsageChosen && (writing.place == .newEntry || writing.placeSettings.ofEntry.aiUsage == nil)
    }
    var useAgenticPrompt: Bool {
        didSet { if config.allowAgenticPrompt { defaults.set(useAgenticPrompt, forKey: DefaultsKey.agenticReply) } }
    }
    var useAutoGenerate: Bool {
        didSet { if config.allowAgenticPrompt { defaults.set(useAutoGenerate, forKey: DefaultsKey.autoGenerate) } }
    }

    // Audio upload (craft) and recorded transcripts (M3 dictation).
    var uploadedFile: PickedAudioFile? {
        didSet {
            fileChangedAt = Writing.moment()
            if uploadedFile == nil, writing.place == .newEntry { writing.holdsNothing() }
            // It gives a new entry an original recording, which the picker names.
            audience.holdsFile = isBesideFile
        }
    }
    @ObservationIgnored private var fileChangedAt = Date.distantPast
    /// A file is chosen: it is sent, and the text beside it isn't.
    var isBesideFile: Bool { !config.isEdit && uploadedFile != nil }
    private(set) var isUploading = false
    private(set) var uploadProgress = 0
    private(set) var transcriptionStatus: TaskStatus?
    private(set) var transcriptionProgress = 0
    /// Set when a recording's transcript is in the form (saved through `save-as-node`).
    var streamingSessionId: String? { writing.sessionId }
    /// What the server says about the recording whose text is in the box.
    var recordingNote: String? { writing.recordingNote }
    /// True while the dictation recorder runs (M3).
    var isRecording: Bool { writing.isRecording }
    /// The text of a recording on offer is on its way into the box.
    var isRecoveringAudio: Bool { writing.isRecovering }
    /// A recording's text is still coming into the box: nothing can be sent, recorded or discarded.
    var isRecordingBusy: Bool { writing.isRecordingBusy }

    /// What became of the last press at a recording on offer, when it did not work.
    private(set) var offerProblem: String?
    private(set) var isDiscardingRecording = false
    /// The recording's text, or its discard, on its way; tests await it.
    @ObservationIgnored private(set) var offerTask: Task<Void, Never>?
    /// The recording whose text this form has asked for.
    @ObservationIgnored private var recovers: InterruptedDraft?
    /// The view's way to make a change of the text that isn't the person's while they may be writing
    /// in it. The change says where a place in the older text is in the newer one.
    @ObservationIgnored var whileWriting: (_ change: () -> (Int) -> Int) -> Void = { _ = $0() }
    @ObservationIgnored private let leftRecording: LeftRecording

    /// A recording that waits in this place (#389, A.247): left behind (the app was closed, the
    /// form went away), or held by another tab or device that sends no audio. The person is asked
    /// first: its text comes into the box, or it is discarded, or left where it is. Not while another
    /// recording's text is in the box, or on its way: an entry has the audio of one.
    var offer: RecordingOffer? {
        guard gone == nil, let recording = writing.recordingOnOffer, !isRecordingBusy, streamingSessionId == nil,
              uploadedFile == nil else { return nil }
        return RecordingOffer(recording, inForm: true)
    }

    // Dialog chain (TTS → apply-to-replies → split → public reply), and the
    // server's "quotes an entry that isn't public" refusal after a send. One
    // presenter shows whichever is current, so a chain swaps the card in place
    // (two full-screen covers cannot dismiss and present at once).
    enum Dialog: Equatable { case tts, scope, split, publicReply, circleReply, discard, quotesNotPublic(QuotesNotPublic) }
    var dialog: Dialog?
    var showTtsDialog: Bool { dialog == .tts }
    var showScopeDialog: Bool { dialog == .scope }
    var showSplitDialog: Bool { dialog == .split }
    var showPublicReplyDialog: Bool { dialog == .publicReply }
    var quotesRefusal: QuotesNotPublic? {
        if case .quotesNotPublic(let refusal)? = dialog { return refusal }
        return nil
    }
    private(set) var pendingPaste: String?
    @ObservationIgnored private var splitAcknowledged = false
    @ObservationIgnored private var pendingRegenerateTts: Bool?
    /// The submit a dialog answer started; tests await it.
    @ObservationIgnored private(set) var dialogSubmit: Task<Void, Never>?

    @ObservationIgnored private var started = false
    /// Another draft that lies at this place (#1014), offered below the box: copied or discarded, never
    /// loaded by itself. An edit that was written before the entry changed (#761) can be used while the
    /// form shows the entry's text.
    var olderDraft: Draft.OlderEdit? { gone == nil ? writing.older : nil }
    /// When the entry last changed (the box's words).
    var entryChangedAt: Date? { writing.entryChangedAt }
    /// What was sent from here is saved as this entry, and the text was changed since (#1014).
    var savedMeanwhile: Writing.SavedMeanwhile? { gone == nil ? writing.savedMeanwhile : nil }
    /// The server could not say whether the place has a draft. It is asked again, and the form can be
    /// written in meanwhile (#1024).
    private(set) var draftNotChecked = false
    @ObservationIgnored private var asking: Task<Void, Never>?
    @ObservationIgnored private let firstRetry: TimeInterval
    /// INTRODUCED HEURISTIC (the web's): asked again after three seconds, then after twice as long
    /// each time, at most every thirty, and at once when the connection is back.
    static let longestRetry: TimeInterval = 30
    /// The phone's copy of the place's key (`SendKeys`) when the form opened.
    @ObservationIgnored private var keyBefore: String?
    /// The parent's settings were asked for, so what a reply starts with is known.
    @ObservationIgnored private var isParentRead = false
    /// The edit's Save was refused: the entry changed since the form was opened
    /// (#799). The form keeps its text; `error` says what to do and the view
    /// offers "Copy my text".
    private(set) var newerVersion = false
    /// The entry's text this edit form works on: `initialContent`, then the
    /// entry as the server has it, read when the form opens (#799 review: the
    /// page that opened it may still show an older text). Its Save sends it
    /// as `base_content`, and its draft is filed under it.
    var base: String { writing.base ?? "" }
    /// False while an edit form reads the entry and its draft: the editor waits,
    /// so no typing lands on the page's older text.
    private(set) var ready: Bool
    /// The entry's privacy and AI usage as an edit form knows them: the page's, then the
    /// entry's as just read (#799 second review). A Save that changes either
    /// asks whether replies follow.
    var openedPrivacy: PrivacyLevel? { config.isEdit ? writing.placeSettings.ofEntry.privacy : nil }
    var openedAIUsage: AIUsage? { config.isEdit ? writing.placeSettings.ofEntry.aiUsage : nil }

    /// The privacy levels every route a new top-level entry may go to takes:
    /// `/textmode/start` takes private, anonymous and public (backend
    /// textmode.py `VALID_PRIVACY_LEVELS`), so not "circles".
    static let newEntryPrivacy: Set<PrivacyLevel> = [.private, .public]

    /// The account's default privacy, or a draft's, as a new entry may be sent
    /// with it: Private for one the routes refuse.
    static func newEntryDefaultPrivacy(_ accountDefault: PrivacyLevel) -> PrivacyLevel {
        newEntryPrivacy.contains(accountDefault) ? accountDefault : .private
    }

    static let aiOffReason = "Set AI Usage to Chat or Train to record or upload audio — transcription needs AI access."
    static let aiOffReasonAccount =
        "Set Default AI usage to Chat or Train in Account to record or upload audio — transcription needs AI access."
    static let aiOffReasonCraft =
        "This entry's AI usage is None. Turn on craft mode in More to choose Chat or Train and record or upload audio — transcription needs AI access."

    /// What the form says when its Save was refused for a newer version (#799).
    static let newerEntryEditMessage =
        "There's a newer version of this entry, so your edit wasn't saved. Your text is still here: copy it, go back and open the entry again, then apply your changes to the newer version."

    /// `saveDelay`: the draft's pause; `firstRetry`: before the draft is asked for again; `lookInterval`:
    /// between two looks for the text of a recording; `now`: how long they have brought nothing new
    /// (tests give others).
    init(config: NodeFormConfig, app: AppState, defaults: UserDefaults = .standard,
         saveDelay: TimeInterval = 1, firstRetry: TimeInterval = 3, lookInterval: TimeInterval = 3,
         now: @escaping () -> Date = Date.init) {
        self.config = config
        leftRecording = LeftRecording(api: app.api, uploader: app.audio.uploader, lookAgainAfter: lookInterval, now: now)
        self.app = app
        signIn = app.signIns
        self.defaults = defaults
        self.firstRetry = firstRetry
        let writing = Writing(at: WritingPlace(nodeId: config.edit?.nodeId, parentId: config.parentId),
                              account: app.user?.id, base: config.edit?.initialContent, api: app.api, in: app.writings,
                              saveDelay: saveDelay)
        self.writing = writing
        ready = !config.isEdit
        let user = app.user
        // A new top-level entry (a new thread) starts from the account's
        // defaults, with craft mode on or off: the simplified form sends them
        // and the full form's selectors start at them (Peter, 2026-12-14, as the
        // web's NodeForm). Nothing is remembered from an earlier entry. An edit
        // shows the entry's own settings; a reply follows its thread (the
        // parent's, read in `start`).
        let newEntry = !config.isEdit && config.parentId == nil
        // An account default a new entry cannot be sent with (Circles, which only
        // the API can set; `/textmode/start`, where an agentic entry and Text mode
        // go, refuses it, backend textmode.py) gives Private, so a form whose
        // selectors are hidden never sends a value the server refuses.
        let accountPrivacy = user?.defaultPrivacyLevel ?? .private
        let defaultPrivacy = newEntry ? Self.newEntryDefaultPrivacy(accountPrivacy) : accountPrivacy
        // A new thread starts at None while the account is (Peter, 2026-12-14). A reply keeps its
        // thread's setting (below): the account's None alone stops every request, and the thread
        // works again once the account allows AI.
        accountAIOff = AccountAI.off(user?.defaultAIUsage)
        writing.placeSettings.take(ChosenSettings(privacy: defaultPrivacy, aiUsage: user?.defaultAIUsage ?? .off),
                                   from: newEntry ? .known(Writing.moment()) : .account)
        if let edit = config.edit {
            writing.placeSettings.take(ChosenSettings(privacy: edit.initialPrivacy, aiUsage: edit.initialAIUsage), from: .page)
        }
        func persisted(_ key: String) -> Bool {
            guard config.allowAgenticPrompt else { return false }
            return defaults.object(forKey: key) == nil ? true : defaults.bool(forKey: key)
        }
        useAgenticPrompt = persisted(DefaultsKey.agenticReply)
        useAutoGenerate = persisted(DefaultsKey.autoGenerate)
        app.writings.opened(self)
    }

    var isOnline: Bool { NetworkStatus.shared.isOnline }

    /// Goes on with what the phone has here, asks for the place's draft and, for replies, for the
    /// parent's settings. Call once.
    func start() async {
        guard !started else { return }
        started = true
        if let edit = config.edit {
            // An edit that waits on the phone is one of a certain text of the entry.
            if app.writings.hasUnsaved(at: writing.place) {
                await readCurrentEntry(edit)
                goOn()
                answered(await question())
            } else {
                async let asked = question()
                await readCurrentEntry(edit)
                let answer = await asked
                if goOn() { answered(await question()) } else { answered(answer) }
            }
            await readAudience(edit)
            ready = true
            return
        }
        // Before the draft is asked for: an answer that comes meanwhile takes both away.
        keyBefore = SendKeys.copy(parentId: config.parentId, defaults: defaults)
        if !config.hidePowerFeatures {
            readersAtOpening = DraftReaders.copy(parentId: config.parentId, user: app.user?.id, defaults: defaults)
        }
        if isReply {
            writing.placeSettings.take(ChosenSettings(privacy: config.parentPrivacy, aiUsage: config.parentAIUsage),
                                       isOwn: config.parentOwned, from: .page)
        }
        goOn()
        async let parent: Void = readParent()
        let answer = await question()
        // Where the server doesn't say what a recording has (an older one), its text has what the form
        // starts with: the entry's above, not the account's.
        if let draft = answer.found?.draft, draft.sessionId != nil, draft.recorded == nil { await parent }
        answered(answer)
        await parent
        isParentRead = true
        if !isClosed { writing.recordingOnOffer = offeredHere(writing.recordingOnOffer) }
    }

    /// The form went away for good. What is on its way into it stays with Loore, and a Send goes on.
    func closed() {
        guard !isClosed else { return }
        isClosed = true
        asking?.cancel()
        if let recovers { writing.recordingLeft(recovers) }
        app.writings.closed(self)
    }

    // MARK: What this place has already

    /// What the app has here that the server doesn't know yet comes first: a text that isn't saved,
    /// or what another open form has.
    /// - Returns: whether there is something.
    @discardableResult
    private func goOn() -> Bool {
        guard let next = app.writings.next(insteadOf: writing) else { return false }
        join(next)
        return true
    }

    /// This form goes on with `other`; nothing was written in it yet.
    private func join(_ other: Writing) {
        let own = writing
        writing = other
        if other.place == .newEntry { other.defaultsAre(own.start) } else { other.placeSettings.take(own.placeSettings) }
        writing.chosenBefore(own.chosen)
        writing.openAgain()
        takeKey()
        // One that waited on the phone: its people are kept there beside it.
        restoreReaders()
    }

    /// A text that was here before comes with its key. Another form may be sending the two right now
    /// (the page left and opened again): its answer takes the phone's copy away, and this text stays.
    private func takeKey() {
        guard !config.isEdit, writing.text != nil, writing.sendKey == nil else { return }
        writing.sendKey = SendKeys.copy(parentId: config.parentId, defaults: defaults) ?? keyBefore
    }

    private struct Answer {
        /// nil: the server couldn't be asked.
        var found: Writing.Found?
        /// It gave no answer, or can't answer now. A refusal stays one.
        var isNotNow = false
        /// What this form had when it asked.
        var asked: Writing.State
        /// How often the connection had come back by then.
        var online: Int
    }

    /// What the server has here, once what is on its way there has arrived.
    private func question() async -> Answer {
        await app.writings.arrived(at: writing.place)
        let writing = writing
        let (asked, online) = (writing.state, WakeSignal.online.count)
        do {
            return Answer(found: try await writing.find(), asked: asked, online: online)
        } catch {
            return Answer(isNotNow: (error as? APIError)?.isNotReached == true, asked: asked, online: online)
        }
    }

    private func answered(_ answer: Answer) {
        guard !isClosed, gone == nil else { return }
        draftNotChecked = answer.isNotNow
        guard let found = answer.found else {
            writing.couldNotAsk()
            guard answer.isNotNow else { return }
            // Without an answer the text of another form that is open here is the newest there is.
            if isUntouched, let other = app.writings.other(than: writing, where: { $0.text != nil }) { join(other) }
            askAgain(after: answer)
            return
        }
        // On offer in the text that the form goes on with (below).
        defer {
            if !isRecordingBusy {
                writing.recordingOnOffer = offeredHere(found.recording.flatMap { writing.leftThere.contains($0.sessionId) ? nil : $0 })
            }
        }
        guard let draft = found.draft, !draft.content.isEmpty else {
            // A recording without a text yet can lie over another draft.
            writing.offer(found.draft?.olderDraft, entryChangedAt: found.draft?.entryUpdatedAt)
            // The key of a text that is no longer there (the app was ended while a saved entry's draft
            // was being deleted) must not meet the same words written anew. After a press here the key
            // is this text's own.
            if found.isNone, writing.place == .newEntry { app.writings.noneElse() }
            if found.isNone, writing.sendKey == nil,
               !app.writings.isOnTheWay(SendKeys.copy(parentId: config.parentId, defaults: defaults), at: writing.place) {
                forgetSendKey()
            }
            return
        }
        if writing.goesOn(with: draft, asked: answer.asked) {
            writing.offer(draft.olderDraft, entryChangedAt: draft.entryUpdatedAt)
        } else if config.isEdit, draft.olderThanEntry {
            // Saved before the entry changed (a ticked checkbox, an edit on another device): loaded in
            // place of the entry's text, its Save would put the older text over the newer one (#761).
            // The form keeps the entry's text and offers the draft.
            writing.offer(Draft.OlderEdit(draft), entryChangedAt: draft.entryUpdatedAt)
        } else if isUntouched, let other = app.writings.other(than: writing, where: { $0.goesOn(with: draft) }) {
            join(other)
            writing.offer(draft.olderDraft, entryChangedAt: draft.entryUpdatedAt)
        } else if isUntouched || (!hasBegun && writing.content == draft.content) {
            // What was chosen for its recording can still be on the way there.
            let saved = allowedHere(draft.chosen)
            writing.show(draft, settings: draft.sessionId.map { newest($0, over: saved) } ?? saved, saved: saved,
                         recorded: draft.sessionId.map { newest($0, over: draft.recorded ?? saved) })
            restoreReaders()
            takeKey()
            writing.offer(draft.olderDraft, entryChangedAt: draft.entryUpdatedAt)
        } else if draft.version == nil, !config.isEdit, !hasBegun {
            writing.showBefore(draft, settings: allowedHere(draft.chosen))
            restoreReaders()
            takeKey()
        } else {
            // Something was begun here before the answer came (#1014): both stay.
            writing.offer(Draft.OlderEdit(draft), entryChangedAt: draft.entryUpdatedAt)
        }
    }

    /// A recording was begun here, a file chosen, or Send pressed.
    private var hasBegun: Bool { isRecordingBusy || writing.sessionId != nil || isBesideFile || writing.sending > 0 }

    /// Nothing is in the box yet either.
    private var isUntouched: Bool { !writing.isWritten && !hasBegun }

    /// After a pause, or at once when the connection is back, also if it came back during the last question.
    private func askAgain(after first: Answer) {
        guard asking == nil else { return }
        asking = Task { [weak self, firstRetry] in
            var (last, wait) = (first, firstRetry)
            repeat {
                if WakeSignal.online.count == last.online { await Poller.sleep(wait, wake: .online) }
                wait = min(wait * 2, Self.longestRetry)
                guard !Task.isCancelled, let self else { return }
                last = await self.question()
                self.answered(last)
            } while self?.draftNotChecked == true
            self?.asking = nil
        }
    }

    /// An edit form works on the entry as the server has it now (#799 review):
    /// after a refused Save the thread page still shows the older text, and a
    /// form opened on it would type into the older edit's draft. The editor
    /// takes the current text (it is untouched: it waits until `ready`), and so
    /// do the Save's base and the draft's. Offline: the page's copy (its Save is
    /// still checked against the stored text).
    private func readCurrentEntry(_ edit: NodeFormConfig.Edit) async {
        let asked = Writing.moment()
        guard let fresh = try? await app.api.nodeDetail(edit.nodeId) else { return }
        writing.entryIs(fresh.editText)
        // Its privacy and AI usage too (#799 second review): a page left open
        // may still show Public after the entry was made Private elsewhere, and
        // a Save from it would make the newer text public. One the person picked
        // in the selector stays theirs (#797), even when it is the page's value.
        writing.placeSettings.take(ChosenSettings(privacy: fresh.privacyLevel, aiUsage: fresh.aiUsage), from: .known(asked))
    }

    /// Editing (Circles): what the entry is shared with now, to seed the picker; or, for a reply in a
    /// shared thread, the thread's people. Another form that is open here may have it already.
    private func readAudience(_ edit: NodeFormConfig.Edit) async {
        guard circlesOn, let answer = try? await app.api.get(APIPath.nodeAudience(edit.nodeId), as: NodeAudienceAnswer.self)
        else { return }
        // Its readers can play the original recording; the picker says so.
        audience.entryHasRecording = answer.hasRecording
        if edit.isAIReply { writtenWith = answer.writtenWith }
        if let own = answer.audience, own.isEntry, own.isAuthor {
            if audience.startedNames == nil {
                audience.seed(circleIds: own.circleIds ?? [], usernames: own.usernames ?? [],
                              readsOnlyThread: own.readsOnlyThread)
            }
        } else {
            threadAudience = answer.threadAudience ?? answer.audience.flatMap { $0.isEntry ? nil : $0 }
        }
        // The entry has a discussion above it: that can be shared with
        // the entry's people too, or taken back.
        if let path = answer.threadPath, threadAudience == nil, !audience.offersSharePath {
            audience.offerSharePath(shared: path.shared)
        }
    }

    /// The parent's privacy now (on load, and after it was edited while the form
    /// was open): the reply takes it, unless the person chose the reply's level
    /// themselves (a Private picked before the parent loaded must not turn Public).
    /// A public parent of someone else's pins the reply to public whatever was
    /// chosen (and the public-reply question comes back). The text typed so far stays.
    func parentPrivacyChanged(_ level: PrivacyLevel) { changedAbove(ChosenSettings(privacy: level)) }

    /// The parent's AI usage was changed while the form was open: the reply takes it, unless
    /// the person chose the reply's themselves. At once as the page has it, then as the server
    /// names it for a reply, which looks through some entries (`reply_ai_usage`).
    func parentAIUsageChanged(_ usage: AIUsage) async {
        changedAbove(ChosenSettings(aiUsage: usage))
        await readParent()
    }

    /// The parent was shared or taken back while the form was open (Circles): the reply is read
    /// by the thread's people of now, as the server names them.
    func parentAudienceChanged() async {
        await readParent()
    }

    private func changedAbove(_ new: ChosenSettings) {
        if isReply { writing.placeSettings.take(new, from: .known(Writing.moment())) }
    }

    /// What a reply takes from its parent, as the server has it now. Where a page has changed it since
    /// the question, the answer is the older one.
    private func readParent() async {
        guard isReply, let parentId = config.parentId else { return }
        parentReads += 1
        let (asked, read) = (Writing.moment(), parentReads)
        guard let parent = try? await app.api.nodeDetail(parentId) else { return }
        // An AI reply belongs to the user who asked for it.
        let ownerId = parent.nodeType == .llm ? parent.parentUserId : parent.user?.id
        writing.placeSettings.take(ChosenSettings(privacy: parent.privacyLevel, aiUsage: parent.replyAIUsage ?? parent.aiUsage),
                                   isOwn: ownerId != nil && ownerId == app.user?.id, from: .known(asked))
        // Asked for its readers again meanwhile: only that answer names them.
        guard read == parentReads else { return }
        // A shared thread (Circles): the reply is read by its people. As on the web without
        // asking `circlesOn`: the server names readers only while Circles is on for the
        // account, whose data here may be from before it was switched on.
        threadAudience = parent.audience
        // Under the user's own Only-me node in someone else's shared
        // thread the reply is Only me (the server refuses the rest).
        replyOnlyPrivate = circlesOn && parent.replyOnlyPrivate
        // The draft can have come before this.
        if lockPrivacy || onlyMe { writing.threadDecides() }
        // A new entry under the user's own node, in a thread that is
        // not shared: sharing it can take the discussion above along. Offered
        // once: a tick set there stays when the parent is read again.
        if circlesOn, threadAudience == nil, !replyOnlyPrivate, ownsNode(parent), !audience.offersSharePath {
            audience.offerSharePath()
        }
    }

    /// The person picked a level in the selector: saved with the draft at once.
    func choosePrivacy(_ level: PrivacyLevel) { choose(ChosenSettings(privacy: level)) }

    /// The person picked an AI usage in the selector: saved with the draft at once.
    func chooseAIUsage(_ usage: AIUsage) { choose(ChosenSettings(aiUsage: usage)) }

    private func choose(_ setting: ChosenSettings) {
        if gone == nil { writing.choose(setting) }
    }

    /// The people the draft is to be shared with, as the form found them on the phone. They were chosen for
    /// one text, and are forgotten with it: what comes into the form later is not for them.
    @ObservationIgnored private var readersAtOpening: DraftReaders?

    /// What a draft or a recording brings, as this place may have it. Circles only where it is switched
    /// on, and not where the thread decides who reads the reply. The draft of a reply whose thread is gone
    /// goes on as a new entry's.
    private func allowedHere(_ settings: ChosenSettings) -> ChosenSettings {
        var settings = settings
        if settings.privacy == .circles {
            if !circlesOn {
                settings.privacy = .private
            } else if lockPrivacy || onlyMe {
                settings.privacy = nil
            }
        } else if !config.isEdit, config.parentId == nil {
            settings.privacy = settings.privacy.map(Self.newEntryDefaultPrivacy)
        }
        return settings
    }

    /// A text for Circles is the form's now. It comes with the people kept on this phone, else with
    /// nobody yet: then Send asks for them. Those chosen here already stay.
    private func restoreReaders() {
        guard writing.chosen.privacy == .circles, audience.isUntouched, let readersAtOpening else { return }
        audience.restore(readersAtOpening)
    }

    /// The account's Default privacy or AI usage changed while this new-entry
    /// form was kept (in Account, with Text mode or the sheet left open): an
    /// untouched value follows the new default; one picked in the selector stays
    /// (the review of the Android port, 2026-12-14). A form that holds something takes only
    /// a stricter default (A.254).
    /// Called by the view when the defaults change, and before each send.
    func followAccountDefaults() {
        guard let user = app.user else { return }
        // The account's None (PR 917) follows the account too, for every form:
        // a kept form stops offering requests when it goes to None, and offers
        // them again when it allows AI.
        accountAIOff = AccountAI.off(user.defaultAIUsage)
        guard !config.isEdit, config.parentId == nil else { return }
        writing.defaultsAre(ChosenSettings(privacy: Self.newEntryDefaultPrivacy(user.defaultPrivacyLevel),
                                           aiUsage: user.defaultAIUsage))
    }

    /// The form left the screen: what is still in its pause is saved now.
    func formDisappeared() {
        Task { await writing.suspend() }
    }

    /// Replying under someone else's public node: the reply is public (#228),
    /// whatever the account's default. Under a public node of the viewer's own it starts
    /// at Public (the parent's level) and the selector stays free.
    var publicParentLock: Bool { parentPrivacy == .public && !parentOwned }

    /// Replying under someone else's public node: public (above). Replying in a
    /// shared thread (Circles): the reply is "circles", read by the thread's
    /// people (the server enforces both).
    var effectivePrivacy: PrivacyLevel {
        if publicParentLock { return .public }
        if !config.isEdit && threadAudience != nil { return .circles }
        if !config.isEdit && replyOnlyPrivate { return .private }
        return privacy
    }

    /// The form offers Only me alone (see `replyOnlyPrivate`).
    var onlyMe: Bool { !config.isEdit && replyOnlyPrivate }

    /// The node is the user's own (an AI reply: the one they asked for).
    private func ownsNode(_ node: NodeDetail) -> Bool {
        guard let me = app.user else { return false }
        if node.user?.id == me.id { return true }
        guard node.nodeType == .llm else { return false }
        if let human = node.humanOwnerUsername, !human.isEmpty { return human == me.username }
        return node.parentUserId == me.id
    }

    /// The selector is fixed: under someone else's public node, and in a shared
    /// thread (Circles).
    var lockPrivacy: Bool { publicParentLock || (!config.isEdit && threadAudience != nil) }

    /// "This reply will be public" asks first: a public reply under a public node.
    var asksPublicReply: Bool { parentPrivacy == .public && effectivePrivacy == .public }

    // MARK: Circles

    var circlesOn: Bool { app.capabilities.circlesEnabled }

    /// An entry of the author's own that is being shared with circles / named
    /// people (not a reply in a shared thread, whose readers are the thread's).
    var sharesEntry: Bool { circlesOn && privacy == .circles && threadAudience == nil }

    /// The people who see a reply in the shared thread, except the one writing.
    var threadAudienceNames: [String]? {
        threadAudience.map { CirclesWording.replyAudienceNames($0, me: app.user?.username) }
    }

    /// An existing reply in someone else's shared thread: Everyone is not its
    /// writer's to choose.
    var lockPublic: Bool { config.isEdit && threadAudience != nil && threadAudience?.isAuthor == false }

    /// An AI reply in a shared thread: the choices are Only me and the
    /// thread's people. Everyone is left out.
    var hidePublic: Bool { config.edit?.isAIReply == true && threadAudience != nil }

    private var audienceChanged: Bool { sharesEntry && audience.changed }

    /// The people this draft is to be shared with, kept with it on the phone (`DraftReaders`).
    var draftReaders: DraftReaders? { gone == nil && sharesEntry ? writing.draftReaders : nil }

    /// Once the person has chosen who can read the entry. The view calls it when the choice changes.
    func keepDraftReaders() {
        guard !config.isEdit, gone == nil, privacyChosen else { return }
        DraftReaders.keep(draftReaders, parentId: config.parentId, defaults: defaults)
    }

    /// The second step for entries created on a path that carries no audience
    /// (a recording, an upload, a Text-mode start): until this lands the entry
    /// is "circles" with nobody chosen, which only its author reads. A refusal
    /// leaves it that way and says so; without Loore's own answer the entry may
    /// be shared, and the form says that.
    ///
    /// An entry is shared once (`docs/SEND-ONCE.md`): `alreadySet` is the server's `audience_set`,
    /// and `if_unset` asks it to change nothing when another form with the same entry was faster.
    /// What the author changed since then stays, and the form says to look when it differs.
    private func shareCreated(_ createdId: Int?, _ sent: SentText, alreadySet: Bool = false) async {
        guard let sharing = sent.sharing, let createdId else { return }
        // The entry only: an AI reply made along with it stays the
        // author's own until they choose to share it.
        var body = sharing.fields
        body["if_unset"] = .bool(true)
        do {
            var before = alreadySet
            if !before {
                before = try await app.api.put(APIPath.nodeAudience(createdId), json: .object(body),
                                               as: NodeAudienceSetAnswer.self).alreadySet
            }
            if before, !(await sharedAsChosen(createdId, sharing)) {
                app.toasts.show("The entry is saved and was shared before. Open it to see who can read it.", duration: 12)
            }
        } catch {
            guard (error as? APIError)?.answeredByLoore == true else {
                app.toasts.show("The entry is saved. Loore got no answer about sharing it. Open the entry to see who can read it.", duration: 12)
                return
            }
            let why = (error as? APIError)?.userMessage(fallback: "") ?? error.localizedDescription
            app.toasts.show("The entry is saved and no other user can read it. Sharing it did not work: \(why)", duration: 12)
        }
    }

    /// The entry's readers are the ones it was sent with. False too when nobody could be asked.
    private func sharedAsChosen(_ id: Int, _ sharing: SentText.Sharing) async -> Bool {
        guard let answer = try? await app.api.get(APIPath.nodeAudience(id), as: NodeAudienceAnswer.self),
              let now = answer.audience else { return false }
        return CircleAudienceState.key(circleIds: now.circleIds ?? [], names: now.usernames ?? []) == sharing.key
            && now.readsOnlyThread == sharing.readers.threadOnly
            && (answer.threadPath?.shared ?? false) == sharing.sharesPath
    }

    /// A public or circles entry gets no automatic reply (Peter, 2026-11-12): the
    /// Auto-generate toggle shows off and can't be turned on. The stored
    /// preference stays as the user set it, for private entries.
    var autoGenerateLocked: Bool { effectivePrivacy.isSharedWithOthers }

    /// What a send does about the automatic reply.
    var autoGenerateOn: Bool { useAutoGenerate && !autoGenerateLocked }

    /// With the selectors not shown (craft mode off), a new top-level entry that
    /// will not be private says so near Send: the Log's simplified Write New
    /// Entry and Text mode (Peter, 2026-12-11, "yes pls" to one line "This entry
    /// will be public" when it is not Private). Only Private and Public can be
    /// sent from these forms (`newEntryPrivacy`), so Public is the one line.
    var hiddenPrivacyNotice: String? {
        guard !showsSelectors, !config.isEdit, config.parentId == nil else { return nil }
        return effectivePrivacy == .public ? Self.publicEntryNotice : nil
    }

    static let publicEntryNotice = "This entry will be public."
    static let recovering = "Transcribing recovered audio..."

    /// An uploaded audio file's two reply decisions (#342, the web's NodeForm):
    /// for a new top-level entry with AI usage not None, Agentic Reply (a
    /// textmode system node) and Auto-generate (a reply once the transcript
    /// exists), as a typed or recorded entry makes them. Sent as `agentic` and
    /// `auto_generate` with the file or the chunked upload's init.
    var uploadReplyOptions: (agentic: Bool, autoGenerate: Bool) {
        let topLevelWithAI = config.parentId == nil && aiUsage != .off
        return (topLevelWithAI && useAgenticPrompt, topLevelWithAI && autoGenerateOn && config.allowAgenticPrompt)
    }

    var showsAgenticToggles: Bool {
        config.allowAgenticPrompt && !config.isEdit && config.parentId == nil && !config.hidePowerFeatures
            && aiOn
    }

    /// Whether this entry's text may go to a model: its own AI usage and the
    /// account's (Peter, 2026-12-14). Record, Upload and the reply toggles follow it.
    var aiOn: Bool { aiUsage != .off && !accountAIOff }

    var canSubmit: Bool {
        (!content.jsTrimmed.isEmpty || isBesideFile) && !loading && !isGone && isOnline && !isRecordingBusy
    }

    /// Why Record / Upload are unavailable (the web's tooltip, #62). With the
    /// AI usage selector hidden (craft mode off) it names a place the person
    /// can reach: Account's Default AI usage when the form took it from there
    /// (every new entry), else craft mode, which shows the selector (a reply's
    /// thread, an entry's own setting).
    var audioDisabledReason: String? {
        // With the account set to None the Account page's setting is the one that
        // matters, also in the full form (choosing Chat here would not help).
        if accountAIOff { return Self.aiOffReasonAccount }
        if aiUsage == .off {
            if showsSelectors { return Self.aiOffReason }
            return aiUsageIsAccountDefault ? Self.aiOffReasonAccount : Self.aiOffReasonCraft
        }
        if !isOnline { return "You're offline — reconnect to record or upload audio." }
        if isRecording { return "Finish the current recording first." }
        if isRecoveringAudio { return Self.recovering }
        return nil
    }

    var sendLabel: String {
        if isUploading { return "Uploading... \(uploadProgress)%" }
        if loading && transcriptionStatus == .processing && transcriptionProgress > 0 {
            return "Transcribing... \(transcriptionProgress)%"
        }
        if loading && transcriptionStatus == .pending { return "Waiting to transcribe..." }
        if loading { return "Sending..." }
        if sharesEntry && !config.hidePowerFeatures { return audience.shareLabel() }
        return "Send"
    }

    // MARK: Typing

    /// The text changed (typing or paste). Mirrors the web's onChange/onPaste.
    func contentChanged(from old: String, to new: String) {
        guard gone == nil else { return }
        // The box is closed while a recording's text comes into it (`isRecoveringAudio`): its words
        // so far are the person's only with all of it and its settings.
        if isRecoveringAudio, writing.spoken.hasWords {
            content = old
            return
        }
        // A paste that pushes the entry over the cap is intercepted (the web's
        // onPaste); typing one character past it is left to the submit check.
        if new.jsLength > nodeCharCap && new.jsLength - old.jsLength > 1 {
            content = old
            if config.isEdit || config.submitOverride != nil {
                error = "Pasting this would make the entry \(jsLocaleNumber(new.jsLength)) characters — above the \(jsLocaleNumber(nodeCharCap))-character limit."
                return
            }
            pendingPaste = new
            dialog = .split
            return
        }
        writing.wrote()
        // Emptied: what comes next is new.
        if !new.jsTrimmed.isEmpty { keepDraftReaders() } else if !old.jsTrimmed.isEmpty { forgetSendKey() }
    }

    /// HEURISTIC (A.241): "Discard draft" asks first for a text longer than
    /// this (web `ASK_BEFORE_DISCARD_CHARS`).
    static let askBeforeDiscardChars = 200

    func discardPressed() {
        if content.jsTrimmed.jsLength > Self.askBeforeDiscardChars {
            dialog = .discard
        } else {
            discardDraft()
        }
    }

    func answerDiscard() {
        dialog = nil
        discardDraft()
    }

    /// "Discard draft": the text goes, and with it what was chosen for it. The form shows
    /// what it starts with again. A recording whose text is still to come goes on, and what was
    /// chosen stays with it: all of its text comes. Another draft on offer stays (#766).
    func discardDraft() {
        forgetSendKey()
        offerProblem = nil
        writing.discard()
    }

    // MARK: Another draft on offer (#761, #766, #1014)

    /// The words above its text; nil: there is none.
    var olderDraftNote: String? {
        olderDraft.map {
            Self.olderDraftNotice($0, isEdit: config.isEdit, entryChangedAt: entryChangedAt, formShowsNewerText: hasDraft)
                + Self.olderDraftSettings($0, formShows: settings)
        }
    }

    /// What was chosen for it, where that is stricter than what the form shows: a text copied from it
    /// gets the form's settings.
    static func olderDraftSettings(_ older: Draft.OlderEdit, formShows shown: ChosenSettings) -> String {
        let its = (older.recorded ?? older.chosen).stricter(than: shown)
        let stricter = [its.privacy.flatMap { privacyNames[$0] }, its.aiUsage.flatMap { aiUsageNames[$0] }].compactMap { $0 }
        return stricter.isEmpty ? "" : " It was set to \(stricter.joined(separator: " and "))."
    }

    private static let privacyNames: [PrivacyLevel: String] = [.private: "Private", .circles: "Circles"]
    private static let aiUsageNames: [AIUsage: String] = [.off: "AI usage None", .chat: "AI usage Chat"]

    /// When it was written, and what to do with it.
    static func olderDraftNotice(_ older: Draft.OlderEdit, isEdit: Bool, entryChangedAt: Date?,
                                 formShowsNewerText: Bool, timeZone: TimeZone = .current) -> String {
        let saved = LooreDateFormat.dateTime(older.updatedAt, timeZone: timeZone)
        let from = saved.isEmpty ? "" : " from \(saved)"
        if !isEdit { return "An older draft\(from), not sent. Copy what you need into the form." }
        if !older.olderThanEntry { return "Another unsaved edit\(from). Copy what you need into the form." }
        let changed = entryChangedAt.map { " (\(LooreDateFormat.dateTime($0, timeZone: timeZone)))" } ?? ""
        return "Your unsaved edit\(from). The entry changed after it\(changed), so the form shows "
            + (formShowsNewerText ? "what you typed since." : "the entry as it is now.")
    }

    /// "Use my edit" is offered for an edit from before the entry changed, while the form still
    /// shows the entry's text: it never replaces text typed here.
    var canUseOlderDraft: Bool { olderDraft?.olderThanEntry == true && content == base }

    /// "Use my edit": it becomes the form's text and the entry's newest draft, with what was chosen
    /// for it; Send saves it.
    func useOlderDraft() {
        if canUseOlderDraft, let older = olderDraft { writing.use(older) }
    }

    /// "Discard": only the draft on offer goes; the form's text stays.
    func discardOlderDraft() {
        if let older = olderDraft { writing.discard(older) }
    }

    // MARK: Audio file

    func pickFile(_ url: URL) {
        let name = url.lastPathComponent
        let size = Self.pickedFileSize(url)
        if size > PickedAudioFile.maxBytes {
            error = "File size must be under 200 MB"
            return
        }
        let ext = "." + (name.split(separator: ".").last.map { String($0).lowercased() } ?? "")
        if !PickedAudioFile.allowedExtensions.contains(ext) {
            error = "Invalid file type. Please upload an audio file (mp3, wav, m4a, webm, ogg, flac, aac)"
            return
        }
        error = nil
        uploadedFile = PickedAudioFile(url: url, name: name, size: size)
    }

    /// A picked file's size. A file outside the app's sandbox (Files, iCloud Drive)
    /// can be read only while its security-scoped access is open; read before
    /// that, the size came back as 0, which skipped the 200 MB check and the
    /// chunked upload.
    static func pickedFileSize(_ url: URL,
                               startAccess: (URL) -> Bool = { $0.startAccessingSecurityScopedResource() },
                               stopAccess: (URL) -> Void = { $0.stopAccessingSecurityScopedResource() },
                               readSize: (URL) -> Int? = { try? $0.resourceValues(forKeys: [.fileSizeKey]).fileSize }) -> Int {
        let access = startAccess(url)
        defer { if access { stopAccess(url) } }
        return readSize(url) ?? 0
    }

    /// The Upload press: refused up front when the monthly cap is reached (#341).
    func uploadPressed() -> Bool {
        if app.spendCapped {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(.upload), duration: 8)
            return false
        }
        return true
    }

    // MARK: Dialog answers

    func cancelDialog() {
        dialog = nil
    }

    func answerTts(_ regenerate: Bool) {
        dialogSubmit = Task { await submit(regenerateTts: regenerate) }
    }

    func answerScope(_ applyToReplies: Bool) {
        dialogSubmit = Task { await submit(regenerateTts: pendingRegenerateTts, applyToReplies: applyToReplies) }
    }

    func answerPublicReply() {
        dialogSubmit = Task { await submit(publicConfirmed: true) }
    }

    /// "Send reply" in the shared thread's dialog; `dontAskAgain` is remembered
    /// per thread and per user on this device.
    func answerCircleReply(_ dontAskAgain: Bool) {
        if dontAskAgain, let threadAudience {
            defaults.set("true", forKey: DefaultsKey.circleReplyAck(entryId: threadAudience.entryId, userId: app.user?.id))
        }
        dialogSubmit = Task { await submit(circleConfirmed: true) }
    }

    func confirmSplit() {
        splitAcknowledged = true
        if let paste = pendingPaste {
            dialog = nil
            content = paste
            writing.wrote()
            pendingPaste = nil
        } else {
            dialogSubmit = Task { await submit(splitConfirmed: true) }
        }
    }

    func cancelSplit() {
        dialog = nil
        pendingPaste = nil
    }

    /// A quoted entry tapped in "Not public yet": its page opens (once its node is
    /// in, NodePrefetch). A form in a sheet closes the sheet first, after the
    /// dialog's cover has gone; the text stays in the server draft.
    func openQuoted(_ id: Int) {
        dialog = nil
        let app = app
        guard let leave = config.leaveForNode else {
            NodePrefetch.shared.openThread(id, app: app)
            return
        }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 300_000_000)
            leave()
            NodePrefetch.shared.openThread(id, app: app)
        }
    }

    // MARK: Submit (map D §4.5)

    func submit(regenerateTts: Bool? = nil, splitConfirmed: Bool = false, publicConfirmed: Bool = false,
                applyToReplies: Bool? = nil, circleConfirmed: Bool = false) async {
        guard gone == nil else { return }
        followAccountDefaults()
        let edit = config.edit
        if !isBesideFile && content.jsTrimmed.isEmpty {
            dialog = nil
            error = "Content is required."
            return
        }
        if let edit, edit.hasGeneratedTTS, regenerateTts == nil, content != base {
            dialog = .tts
            return
        }
        // Circles: the readers are checked before anything is saved. A name
        // nobody has, or nobody in the audience, is refused with a plain
        // message (the server refuses it too). An edit that leaves a shared
        // entry's audience as it was needs no check.
        if sharesEntry, !(edit != nil && !audienceChanged && openedPrivacy == .circles) {
            // The text goes along: it may not quote an entry one of these
            // people cannot read (nothing is saved, the dialog names it).
            if let refusal = await audience.refusalBeforeSaving(content: uploadedFile == nil ? content : nil,
                                                                parentId: config.parentId) {
                if let quotes = audience.quotesRefusal {
                    error = nil
                    dialog = .quotesNotPublic(quotes)
                    return
                }
                dialog = nil
                error = refusal
                return
            }
        }
        if let edit, edit.hasChildren, applyToReplies == nil,
           (openedPrivacy != nil && privacy != openedPrivacy)
            || (openedAIUsage != nil && aiUsage != openedAIUsage)
            || audienceChanged {
            pendingRegenerateTts = regenerateTts
            dialog = .scope
            return
        }
        if content.jsLength > nodeCharCap && uploadedFile == nil {
            if edit != nil || (config.submitOverride != nil && streamingSessionId == nil) {
                dialog = nil
                error = "This entry is \(jsLocaleNumber(content.jsLength)) characters — above the \(jsLocaleNumber(nodeCharCap))-character limit. Please move part of it into separate entries."
                return
            }
            if !splitAcknowledged && !splitConfirmed {
                dialog = .split
                return
            }
        }
        if asksPublicReply, !publicConfirmed,
           defaults.string(forKey: DefaultsKey.publicReplyAck) != "true" {
            dialog = .publicReply
            return
        }
        // Replying in a shared thread (Circles): name the people who will see
        // the reply, unless "Don't ask again in this thread". Nobody is left
        // to name when the others have left the thread.
        if edit == nil, let threadAudience, !circleConfirmed, threadAudienceNames?.isEmpty == false,
           defaults.string(forKey: DefaultsKey.circleReplyAck(entryId: threadAudience.entryId,
                                                              userId: app.user?.id)) != "true" {
            dialog = .circleReply
            return
        }

        dialog = nil
        loading = true
        error = nil
        newerVersion = false
        let writing = writing
        writing.savedMeanwhile = nil
        // What is sent now: the answer is for this, whatever is written here by then.
        let sharing = sharesEntry ? writing.readers.map {
            SentText.Sharing(readers: $0, fields: audience.fields, key: audience.key,
                             sharesPath: audience.offersSharePath && audience.sharePath)
        } : nil
        let sent = SentText(at: Writing.moment(), content: content, settings: writing.settings, sharing: sharing,
                            file: isBesideFile ? uploadedFile : nil,
                            sessionId: isBesideFile ? nil : writing.sessionId,
                            state: writing.state, older: writing.older,
                            sendKey: config.isEdit ? nil : sendKey())
        writing.sending += 1
        writing.keysOnTheWay[sent.at] = sent.sendKey
        let result: NodeFormResult?
        do {
            result = try await send(sent, regenerateTts: regenerateTts, applyToReplies: applyToReplies)
            writing.sending -= 1
        } catch {
            writing.sending -= 1
            writing.keysOnTheWay[sent.at] = nil
            await notSaved(sent, error)
            return
        }
        // Without one: an upload that could not be transcribed. It has said so.
        if let result { saved(sent, result) }
    }

    /// Nothing was saved: the form keeps its text and settings.
    private func notSaved(_ sent: SentText, _ error: Error) async {
        loading = false
        isUploading = false
        uploadProgress = 0
        // The recording is no longer open, and this press saved nothing (#1008): the server's words
        // say that the next Send saves the text, as a typed entry.
        if (error as? APIError)?.code == Self.recordingClosedCode { writing.recordingIsGone(sent.sessionId) }
        if let refusal = QuotesNotPublic(error) {
            dialog = .quotesNotPublic(refusal)
        } else if config.isEdit, ContentEditQueue.isContentChanged(error) {
            // The entry changed since the form was opened (#799). The text stays in the form and on
            // the server (its draft).
            newerVersion = true
            self.error = Self.newerEntryEditMessage
            // Saved as a draft at once, with the form's base: another device's Save may have deleted
            // this form's draft, and going back must not lose the text (#799 review). Reopened, the
            // form offers it beside the entry's current text. Only typed text: a refused settings-only
            // Save keeps no copy of the old text as "your unsaved edit" (#799 second review).
            if writing.isWritten {
                writing.save(writing.content)
                await writing.suspend()
            }
        } else if sent.file != nil, SpendCap.isSpendCapError(error) {
            app.toasts.show(SpendCap.toastMessage(.upload), duration: 8)
        } else if let apiError = error as? APIError {
            // The recording of this text is gone (sent or discarded elsewhere), or an older
            // server never ended it (400): the next Send saves the text as a typed one.
            if apiError.status == 404 || (apiError.status == 400 && apiError.code == nil) {
                writing.recordingIsGone(sent.sessionId)
            }
            self.error = apiError.userMessage(fallback: "Error submitting form.")
        } else {
            self.error = error.localizedDescription.isEmpty ? "Error submitting form." : error.localizedDescription
        }
    }

    /// The text that was sent is saved. Its draft goes, not what was written here since. Before the
    /// automatic reply is asked for, which can fail.
    /// - Parameter entry: the entry it was saved as; nil for an edit.
    private func draftIsSent(_ sent: SentText, as entry: Int?) {
        let deleting = writing.delete(sent.state, sentAs: entry)
        writing.keysOnTheWay[sent.at] = nil
        guard let key = sent.sendKey else { return }
        // The key after the draft, never before it: ended in between, the app finds the draft with its
        // key, or no draft and then forgets the key (`answered`).
        Task { [app, defaults, config, writing] in
            await deleting?.value
            if SendKeys.copy(parentId: config.parentId, defaults: defaults) == key,
               !app.writings.isOnTheWay(key, at: writing.place) {
                SendKeys.forget(parentId: config.parentId, defaults: defaults)
                // The people went with the text. A form that stays open goes on with them.
                DraftReaders.keep(writing.draftReaders, parentId: config.parentId, defaults: defaults)
            }
        }
    }

    /// What was sent is saved as an entry, or as the edit of one. Unless a form at this place holds
    /// something else by now, this one or one opened since, the host goes on from here.
    private func saved(_ sent: SentText, _ result: NodeFormResult) {
        loading = false
        offerProblem = nil
        if !config.isEdit { app.markHasOwnEntries(signIn: signIn) }
        let showsSelectors = showsSelectors
        let own = writing
        let forms = app.writings.forms(at: own.place)
        // The people went with the text.
        for form in [self] + forms { form.readersAtOpening = nil }
        let staying = forms.filter { $0.holdsAnother(than: sent) }
        let entry = result.entryId ?? result.userNodeId ?? result.id
        // An edited entry's text now: the server doesn't store a change of the spaces around it, and
        // the next Save has to name the text that is there.
        let stored = result.editedNode.map(\.content).flatMap { $0.isEmpty ? nil : $0 } ?? sent.content
        var seen: [Writing] = []
        for writing in [own] + forms.map(\.writing) where !seen.contains(where: { $0 === writing }) {
            seen.append(writing)
            if writing.holdsAnother(than: sent) {
                writing.stayOpen(after: sent, entry: entry, stored: stored)
            } else if sent.file == nil,
                      // Also one that shows the sent text's draft and has emptied the box.
                      writing === own || (writing.text ?? writing.content).jsTrimmed == sent.content.jsTrimmed {
                forgetKey(of: writing, after: sent)
                writing.letGo(after: sent, stored: stored)
            }
        }
        staying.forEach { $0.stays(after: sent, entry: entry) }
        if let file = sent.file, uploadedFile == file, fileChangedAt < sent.at { uploadedFile = nil }
        if !staying.isEmpty {
            onSavedMeanwhile(result)
            return
        }
        // The form's text was saved over the edit that was on offer (#761). Another edit on the entry's
        // text of now is one of its own: it is offered the next time.
        if config.isEdit, let older = sent.older, older.olderThanEntry { own.discard(older) }
        gone = (sent, showsSelectors)
        onSuccess(result)
    }

    /// Whether the person has something else here than what was sent.
    private func holdsAnother(than sent: SentText) -> Bool {
        writing.holdsAnother(than: sent) || (isBesideFile && fileChangedAt > sent.at)
    }

    /// The form stays open for that, and says what became of the first one.
    private func stays(after sent: SentText, entry: Int?) {
        error = nil
        newerVersion = false
        // The discussion above was shared with the entry: the next text here is a reply in a shared thread.
        if !config.isEdit, sent.sharing?.sharesPath == true { Task { await readParent() } }
        writing.savedMeanwhile = Writing.SavedMeanwhile(entry: entry)
    }

    /// 409 of `save-as-node`: the recording is no longer open and the press saved nothing (#1008).
    static let recordingClosedCode = "recording_closed"

    /// Goes along with every new entry, the same one until an answer says that the entry is saved: a
    /// press after a lost answer gets the entry that is there (#1008, `docs/SEND-ONCE.md`). The server
    /// compares the text and the settings, the form nothing. The text has it since its first press, or
    /// since the draft became its text.
    private func sendKey() -> String {
        let key = SendKeys.key(parentId: config.parentId, own: writing.sendKey, defaults: defaults)
        writing.sendKey = key
        keepDraftReaders()
        return key
    }

    /// The box was emptied or the draft discarded: what is written next is new. An edit has no key.
    private func forgetSendKey() {
        guard !config.isEdit else { return }
        writing.sendKey = nil
        for form in [self] + app.writings.forms(at: writing.place) { form.readersAtOpening = nil }
        SendKeys.forget(parentId: config.parentId, defaults: defaults)
        DraftReaders.keep(nil, parentId: config.parentId, defaults: defaults)
    }

    /// Another form lets go of its text, because the same one was sent from here. The key it was once
    /// pressed with goes too, else the same words written there again would be taken for that press.
    /// Not while a Send with it is on its way; and the sent text's own key goes after its draft (`draftIsSent`).
    private func forgetKey(of other: Writing, after sent: SentText) {
        guard !config.isEdit, let key = other.sendKey, key != sent.sendKey, !app.writings.isOnTheWay(key, at: other.place),
              SendKeys.copy(parentId: config.parentId, defaults: defaults) == key else { return }
        SendKeys.forget(parentId: config.parentId, defaults: defaults)
    }

    /// - Returns: what the host gets. nil: an upload that could not be transcribed.
    private func send(_ sent: SentText, regenerateTts: Bool?, applyToReplies: Bool?) async throws -> NodeFormResult? {
        let api = app.api
        let content = sent.content
        // Under someone else's public node public, in a shared thread its people's (the server enforces both).
        let privacyLevel = effectivePrivacy
        let aiUsage = sent.settings.aiUsage ?? .off
        let sendKey = JSONValue.optional(sent.sendKey)
        // As they are now: the box can be changed while the entry is saved.
        let (aiOn, autoGenerateOn) = (aiOn, autoGenerateOn)

        // Custom submit (Text mode, read replies).
        if let override = config.submitOverride, !config.isEdit, sent.file == nil {
            let result = try await override(NodeFormSubmission(content: content, parentId: config.parentId,
                                                               privacy: privacyLevel, aiUsage: aiUsage,
                                                               streamingSessionId: sent.sessionId,
                                                               sendKey: sent.sendKey, formKey: writing.key,
                                                               revision: sent.state.revision))
            await shareCreated(result.userNodeId ?? result.id, sent, alreadySet: result.audienceSet)
            draftIsSent(sent, as: result.entryId ?? result.userNodeId ?? result.id)
            if result.spendCapped {
                app.notifySpendBlocked(liftsWithPayment: result.spendCapLiftsWithPayment, liftsOn: result.spendCapLiftsOn,
                                       freePeriodMessage: result.spendCapFreePeriodMessage)
            }
            if let notice = result.subscriptionMessage { app.notifySubscriptionRequired(notice) }
            if let llmError = result.llmError, !ThreadLength.isRefusal(result.llmErrorCode) {
                app.toasts.show(llmError, duration: 10)
            }
            return result
        }

        // Agentic top-level entry (Write New Entry with Agentic Reply on). An entry above the
        // cap goes here too: the server splits it into parts and puts the reply under the last one.
        if useAgenticPrompt && !config.isEdit && sent.file == nil && sent.sessionId == nil
            && config.parentId == nil && aiOn {
            let body: JSONValue = .object([
                "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
                "ai_usage": .string(aiUsage.rawString), "auto_generate": .bool(autoGenerateOn),
                "send_key": sendKey,
            ])
            let answer: TextmodeStartResponse = try await api.post(APIPath.textmodeStart, json: body)
            await shareCreated(answer.userNodeId, sent, alreadySet: answer.audienceSet)
            draftIsSent(sent, as: answer.userNodeId)
            if answer.spendCapped {
                app.notifySpendBlocked(liftsWithPayment: answer.spendCapLiftsWithPayment, liftsOn: answer.spendCapLiftsOn,
                                       freePeriodMessage: answer.freePeriodCapMessage)
            }
            if let notice = answer.subscriptionNotice { app.notifySubscriptionRequired(notice) }
            // A first entry too large for a reply (#648): its page shows the limit.
            if let llmError = answer.llmError, !ThreadLength.isRefusal(answer.llmErrorCode) {
                app.toasts.show(llmError, duration: 10)
            }
            return NodeFormResult(id: answer.userNodeId, awaitLLM: answer.llmNodeId, userNodeId: answer.userNodeId,
                                  llmNodeId: answer.llmNodeId, tipId: answer.tipId, spendCapped: answer.spendCapped,
                                  llmError: answer.llmError, llmErrorCode: answer.llmErrorCode)
        }

        // A recorded transcript: the streaming draft becomes the node (a file chosen since took
        // the place of its text).
        if let sid = sent.sessionId {
            let topLevelWithAI = config.parentId == nil && aiOn
            // The settings the form shows now, which can differ from the ones the recording started with.
            var body: [String: JSONValue] = [
                "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
                "ai_usage": .string(aiUsage.rawString), "send_key": sendKey,
                "form_key": .string(writing.key), "revision": .int(sent.state.revision),
            ]
            // Read together with the key only; the entry goes where the recording was made.
            if let parentId = config.parentId { body["parent_id"] = .int(parentId) }
            if topLevelWithAI && useAgenticPrompt { body["agentic"] = .bool(true) }
            if topLevelWithAI && autoGenerateOn && config.allowAgenticPrompt { body["auto_generate"] = .bool(true) }
            let answer: SaveAsNodeResponse = try await api.post(APIPath.streamingSaveAsNode(sid), json: .object(body))
            await shareCreated(answer.id, sent, alreadySet: answer.audienceSet)
            draftIsSent(sent, as: answer.userNodeId ?? answer.id)
            if answer.spendCapped {
                app.notifySpendBlocked(liftsWithPayment: answer.spendCapLiftsWithPayment, liftsOn: answer.spendCapLiftsOn,
                                       freePeriodMessage: answer.freePeriodCapMessage)
            }
            if let notice = answer.subscriptionNotice { app.notifySubscriptionRequired(notice) }
            // Saved, but the reply was refused: say why, as the typed paths do (#747).
            // A thread too long for a reply shows the limit on the entry's page.
            if let llmError = answer.llmError, !ThreadLength.isRefusal(answer.llmErrorCode) {
                app.toasts.show(llmError, duration: 10)
            }
            return NodeFormResult(id: answer.id, awaitLLM: answer.llmNodeId, userNodeId: answer.userNodeId,
                                  llmNodeId: answer.llmNodeId, tipId: answer.tipId, spendCapped: answer.spendCapped,
                                  llmError: answer.llmError, llmErrorCode: answer.llmErrorCode, sendKey: sent.sendKey)
        }

        if let edit = config.edit {
            var body: [String: JSONValue] = [
                "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
                "ai_usage": .string(aiUsage.rawString),
                // The text the form was opened on (#799): saved only while it is
                // still the entry's text; untouched text saves only the settings.
                "base_content": .string(base),
            ]
            if edit.detachPrompt && content != base { body["detach_prompt"] = .bool(true) }
            if regenerateTts == true { body["regenerate_tts"] = .bool(true) }
            if applyToReplies == true { body["apply_to_descendants"] = .bool(true) }
            // Circles: who reads the entry (only when it is the author's to
            // choose; a reply in a shared thread sends none).
            if let sharing = sent.sharing { body.merge(sharing.fields) { _, new in new } }
            let answer: NodeUpdateResponse = try await api.put(APIPath.node(edit.nodeId), json: .object(body))
            draftIsSent(sent, as: nil)
            return NodeFormResult(id: answer.node.id, editedNode: answer.node,
                                  descendantsUpdated: answer.descendantsUpdated,
                                  keptFromTrain: answer.keptFromTrain,
                                  keptFromTrainMessage: answer.keptFromTrainMessage, privacy: answer.node.privacyLevel)
        }

        if let file = sent.file {
            let created = try await upload(file, sent, privacy: privacyLevel)
            await shareCreated(created.id, sent, alreadySet: created.audienceSet == true)
            // Saved: the same file sent again after a failed transcription is a new entry (as on the web).
            writing.keysOnTheWay[sent.at] = nil
            forgetSendKey()
            return try await transcribed(created.id, privacy: privacyLevel)
        }

        var body: [String: JSONValue] = [
            "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
            "ai_usage": .string(aiUsage.rawString), "send_key": sendKey,
        ]
        body["parent_id"] = .optional(config.parentId)
        if let sharing = sent.sharing { body.merge(sharing.fields) { _, new in new } }
        let created: NodeCreateResponse = try await api.post(APIPath.nodes, json: .object(body))
        if created.audienceSet != true { await shareCreated(created.id, sent) }
        draftIsSent(sent, as: created.id)
        app.signals.post(.nodeCreated(created.id))

        // Auto-generate without Agentic Reply (Write New Entry only). A long entry is
        // saved as a chain of parts: the reply goes under the last one so it reads all of it.
        // The request says it is automatic: the server refuses it (409
        // `auto_generate_off`) under a shared entry, which just means no reply. Any
        // other refusal or failure keeps the entry and says why, as the thread page
        // does (#747); a thread too long for a reply shows on the entry's page.
        let entryPrivacy = created.privacyLevel ?? privacyLevel
        if autoGenerateOn && !entryPrivacy.isSharedWithOthers && config.allowAgenticPrompt && config.parentId == nil
            && aiOn && !useAgenticPrompt {
            do {
                let entry = created.tipId ?? created.id
                let reply = try await ReplyOnce.ask(sent.sendKey, under: entry) {
                    let answer: LLMRequestResponse = try await api.post(
                        APIPath.nodeLLM(entry),
                        json: .object(["source_mode": .string("textmode"), "auto_generate": .bool(true)]))
                    return answer.nodeId
                }
                return NodeFormResult(id: reply, entryId: created.id, awaitLLM: reply, tipId: created.tipId,
                                      privacy: entryPrivacy)
            } catch {
                switch error as? APIError {
                case .subscriptionRequired?:
                    // No subscription (#438): the banner says it, as on this form's
                    // other paths and on the web, with no toast beside it.
                    break
                default:
                    if let message = LLMRequestError.toastMessage(error) { app.toasts.show(message, duration: 8) }
                }
            }
        }
        return NodeFormResult(id: created.id, tipId: created.tipId, privacy: entryPrivacy, sendKey: sent.sendKey)
    }

    // MARK: Upload and transcription

    private func upload(_ file: PickedAudioFile, _ sent: SentText, privacy: PrivacyLevel) async throws -> NodeCreateResponse {
        let access = file.url.startAccessingSecurityScopedResource()
        defer { if access { file.url.stopAccessingSecurityScopedResource() } }
        if file.size > PickedAudioFile.chunkedAbove {
            return try await uploadInChunks(file, privacy: privacy)
        }
        let data = try Data(contentsOf: file.url)
        var form = MultipartFormData()
        form.addFile("audio_file", filename: file.name, mimeType: Self.mimeType(for: file.name), data: data)
        if let parentId = config.parentId { form.addField("parent_id", String(parentId)) }
        form.addField("privacy_level", privacy.rawString)
        form.addField("ai_usage", aiUsage.rawString)
        let options = uploadReplyOptions
        if options.agentic { form.addField("agentic", "true") }
        if options.autoGenerate { form.addField("auto_generate", "true") }
        if let key = sent.sendKey { form.addField("send_key", key) }
        var request = form.request(.post, APIPath.nodes)
        request.timeout = 300
        let created: NodeCreateResponse = try await app.api.send(request)
        return created
    }

    /// Port of `utils/chunkedUpload.js`: 5 MB chunks, 3 tries each (1 s, 2 s backoff).
    private func uploadInChunks(_ file: PickedAudioFile, privacy: PrivacyLevel) async throws -> NodeCreateResponse {
        let chunkSize = 5 * 1024 * 1024
        let total = Int((Double(file.size) / Double(chunkSize)).rounded(.up))
        let uploadId = "\(Int(Date().timeIntervalSince1970 * 1000))-\(UUID().uuidString.prefix(9).lowercased())"
        isUploading = true
        uploadProgress = 0
        defer { isUploading = false }
        do {
            var initBody: [String: JSONValue] = [
                "filename": .string(file.name), "filesize": .int(file.size), "total_chunks": .int(total),
                "upload_id": .string(uploadId), "node_type": .string("user"),
                "privacy_level": .string(privacy.rawString), "ai_usage": .string(aiUsage.rawString),
            ]
            initBody["parent_id"] = .optional(config.parentId)
            let options = uploadReplyOptions
            if options.agentic { initBody["agentic"] = .bool(true) }
            if options.autoGenerate { initBody["auto_generate"] = .bool(true) }
            struct InitAnswer: Decodable { var node_id: Int }
            let started: InitAnswer = try await app.api.post(APIPath.uploadInit, json: .object(initBody))
            // From the accepted init to the finalize, a recording in progress: the
            // app does not switch to the not-let-in screen meanwhile (#438).
            app.audio.beginUpload()
            defer { app.audio.endUpload() }
            let handle = try FileHandle(forReadingFrom: file.url)
            defer { try? handle.close() }
            for index in 0..<total {
                try handle.seek(toOffset: UInt64(index * chunkSize))
                let chunk = handle.readData(ofLength: chunkSize)
                var lastError: Error?
                for attempt in 1...3 {
                    do {
                        var form = MultipartFormData()
                        form.addFile("chunk", filename: "blob", mimeType: "application/octet-stream", data: chunk)
                        form.addField("chunk_index", String(index))
                        form.addField("upload_id", uploadId)
                        form.addField("node_id", String(started.node_id))
                        var request = form.request(.post, APIPath.uploadChunk)
                        request.timeout = 120
                        _ = try await app.api.send(request, as: EmptyResponse.self)
                        lastError = nil
                        break
                    } catch {
                        lastError = error
                        if attempt < 3 { try await Task.sleep(nanoseconds: UInt64(pow(2, Double(attempt - 1))) * 1_000_000_000) }
                    }
                }
                if let lastError { throw lastError }
                uploadProgress = Int((Double(index + 1) / Double(total) * 100).rounded())
            }
            uploadProgress = 100
            let finished: NodeCreateResponse = try await app.api.post(APIPath.uploadFinalize, json: .object([
                "upload_id": .string(uploadId), "node_id": .int(started.node_id),
            ]))
            return finished
        } catch {
            app.api.fireAndForget(.json(.post, APIPath.uploadCleanup, .object(["upload_id": .string(uploadId)])))
            throw error
        }
    }

    /// Polls `transcription-status` every 2 s until the node is transcribed.
    private func transcribed(_ nodeId: Int, privacy: PrivacyLevel) async throws -> NodeFormResult? {
        transcriptionStatus = .pending
        let outcome = await Poller.runStatus(options: .init(interval: 2),
            fetch: { [app] in try await app.api.get(APIPath.transcriptionStatus(nodeId), poll: true, as: TranscriptionStatus.self) },
            onUpdate: { [weak self] status in
                self?.transcriptionStatus = status.status
                self?.transcriptionProgress = status.progress
            })
        loading = false
        transcriptionStatus = nil
        guard case .finished(let status) = outcome else { return nil }
        guard status.status == .completed else {
            error = status.error ?? "Transcription failed"
            return nil
        }
        // An uploaded entry's reply (#342): the entry opens waiting for it,
        // as a typed or recorded one; or the server says why it was skipped.
        for warning in status.warnings { app.toasts.show(warning, duration: 10) }
        return NodeFormResult(id: status.nodeId ?? nodeId, awaitLLM: status.llmNodeId, tipId: status.tipId,
                              privacy: privacy)
    }

    static func mimeType(for name: String) -> String {
        switch (name.split(separator: ".").last.map { String($0).lowercased() } ?? "") {
        case "mp3", "mpga", "mpeg": return "audio/mpeg"
        case "wav": return "audio/wav"
        case "m4a": return "audio/m4a"
        case "mp4": return "audio/mp4"
        case "webm": return "audio/webm"
        case "ogg", "oga": return "audio/ogg"
        case "flac": return "audio/flac"
        case "aac": return "audio/aac"
        default: return "application/octet-stream"
        }
    }

    // MARK: A recording on offer (#389, A.247)

    /// "Recover" or "Continue here": this form takes the recording, and its text comes into the
    /// box after what stands there. One that another device holds stops there. While the form is
    /// gone nothing is asked: the recording stays, and is offered again.
    func takeRecording() {
        guard let recording = writing.recordingOnOffer, !isRecordingBusy, !isDiscardingRecording else { return }
        offerProblem = nil
        recovers = recording
        writing.recoveryBegins(recording.sessionId,
                               has: newest(recording.sessionId, over: recording.chosen).after(writing.start))
        offerTask = Task { [weak self, leftRecording] in
            let outcome = await leftRecording.text(
                of: recording, accepted: { await self?.taken(recording) },
                onSettings: { self?.recordingHas($0, recording) }, onText: { self?.recovering($0) },
                isOver: { self?.isClosed ?? true })
            await self?.recordingAnswered(recording, outcome)
        }
    }

    /// What a recording has as the server names it, with what was chosen here and is still on its way.
    private func newest(_ sessionId: String, over its: ChosenSettings) -> ChosenSettings {
        allowedHere(app.recordingSettings.newest(for: sessionId, over: its))
    }

    /// As the form offers a recording: with what it was spoken under. What an older server leaves out is
    /// no stricter than what a new text starts with, so it is what is known of the recording here, else
    /// what the form starts with now. That can become more open while the recording waits.
    private func offeredHere(_ recording: InterruptedDraft?) -> InterruptedDraft? {
        guard var offered = recording else { return nil }
        let before = writing.recordingOnOffer.flatMap { $0.sessionId == offered.sessionId ? $0.chosen : nil }
        offered.chosen = newest(offered.sessionId, over: offered.chosen)
            .after(writing.settings(of: offered.sessionId) ?? before)
        // A reply's start is its thread's, which is still asked for when the form opens.
        if isParentRead || config.parentId == nil { offered.chosen = offered.chosen.after(writing.start) }
        return offered
    }

    /// The recording is this form's now. It may have got other settings since it was offered here.
    private func taken(_ recording: InterruptedDraft) async {
        let found = try? await writing.find()
        guard !isClosed else { return }
        if let now = found?.recording, now.sessionId == recording.sessionId {
            recordingHas(now.chosen, recording)
        } else if let text = found?.draft, text.sessionId == recording.sessionId {
            recordingHas(text.recorded ?? text.chosen, recording)
        }
        writing.recoveryGoesOn()
    }

    private func recordingHas(_ its: ChosenSettings, _ recording: InterruptedDraft) {
        if !isClosed { writing.recordingHas(newest(recording.sessionId, over: its)) }
    }

    private func recovering(_ words: String) {
        if !isClosed { inTheBox { writing.recovering(words) } }
    }

    private func recordingAnswered(_ recording: InterruptedDraft, _ outcome: LeftRecording.Outcome) async {
        guard !isClosed else { return }
        recovers = nil
        switch outcome {
        case .text(let words):
            let isForCircles = writing.recoversForCircles
            inTheBox { writing.recovered(words, note: recording.note) }
            if isForCircles { restoreReaders() }
            if words.isEmpty { offerProblem = LeftRecording.noWords }
            await writing.flush()
            // Another one is offered once this one is sent or discarded.
            answered(await question())
        case .stays(let problem):
            writing.recordingLeft(recording)
            offerProblem = problem
        case .notHere(let problem):
            writing.recordingLeft()
            offerProblem = problem
            answered(await question())
        case .formGone:
            writing.recordingLeft(recording)
        }
    }

    /// "Discard", or "Leave it there" at one that another device holds, which deletes nothing.
    func dismissRecording() {
        guard let recording = writing.recordingOnOffer, !isDiscardingRecording else { return }
        offerProblem = nil
        if recording.liveElsewhere {
            writing.recordingEnds(recording.sessionId)
            writing.leftThere.insert(recording.sessionId)
            writing.recordingOnOffer = nil
            return
        }
        isDiscardingRecording = true
        offerTask = Task {
            offerProblem = await leftRecording.discard(recording.sessionId)
            isDiscardingRecording = false
            guard offerProblem == nil else { return }
            writing.recordingEnds(recording.sessionId)
            writing.recordingOnOffer = nil
            // What else waits in this place. The recording hid the draft of a typed text.
            answered(await question())
        }
    }

    // MARK: Dictation hook (M3)

    /// M3's recorder calls these while dictating into the form (text-mode path:
    /// finalize without the Voice label, then `save-as-node` on Send).
    func dictationStarted() {
        offerProblem = nil
        writing.dictationBegins()
    }

    /// Words of a recording come into the box, which the person may be writing in (A.247).
    private func inTheBox(_ put: () -> Void) {
        whileWriting {
            put()
            return writing.spoken.caret
        }
    }

    /// The server has the recording's session.
    func dictationSession(_ sessionId: String) { writing.dictationStarted(sessionId) }

    func dictationTranscript(_ transcript: String) { inTheBox { writing.dictated(transcript) } }

    func dictationFinished(sessionId: String, transcript: String) {
        loading = false
        inTheBox { writing.dictated(all: transcript, in: sessionId) }
    }

    /// Over without a text and without an error: nothing was recorded, or the form left the
    /// screen while it ran.
    func dictationLeft() { writing.recordingLeft() }

    /// Another device goes on with the recording, or ended it: it isn't this form's any more.
    func dictationOver() { writing.recordingEnds() }

    func dictationFailed(_ message: String?, spendCapped: Bool) {
        writing.recordingFailed()
        loading = false
        if !spendCapped { error = message ?? "Streaming transcription failed" }
    }
}
