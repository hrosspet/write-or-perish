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
}

/// What the form hands to its host after a successful send (the web's `onSuccess(data)`).
struct NodeFormResult {
    /// The node to open (for an audio upload: the transcribed node).
    var id: Int?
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
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored var onSuccess: (NodeFormResult) -> Void = { _ in }

    var content: String
    var error: String?
    var loading = false
    var hasDraft = false
    /// What the person chose, else what the form starts with, or the settings of the recordings whose
    /// words are in the box where these are stricter (A.247).
    var privacy: PrivacyLevel { settings.privacy ?? .private }
    var aiUsage: AIUsage { settings.aiUsage ?? .off }
    private var settings: ChosenSettings { sent?.settings ?? drafts.settings }
    /// After Send the form goes on showing the settings it was sent with, until its host replaces it or
    /// something new is written in it.
    private var sent: (settings: ChosenSettings, showsSelectors: Bool)?
    /// The parent's privacy (replying): a public parent of someone else's makes
    /// the reply public.
    private(set) var parentPrivacy: PrivacyLevel?
    /// The parent is the viewer's own: under a public one the reply may be Private
    /// or Circles (Peter, 2026-11-24: "they should adhere to the form's selection").
    private(set) var parentOwned = false
    @ObservationIgnored private var parentReads = 0
    /// The parent's level as the page has said it since the form last asked for the parent
    /// itself: newer than the answer to that.
    @ObservationIgnored private var levelSaid: PrivacyLevel?
    /// The person changed the privacy / AI usage selector, here or when they wrote
    /// the draft (A.245): the parent's settings arriving later (the form's request
    /// for the parent, an edit of the parent) leave that choice alone (the user's
    /// edit wins). It belongs to the draft, which carries it (`drafts.chosen`).
    var privacyChosen: Bool { drafts.chosen.privacy != nil }
    var aiUsageChosen: Bool { drafts.chosen.aiUsage != nil }
    /// The simplified form has no selectors, except for a draft that brings a setting (A.245) and for
    /// words spoken under a stricter one than the form starts with (A.247): the person sees what will
    /// be used and can change it.
    var showsSelectors: Bool {
        sent?.showsSelectors ?? (!config.hidePowerFeatures || drafts.chosen != ChosenSettings()
            || drafts.unlessChosen != drafts.start)
    }
    /// The account's Default AI usage is None (read when the form opens).
    private(set) var accountAIOff = false
    /// The AI usage is the account's Default AI usage (not the parent's or the
    /// entry's): with the selector hidden, Account is where it changes
    /// (`audioDisabledReason`).
    var aiUsageIsAccountDefault: Bool { !aiUsageChosen && startsAtAccountAIUsage }
    /// What the form starts with is (`DraftAutosaver.start`).
    private var startsAtAccountAIUsage = false
    var useAgenticPrompt: Bool {
        didSet { if config.allowAgenticPrompt { defaults.set(useAgenticPrompt, forKey: DefaultsKey.agenticReply) } }
    }
    var useAutoGenerate: Bool {
        didSet { if config.allowAgenticPrompt { defaults.set(useAutoGenerate, forKey: DefaultsKey.autoGenerate) } }
    }

    // Audio upload (craft) and recorded transcripts (M3 dictation).
    var uploadedFile: PickedAudioFile?
    private(set) var isUploading = false
    private(set) var uploadProgress = 0
    private(set) var transcriptionStatus: TaskStatus?
    private(set) var transcriptionProgress = 0
    /// Set when a recording's transcript is in the form (saved through `save-as-node`).
    var streamingSessionId: String?
    /// True while the dictation recorder runs (M3).
    var isRecording = false
    /// The text of a recording on offer is on its way into the box.
    private(set) var isRecoveringAudio = false
    /// A recording's text is still coming into the box: nothing can be sent, recorded or discarded.
    var isRecordingBusy: Bool { isRecording || isRecoveringAudio }

    /// A recording that waits in this place (#389, A.247): left behind (the app was closed, the
    /// form went away), or held by another tab or device that sends no audio. The person is asked
    /// first: its text comes into the box, or it is discarded, or left where it is.
    private var recordingOnOffer: InterruptedDraft?
    /// Not offered again in this form ("Leave it there").
    @ObservationIgnored private var leftThere: Set<String> = []
    /// What became of the last press there, when it did not work.
    private(set) var offerProblem: String?
    private(set) var isDiscardingRecording = false
    /// What the server says about the recording whose text is in the box.
    private(set) var recordingNote: String?
    /// The recording's text, or its discard, on its way; tests await it.
    @ObservationIgnored private(set) var offerTask: Task<Void, Never>?
    /// The recording whose text comes into the box, dictated here or on offer before.
    @ObservationIgnored private var spoken = SpokenText(after: "")
    /// The view's way to make a change of the text that isn't the person's while they may be writing
    /// in it. The change says where a place in the older text is in the newer one.
    @ObservationIgnored var whileWriting: (_ change: () -> (Int) -> Int) -> Void = { _ = $0() }
    @ObservationIgnored private let leftRecording: LeftRecording

    /// Not while another recording's text is in the box, or on its way: an entry has the audio of one.
    var offer: RecordingOffer? {
        guard let recordingOnOffer, !isRecordingBusy, streamingSessionId == nil, uploadedFile == nil else { return nil }
        return RecordingOffer(recordingOnOffer, inForm: true)
    }

    // Dialog chain (TTS → apply-to-replies → split → public reply), and the
    // server's "quotes an entry that isn't public" refusal after a send. One
    // presenter shows whichever is current, so a chain swaps the card in place
    // (two full-screen covers cannot dismiss and present at once).
    enum Dialog: Equatable { case tts, scope, split, publicReply, discard, quotesNotPublic(QuotesNotPublic) }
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

    let drafts: DraftAutosaver
    @ObservationIgnored private var started = false
    /// An edit draft last saved before the entry changed (#761): offered beside
    /// the form's text (use, copy, discard) until the person chooses. The
    /// server keeps it meanwhile, also when they type in the entry's text
    /// (#766: that typing gets a row of its own).
    private(set) var olderDraft: Draft.OlderEdit?
    /// When the entry last changed (the box's words).
    @ObservationIgnored private(set) var entryChangedAt: Date?
    /// The edit's Save was refused: the entry changed since the form was opened
    /// (#799). The form keeps its text; `error` says what to do and the view
    /// offers "Copy my text".
    private(set) var newerVersion = false
    /// The entry's text this edit form works on: `initialContent`, then the
    /// entry as the server has it, read when the form opens (#799 review: the
    /// page that opened it may still show an older text). Its Save sends it
    /// as `base_content`, and its draft is filed under it.
    private(set) var base: String
    /// False while an edit form reads the entry and its draft: the editor waits,
    /// so no typing lands on the page's older text.
    private(set) var ready: Bool
    /// The privacy and AI usage the edit form opened on: the page's, then the
    /// entry's as just read (#799 second review). A Save that changes either
    /// asks whether replies follow.
    private(set) var openedPrivacy: PrivacyLevel?
    private(set) var openedAIUsage: AIUsage?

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

    /// `saveDelay`, `saveInterval`: the draft's pauses; `lookInterval`: between two looks for the
    /// text of a recording; `now`: how long they have brought nothing new (tests give others).
    init(config: NodeFormConfig, app: AppState, defaults: UserDefaults = .standard,
         saveDelay: TimeInterval = 1, saveInterval: TimeInterval = 3, lookInterval: TimeInterval = 3,
         now: @escaping () -> Date = Date.init) {
        self.config = config
        leftRecording = LeftRecording(api: app.api, uploader: app.audio.uploader, lookAgainAfter: lookInterval, now: now)
        self.app = app
        self.defaults = defaults
        drafts = DraftAutosaver(api: app.api, nodeId: config.edit?.nodeId,
                                parentId: config.isEdit ? nil : config.parentId,
                                base: config.edit?.initialContent,
                                debounceDelay: saveDelay, autoSaveInterval: saveInterval,
                                recordingSettings: app.recordingSettings)
        content = config.edit?.initialContent ?? ""
        base = config.edit?.initialContent ?? ""
        ready = !config.isEdit
        openedPrivacy = config.edit?.initialPrivacy
        openedAIUsage = config.edit?.initialAIUsage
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
        drafts.start = ChosenSettings(privacy: config.edit?.initialPrivacy ?? defaultPrivacy,
                                      aiUsage: config.edit?.initialAIUsage ?? user?.defaultAIUsage ?? .off)
        startsAtAccountAIUsage = config.edit?.initialAIUsage == nil
        func persisted(_ key: String) -> Bool {
            guard config.allowAgenticPrompt else { return false }
            return defaults.object(forKey: key) == nil ? true : defaults.bool(forKey: key)
        }
        useAgenticPrompt = persisted(DefaultsKey.agenticReply)
        useAutoGenerate = persisted(DefaultsKey.autoGenerate)
    }

    var isOnline: Bool { NetworkStatus.shared.isOnline }

    /// Loads the draft and, for replies, the parent's settings. Call once.
    func start() async {
        guard !started else { return }
        started = true
        // Before the draft is asked for: an answer that comes meanwhile takes both away (below).
        let keyBefore = SendKeys.copy(parentId: config.parentId, defaults: defaults)
        async let draftLoad: Void = drafts.load()
        if let edit = config.edit {
            await readCurrentEntry(edit)
        }
        if config.parentId != nil, !config.isEdit, let known = config.parentPrivacy {
            parentPrivacyChanged(known)
        }
        if config.parentId != nil, !config.isEdit, let owned = config.parentOwned {
            parentOwned = owned
        }
        if let known = config.parentAIUsage { follow(known) }
        await readParent()
        await draftLoad
        // The key of a text that is no longer there (the app was ended while a saved entry's draft was
        // being deleted) must not meet the same words written anew. After a press in this form the key
        // is its own.
        if drafts.hasNone, ownSendKey == nil { forgetSendKey() }
        if let draft = drafts.draft, !draft.content.isEmpty {
            if let edit = config.edit, draft.olderThanEntry {
                // Saved before the entry changed (a ticked checkbox, an edit on
                // another device): loaded in place of the entry's text, its
                // Save would put the older text over the newer one (#761). The
                // form keeps the entry's text and offers the draft; one with
                // the entry's own text has nothing to offer.
                if draft.content != base {
                    olderDraft = .init(id: draft.id, content: draft.content, updatedAt: draft.updatedAt, chosen: draft.chosen)
                    entryChangedAt = draft.entryUpdatedAt
                }
            } else {
                show(draft)
                // The draft comes with its key. Another form may be sending the two right now (Text mode
                // left and opened again): its answer takes the phone's copy away, and this text stays.
                if !config.isEdit, ownSendKey == nil {
                    ownSendKey = SendKeys.copy(parentId: config.parentId, defaults: defaults) ?? keyBefore
                }
                // Typed after an older edit was offered, which is still kept.
                if config.isEdit, let older = draft.olderDraft, older.content != draft.content {
                    olderDraft = older
                    entryChangedAt = draft.entryUpdatedAt
                }
            }
        }
        recordingOnOffer = offeredHere(drafts.recordingOnOffer)
        ready = true
    }

    /// A draft becomes the form's text. That of a finished recording keeps its session, so that
    /// Send makes the entry of it, with its audio (A.247).
    private func show(_ draft: Draft) {
        // What was chosen for its recording can still be on the way there.
        let its = draft.sessionId.map { newest($0, over: draft.chosen) } ?? allowedHere(draft.chosen)
        drafts.take(its, with: draft.content,
                    recorded: draft.sessionId.map { newest($0, over: draft.recorded ?? draft.chosen) },
                    isUnsaved: its != allowedHere(draft.chosen))
        content = draft.content
        hasDraft = true
        streamingSessionId = draft.sessionId
        recordingNote = draft.note
    }

    /// An edit form works on the entry as the server has it now (#799 review):
    /// after a refused Save the thread page still shows the older text, and a
    /// form opened on it would type into the older edit's draft. The editor
    /// takes the current text (it is untouched: it waits until `ready`), and so
    /// do the Save's base and the draft's. Offline: the page's copy (its Save is
    /// still checked against the stored text).
    private func readCurrentEntry(_ edit: NodeFormConfig.Edit) async {
        guard let fresh = try? await app.api.nodeDetail(edit.nodeId) else { return }
        if fresh.content != base {
            if content == base { content = fresh.content }
            base = fresh.content
            drafts.base = fresh.content
        }
        // Its privacy and AI usage too (#799 second review): a page left open
        // may still show Public after the entry was made Private elsewhere, and
        // a Save from it would make the newer text public. One the person picked
        // in the selector stays theirs (#797), even when it is the page's value.
        openedPrivacy = fresh.privacyLevel
        openedAIUsage = fresh.aiUsage
        drafts.start = ChosenSettings(privacy: fresh.privacyLevel, aiUsage: fresh.aiUsage)
    }

    /// The parent's privacy now (on load, and after it was edited while the form
    /// was open): the reply takes it, unless the person chose the reply's level
    /// themselves (a Private picked before the parent loaded must not turn Public).
    /// A public parent of someone else's pins the reply to public whatever was
    /// chosen (and the public-reply question comes back). The text typed so far stays.
    func parentPrivacyChanged(_ level: PrivacyLevel) {
        levelSaid = level
        follow(level)
    }

    private func follow(_ level: PrivacyLevel) {
        guard config.parentId != nil, !config.isEdit else { return }
        parentPrivacy = level
        drafts.start.privacy = level
    }

    /// The parent's AI usage was changed while the form was open: the reply takes it, unless
    /// the person chose the reply's themselves. At once as the page has it, then as the server
    /// names it for a reply, which looks through some entries (`reply_ai_usage`).
    func parentAIUsageChanged(_ usage: AIUsage) async {
        follow(usage)
        await readParent()
    }

    private func follow(_ usage: AIUsage) {
        guard config.parentId != nil, !config.isEdit else { return }
        drafts.start.aiUsage = usage
        startsAtAccountAIUsage = false
    }

    /// What a reply takes from its parent, as the server has it now.
    private func readParent() async {
        guard let parentId = config.parentId, !config.isEdit else { return }
        parentReads += 1
        let read = parentReads
        levelSaid = nil
        // Asked before a later change: not its answer.
        guard let parent = try? await app.api.nodeDetail(parentId), read == parentReads else { return }
        // An AI reply belongs to the user who asked for it.
        let ownerId = parent.nodeType == .llm ? parent.parentUserId : parent.user?.id
        parentOwned = ownerId != nil && ownerId == app.user?.id
        follow(levelSaid ?? parent.privacyLevel)
        follow(parent.replyAIUsage ?? parent.aiUsage)
    }

    /// The person picked a level in the selector: saved with the draft at once.
    func choosePrivacy(_ level: PrivacyLevel) { choose(ChosenSettings(privacy: level)) }

    /// The person picked an AI usage in the selector: saved with the draft at once.
    func chooseAIUsage(_ usage: AIUsage) { choose(ChosenSettings(aiUsage: usage)) }

    private func choose(_ setting: ChosenSettings) {
        sent = nil
        drafts.choose(setting, held: streamingSessionId)
    }

    /// The draft of a reply whose thread is gone goes on as a new entry's.
    private func allowedHere(_ settings: ChosenSettings) -> ChosenSettings {
        guard !config.isEdit, config.parentId == nil else { return settings }
        return ChosenSettings(privacy: settings.privacy.map(Self.newEntryDefaultPrivacy), aiUsage: settings.aiUsage)
    }

    /// The account's Default privacy or AI usage changed while this new-entry
    /// form was kept (in Account, with Text mode or the sheet left open): an
    /// untouched value follows the new default; one picked in the selector stays
    /// (the review of the Android port, 2026-12-14).
    /// Called by the view when the defaults change, and before each send.
    func followAccountDefaults() {
        guard let user = app.user else { return }
        // The account's None (PR 917) follows the account too, for every form:
        // a kept form stops offering requests when it goes to None, and offers
        // them again when it allows AI.
        accountAIOff = AccountAI.off(user.defaultAIUsage)
        guard !config.isEdit, config.parentId == nil else { return }
        drafts.start = ChosenSettings(privacy: Self.newEntryDefaultPrivacy(user.defaultPrivacyLevel),
                                      aiUsage: user.defaultAIUsage)
    }

    /// The form left the screen: save the pending draft now (the debounce and the
    /// retry interval stop until the form is back).
    func formDisappeared() {
        Task { await drafts.suspend() }
    }

    func formAppeared() {
        drafts.resume()
    }

    /// Replying under someone else's public node: the reply is public (#228),
    /// whatever the account's default. Under a public node of the viewer's own it starts
    /// at Public (the parent's level) and the selector stays free.
    var lockPrivacy: Bool { !config.isEdit && parentPrivacy == .public && !parentOwned }

    var effectivePrivacy: PrivacyLevel {
        lockPrivacy ? .public : privacy
    }

    /// "This reply will be public" asks first: a public reply under a public node.
    var asksPublicReply: Bool {
        !config.isEdit && parentPrivacy == .public && effectivePrivacy == .public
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
        (!content.jsTrimmed.isEmpty || (!config.isEdit && uploadedFile != nil)) && !loading && isOnline && !isRecordingBusy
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
        return "Send"
    }

    // MARK: Typing

    /// The text changed (typing or paste). Mirrors the web's onChange/onPaste.
    func contentChanged(from old: String, to new: String) {
        // The box is closed while a recording's text comes into it (`isRecoveringAudio`): its words
        // so far are the person's only with all of it and its settings.
        if isRecoveringAudio, spoken.hasWords {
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
        if !new.jsTrimmed.isEmpty {
            // With an older edit on offer the server saves this in a row of
            // its own and keeps the older one (#766).
            drafts.save(new, isAnother: !spoken.isIn(new))
            hasDraft = true
            sent = nil
        } else if !old.jsTrimmed.isEmpty {
            forgetSendKey()
            if !isRecordingBusy, streamingSessionId == nil { drafts.boxIsEmptied() }
        }
        if !config.isEdit && uploadedFile != nil { uploadedFile = nil }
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
    /// chosen stays with it: all of its text comes.
    func discardDraft() {
        forgetSendKey()
        drafts.forget(keepsChoice: isRecordingBusy)
        spoken = SpokenText(after: config.isEdit ? base : "")
        // The text of a recording goes with it.
        streamingSessionId = nil
        if !isRecordingBusy { letGoOfRecording() }
        recordingNote = nil
        offerProblem = nil
        if let older = olderDraft {
            // Only the text typed here; the older edit stays on offer (#766).
            Task { await drafts.deleteOwn(keeping: older.id) }
        } else {
            Task { await drafts.delete() }
        }
        hasDraft = false
        content = config.isEdit ? base : ""
    }

    // MARK: An older edit draft (#761, #766)

    /// The words above the older edit's text.
    static func olderDraftNotice(_ older: Draft.OlderEdit, entryChangedAt: Date?, formShowsNewerText: Bool,
                                 timeZone: TimeZone = .current) -> String {
        let saved = LooreDateFormat.dateTime(older.updatedAt, timeZone: timeZone)
        let changed = entryChangedAt.map { " (\(LooreDateFormat.dateTime($0, timeZone: timeZone)))" } ?? ""
        return (saved.isEmpty ? "Your unsaved edit." : "Your unsaved edit from \(saved).")
            + " The entry changed after it\(changed), so the form shows "
            + (formShowsNewerText ? "what you typed since." : "the entry as it is now.")
    }

    /// "Use my edit" is offered while the form still shows the entry's text:
    /// it never replaces text typed here.
    var canUseOlderDraft: Bool {
        olderDraft != nil && content == (config.isEdit ? base : "")
    }

    /// "Use my edit": the older unsaved edit becomes the form's text and the
    /// entry's newest draft, with what was chosen for it; Send saves it. Its older
    /// row is deleted once that save landed, so the text is on the server throughout.
    func useOlderDraft() {
        guard canUseOlderDraft, let older = olderDraft else { return }
        olderDraft = nil
        content = older.content
        drafts.take(allowedHere(older.chosen), with: older.content)
        drafts.save(older.content)
        hasDraft = true
        let drafts = drafts
        Task {
            await drafts.flush()
            if !drafts.hasPendingChanges { await drafts.deleteRow(older.id) }
        }
    }

    /// "Discard": only the older edit's row goes; the form's text stays.
    func discardOlderDraft() {
        guard let older = olderDraft else { return }
        olderDraft = nil
        let drafts = drafts
        Task { await drafts.deleteRow(older.id) }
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
        content = ""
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

    func confirmSplit() {
        splitAcknowledged = true
        if let paste = pendingPaste {
            dialog = nil
            content = paste
            drafts.save(paste)
            hasDraft = true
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
                applyToReplies: Bool? = nil) async {
        followAccountDefaults()
        let edit = config.edit
        if !(edit == nil && uploadedFile != nil) && content.jsTrimmed.isEmpty {
            dialog = nil
            error = "Content is required."
            return
        }
        if let edit, edit.hasGeneratedTTS, regenerateTts == nil, content != base {
            dialog = .tts
            return
        }
        if let edit, edit.hasChildren, applyToReplies == nil,
           (openedPrivacy != nil && privacy != openedPrivacy)
            || (openedAIUsage != nil && aiUsage != openedAIUsage) {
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

        dialog = nil
        loading = true
        error = nil
        newerVersion = false
        do {
            if let result = try await send(regenerateTts: regenerateTts, applyToReplies: applyToReplies) {
                loading = false
                if !config.isEdit { app.markHasOwnEntries() }
                onSuccess(result)
            }
        } catch {
            loading = false
            isUploading = false
            uploadProgress = 0
            // The recording is no longer open, and this press saved nothing (#1008): the server's words
            // say that the next Send saves the text, as a typed entry.
            if (error as? APIError)?.code == Self.recordingClosedCode { streamingSessionId = nil }
            if let refusal = QuotesNotPublic(error) {
                // Nothing was saved: the form keeps its text and settings.
                dialog = .quotesNotPublic(refusal)
            } else if config.isEdit, ContentEditQueue.isContentChanged(error) {
                // Nothing was saved: the entry changed since the form was opened
                // (#799). The text stays in the form and on the server (its draft).
                newerVersion = true
                self.error = Self.newerEntryEditMessage
                // Saved as a draft at once, with the form's base: another
                // device's Save may have deleted this form's draft, and going
                // back must not lose the text (#799 review). Reopened, the form
                // offers it beside the entry's current text.
                // Only typed text: a refused settings-only Save keeps no copy of
                // the old text as "your unsaved edit" (#799 second review).
                if content != base {
                    drafts.save(content)
                    await drafts.flush()
                    hasDraft = true
                }
            } else if uploadedFile != nil, SpendCap.isSpendCapError(error) {
                app.toasts.show(SpendCap.toastMessage(.upload), duration: 8)
            } else if let apiError = error as? APIError {
                // The recording of this text is gone (sent or discarded elsewhere), or an older
                // server never ended it (400): the next Send saves the text as a typed one.
                if apiError.status == 404 || (apiError.status == 400 && apiError.code == nil) { streamingSessionId = nil }
                self.error = apiError.userMessage(fallback: "Error submitting form.")
            } else {
                self.error = error.localizedDescription.isEmpty ? "Error submitting form." : error.localizedDescription
            }
        }
    }

    /// 409 of `save-as-node`: the recording is no longer open and the press saved nothing (#1008).
    static let recordingClosedCode = "recording_closed"

    /// This form's key since its first press, or since the draft became its text. Another form at the
    /// same place (Write New Entry beside Text mode, a reply open in two tabs) that is sent or
    /// discarded takes only the phone's copy away.
    @ObservationIgnored private var ownSendKey: String?

    /// Goes along with every new entry, the same one until an answer says that the entry is saved: a
    /// press after a lost answer gets the entry that is there (#1008, `docs/SEND-ONCE.md`). The server
    /// compares the text and the settings, the form nothing.
    private func sendKey() -> String {
        let key = SendKeys.key(parentId: config.parentId, own: ownSendKey, defaults: defaults)
        ownSendKey = key
        return key
    }

    /// The entry is saved, the box was emptied or the draft discarded: what is written next is new.
    /// An edit has no key.
    private func forgetSendKey() {
        guard !config.isEdit else { return }
        ownSendKey = nil
        SendKeys.forget(parentId: config.parentId, defaults: defaults)
    }

    /// Returns the result to hand to the host, or nil when the form keeps
    /// waiting (an upload being transcribed reports through `onSuccess` itself).
    private func send(regenerateTts: Bool?, applyToReplies: Bool?) async throws -> NodeFormResult? {
        let api = app.api
        let privacyLevel = effectivePrivacy

        // Custom submit (Text mode, read replies).
        if let override = config.submitOverride, !config.isEdit, uploadedFile == nil {
            let result = try await override(NodeFormSubmission(content: content, parentId: config.parentId,
                                                               privacy: privacyLevel, aiUsage: aiUsage,
                                                               streamingSessionId: streamingSessionId,
                                                               sendKey: sendKey()))
            await clearAfterSend()
            streamingSessionId = nil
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
        if useAgenticPrompt && !config.isEdit && uploadedFile == nil && streamingSessionId == nil
            && config.parentId == nil && aiOn {
            let body: JSONValue = .object([
                "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
                "ai_usage": .string(aiUsage.rawString), "auto_generate": .bool(autoGenerateOn),
                "send_key": .string(sendKey()),
            ])
            let answer: TextmodeStartResponse = try await api.post(APIPath.textmodeStart, json: body)
            await clearAfterSend()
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
        if let sid = streamingSessionId, uploadedFile == nil {
            let topLevelWithAI = config.parentId == nil && aiOn
            let key = sendKey()
            // The settings the form shows now, which can differ from the ones the recording started with.
            var body: [String: JSONValue] = [
                "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
                "ai_usage": .string(aiUsage.rawString), "send_key": .string(key),
            ]
            // Read together with the key only; the entry goes where the recording was made.
            if let parentId = config.parentId { body["parent_id"] = .int(parentId) }
            if topLevelWithAI && useAgenticPrompt { body["agentic"] = .bool(true) }
            if topLevelWithAI && autoGenerateOn && config.allowAgenticPrompt { body["auto_generate"] = .bool(true) }
            let answer: SaveAsNodeResponse = try await api.post(APIPath.streamingSaveAsNode(sid), json: .object(body))
            await clearAfterSend()
            streamingSessionId = nil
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
                                  llmError: answer.llmError, llmErrorCode: answer.llmErrorCode, sendKey: key)
        }

        if let edit = config.edit {
            var body: [String: JSONValue] = [
                "content": .string(content), "privacy_level": .string(privacy.rawString),
                "ai_usage": .string(aiUsage.rawString),
                // The text the form was opened on (#799): saved only while it is
                // still the entry's text; untouched text saves only the settings.
                "base_content": .string(base),
            ]
            if edit.detachPrompt && content != base { body["detach_prompt"] = .bool(true) }
            if regenerateTts == true { body["regenerate_tts"] = .bool(true) }
            if applyToReplies == true { body["apply_to_descendants"] = .bool(true) }
            let answer: NodeUpdateResponse = try await api.put(APIPath.node(edit.nodeId), json: .object(body))
            await clearAfterSend()
            return NodeFormResult(id: answer.node.id, editedNode: answer.node,
                                  descendantsUpdated: answer.descendantsUpdated,
                                  keptFromTrain: answer.keptFromTrain, privacy: answer.node.privacyLevel)
        }

        if let file = uploadedFile {
            let nodeId = try await upload(file, privacy: privacyLevel)
            try await awaitTranscription(nodeId: nodeId, privacy: privacyLevel)
            return nil
        }

        let key = sendKey()
        var body: [String: JSONValue] = [
            "content": .string(content), "privacy_level": .string(privacyLevel.rawString),
            "ai_usage": .string(aiUsage.rawString), "send_key": .string(key),
        ]
        body["parent_id"] = .optional(config.parentId)
        let created: NodeCreateResponse = try await api.post(APIPath.nodes, json: .object(body))
        await clearAfterSend()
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
                let reply = try await ReplyOnce.ask(key, under: entry) {
                    let answer: LLMRequestResponse = try await api.post(
                        APIPath.nodeLLM(entry),
                        json: .object(["source_mode": .string("textmode"), "auto_generate": .bool(true)]))
                    return answer.nodeId
                }
                return NodeFormResult(id: reply, awaitLLM: reply, tipId: created.tipId, privacy: entryPrivacy)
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
        return NodeFormResult(id: created.id, tipId: created.tipId, privacy: entryPrivacy, sendKey: key)
    }

    /// A successful send deletes the place's drafts, an older edit on offer
    /// included (#761: Save with it on screen keeps the form's text). The form goes
    /// on showing what was sent, its settings too, until its host replaces it.
    private func clearAfterSend() async {
        sent = (drafts.settings, showsSelectors)
        drafts.forget()
        letGoOfRecording()
        if config.isEdit {
            // Only the rows this form showed: another device's unsaved edit of
            // the entry stays, to be offered next time (#799 review).
            await drafts.deleteShown(also: olderDraft?.id)
        } else {
            await drafts.delete()
            // After the draft, never before it: ended in between, the app finds the draft with its key,
            // or no draft and then forgets the key (`start`).
            forgetSendKey()
        }
        hasDraft = false
        olderDraft = nil
        recordingNote = nil
        offerProblem = nil
    }

    // MARK: Upload and transcription

    private func upload(_ file: PickedAudioFile, privacy: PrivacyLevel) async throws -> Int {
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
        form.addField("send_key", sendKey())
        var request = form.request(.post, APIPath.nodes)
        request.timeout = 300
        let created: NodeCreateResponse = try await app.api.send(request)
        // Saved: the same file sent again after a failed transcription is a new entry (as on the web).
        forgetSendKey()
        return created.id
    }

    /// Port of `utils/chunkedUpload.js`: 5 MB chunks, 3 tries each (1 s, 2 s backoff).
    private func uploadInChunks(_ file: PickedAudioFile, privacy: PrivacyLevel) async throws -> Int {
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
            return finished.id
        } catch {
            app.api.fireAndForget(.json(.post, APIPath.uploadCleanup, .object(["upload_id": .string(uploadId)])))
            throw error
        }
    }

    /// Polls `transcription-status` every 2 s until the node is transcribed.
    private func awaitTranscription(nodeId: Int, privacy: PrivacyLevel) async throws {
        transcriptionStatus = .pending
        let outcome = await Poller.runStatus(options: .init(interval: 2),
            fetch: { [app] in try await app.api.get(APIPath.transcriptionStatus(nodeId), poll: true, as: TranscriptionStatus.self) },
            onUpdate: { [weak self] status in
                self?.transcriptionStatus = status.status
                self?.transcriptionProgress = status.progress
            })
        loading = false
        transcriptionStatus = nil
        if case .finished(let status) = outcome, status.status == .completed {
            await clearAfterSend()
            uploadedFile = nil
            // An uploaded entry's reply (#342): the entry opens waiting for it,
            // as a typed or recorded one; or the server says why it was skipped.
            for warning in status.warnings { app.toasts.show(warning, duration: 10) }
            app.markHasOwnEntries()
            onSuccess(NodeFormResult(id: status.nodeId ?? nodeId, awaitLLM: status.llmNodeId, tipId: status.tipId,
                                     privacy: privacy))
        } else if case .finished(let status) = outcome {
            error = status.error ?? "Transcription failed"
        }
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
        guard let recording = recordingOnOffer, !isRecordingBusy, !isDiscardingRecording else { return }
        recordingOnOffer = nil
        offerProblem = nil
        isRecoveringAudio = true
        spoken = SpokenText(after: content)
        drafts.recoveryStarts(recording.sessionId, has: newest(recording.sessionId, over: recording.chosen))
        offerTask = Task { [weak self, leftRecording] in
            let outcome = await leftRecording.text(
                of: recording, accepted: { await self?.taken(recording) },
                onSettings: { self?.recordingHas($0, recording) }, onText: { self?.put($0) }, isOver: { self == nil })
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
        let before = recordingOnOffer.flatMap { $0.sessionId == offered.sessionId ? $0.chosen : nil }
        offered.chosen = newest(offered.sessionId, over: offered.chosen).after(drafts.settings(of: offered.sessionId) ?? before ?? drafts.start)
        return offered
    }

    /// One that goes on waiting here has what was chosen for it in this form.
    private func asKnown(_ recording: InterruptedDraft?) -> InterruptedDraft? {
        guard var known = recording, let its = drafts.settings(of: known.sessionId) else { return recording }
        known.chosen = its
        return known
    }

    /// The recording is this form's now. It may have got other settings since it was offered here.
    private func taken(_ recording: InterruptedDraft) async {
        if let found = try? await drafts.find() {
            if let now = found.recording, now.sessionId == recording.sessionId {
                recordingHas(now.chosen, recording)
            } else if let text = found.draft, text.sessionId == recording.sessionId {
                recordingHas(text.recorded ?? text.chosen, recording)
            }
        }
        drafts.recoveryGoesOn()
    }

    private func recordingHas(_ its: ChosenSettings, _ recording: InterruptedDraft) {
        drafts.recordingHas(newest(recording.sessionId, over: its))
    }

    private func recordingAnswered(_ recording: InterruptedDraft, _ outcome: LeftRecording.Outcome) async {
        isRecoveringAudio = false
        switch outcome {
        case .text(let text):
            // Its settings come with it, and with its sound alone too.
            put(text)
            drafts.recordingArrives()
            streamingSessionId = recording.sessionId
            recordingNote = recording.note
            if text.isEmpty {
                // Nothing may be saved here with a choice made from now on.
                drafts.recordingFailed()
                offerProblem = LeftRecording.noWords
            } else {
                drafts.recordingEnds(recording.sessionId)
            }
            // Also one without words: "Discard draft" deletes its sound.
            hasDraft = true
            if !content.jsTrimmed.isEmpty {
                drafts.save(content)
                await drafts.flush()
            }
            // Another one is offered once this one is sent or discarded.
            await lookAgain()
        case .stays(let problem):
            content = spoken.without(in: content)
            drafts.recordingFailed()
            offerProblem = problem
            recordingOnOffer = asKnown(recording)
        case .notHere(let problem):
            content = spoken.without(in: content)
            drafts.recordingEnds(recording.sessionId)
            offerProblem = problem
            await lookAgain()
        case .formGone:
            drafts.recordingEnds(recording.sessionId)
        }
    }

    /// Sent or discarded: what is chosen from now on is for the form's next text. A recording that is
    /// still on offer here keeps what was chosen for it.
    private func letGoOfRecording() {
        recordingOnOffer = asKnown(recordingOnOffer)
        drafts.recordingEnds()
    }

    /// "Discard", or "Leave it there" at one that another device holds, which deletes nothing.
    func dismissRecording() {
        guard let recording = recordingOnOffer, !isDiscardingRecording else { return }
        offerProblem = nil
        if recording.liveElsewhere {
            drafts.recordingEnds(recording.sessionId)
            leftThere.insert(recording.sessionId)
            recordingOnOffer = nil
            return
        }
        isDiscardingRecording = true
        offerTask = Task {
            offerProblem = await leftRecording.discard(recording.sessionId)
            isDiscardingRecording = false
            guard offerProblem == nil else { return }
            drafts.recordingEnds(recording.sessionId)
            recordingOnOffer = nil
            await lookAgain()
        }
    }

    /// The recording is not on offer here any more: what else waits in this place. It hid the draft
    /// of a typed text, which the next letter would be saved over. Text in the box stays.
    private func lookAgain() async {
        let before = content
        guard let found = try? await drafts.find() else { return }
        recordingOnOffer = offeredHere(found.recording.flatMap {
            leftThere.contains($0.sessionId) || $0.sessionId == streamingSessionId ? nil : $0
        })
        // An empty box: not one whose text was sent or discarded meanwhile, nor that of a
        // recording without words.
        if before.jsTrimmed.isEmpty, content.jsTrimmed.isEmpty, streamingSessionId == nil,
           let draft = found.draft, !draft.content.isEmpty {
            drafts.hold(draft)
            show(draft)
        }
    }

    // MARK: Dictation hook (M3)

    /// M3's recorder calls these while dictating into the form (text-mode path:
    /// finalize without the Voice label, then `save-as-node` on Send).
    func dictationStarted() {
        spoken = SpokenText(after: content)
        if recordingNote == SpokenText.atTheEnd { recordingNote = nil }
        offerProblem = nil
        sent = nil
        isRecording = true
        // One that waits here keeps what was chosen for it.
        recordingOnOffer = asKnown(recordingOnOffer)
        drafts.recordingStarts()
    }

    /// The recording's text so far goes into the box, which the person may have changed (A.247).
    private func put(_ text: String) {
        whileWriting {
            content = spoken.put(text, into: content)
            return spoken.caret
        }
        if spoken.isMoved { recordingNote = SpokenText.atTheEnd }
    }

    /// The server has the recording's session.
    func dictationSession(_ sessionId: String) { drafts.recordingStarted(sessionId) }

    func dictationTranscript(_ transcript: String) {
        put(transcript)
        if spoken.hasWords { drafts.recordingArrives() }
    }

    func dictationFinished(sessionId: String, transcript: String) {
        isRecording = false
        loading = false
        put(transcript)
        drafts.recordingArrives()
        drafts.recordingEnds(sessionId)
        streamingSessionId = sessionId
        recordingNote = spoken.isMoved ? SpokenText.atTheEnd : nil
        drafts.save(content)
        hasDraft = true
    }

    /// Over without a text and without an error: nothing was recorded, or the form left the
    /// screen while it ran.
    func dictationLeft() {
        isRecording = false
        drafts.recordingEnds()
    }

    /// Another device goes on with the recording, or ended it: it isn't this form's any more.
    func dictationOver() { drafts.recordingEnds() }

    func dictationFailed(_ message: String?, spendCapped: Bool) {
        drafts.recordingFailed()
        isRecording = false
        loading = false
        if !spendCapped { error = message ?? "Streaming transcription failed" }
    }
}
