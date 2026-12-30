import SwiftUI
import Observation
import os

/// A node the kebab actions act on (focal, ancestor or child).
struct NodeTarget: Identifiable, Equatable {
    var id: Int
    var content: String
    var privacy: PrivacyLevel?
    var aiUsage: AIUsage?
    var childCount: Int
    var hasChildren: Bool
    var hasTTS: Bool
    var hasPromptArtifact: Bool
    /// An AI reply: in a shared thread its edit form offers Only me and the
    /// thread's people, not Everyone.
    var isAIReply = false
    /// Fetched through the X API: the editor offers no Train (#689).
    var trainRefused = false
    /// The AI usage a reply starts with there, where the page knows it.
    var replyAIUsage: AIUsage?
}

/// State and behaviour of one thread screen (web `NodeDetail`, map D §1, §4.7–4.8, §5).
/// Each pushed `/node/<id>` gets its own model, as the web remounts per node.
@MainActor
@Observable
final class ThreadModel {
    let nodeId: Int
    @ObservationIgnored private let initialAwaitLLM: Int?
    @ObservationIgnored private weak var app: AppState?

    /// The account's Default AI usage is None: no control here starts a request
    /// (LLM Response, Glean, Auto-generate), whatever an entry is marked (Peter,
    /// 2026-12-14). Speech already made still plays.
    var accountAIOff: Bool { AccountAI.off(app?.user?.defaultAIUsage) }
    @ObservationIgnored private let log = Logger(subsystem: "org.loore.app", category: "thread")

    private(set) var node: NodeDetail? {
        didSet {
            changes += 1
            if oldValue == nil, let node { isLong = node.ancestors.count > ThreadRows.mostAbove }
        }
    }
    /// Raised by everything this page changes or saves in its thread: an edit, a tick, a pin, a
    /// deleted reply, a decision, a finished reply. See `latestEntry`.
    @ObservationIgnored private var changes = 0
    /// Many entries above the open one when the page was opened: how the page is laid out
    /// (`ThreadRows`). It stays so while the page is open.
    @ObservationIgnored private(set) var isLong = false
    private(set) var loading = true
    /// Replaces the page, as on the web.
    private(set) var pageError: String?
    private(set) var quotes = QuoteData()

    /// An entry this account may not open, or none at all (#704).
    static let notSharedMessage = "This entry isn't shared with you. It may be private, or it may have been deleted."

    // Reply generation
    private(set) var llmTaskNodeId: Int?
    private(set) var llmRequesting = false
    private(set) var llmPollStatus: TaskStatus?
    private(set) var streamText = ""
    /// The model the LLM Response picker shows: the account's until the picker fills
    /// in the thread's.
    var selectedModel: String?
    /// The model the person picked in that picker on this page, else nil.
    private(set) var pickedModel: String?

    /// The picker's row was chosen (not the default it fills in by itself).
    func modelPicked(_ id: String) {
        selectedModel = id
        pickedModel = id
    }

    /// The model a reply asked for on this page names (#791): the one picked here,
    /// while the picker still shows it. Otherwise none, and the server continues on
    /// the thread's model (`resolve_chat_model`), the account's in a thread with no AI
    /// reply yet. The account's model sent unpicked moved the thread to it, and that
    /// turn read the whole thread uncached.
    var requestModel: String? {
        guard let pickedModel, pickedModel == selectedModel else { return nil }
        return pickedModel
    }

    // UI state
    private(set) var pinLoading = false
    private(set) var voiceLoading = false
    private(set) var readLoading = false
    /// The Glean button's own model (read models only, #355): the picker beside
    /// it, for everyone who gleans (#435, Peter 2026-10-09); nil until it loads.
    var readModel: String?
    /// The read model the person picked in that picker on this page, else nil.
    private(set) var pickedReadModel: String?

    /// The Glean picker's row was chosen (not the default it fills in by itself).
    func readModelPicked(_ id: String) {
        readModel = id
        pickedReadModel = id
    }

    /// The model a Glean asked for on this page names: the one picked here, while
    /// the picker still shows it. Otherwise none, and the server takes the default at
    /// that moment (`resolve_read_model`), which follows the both-providers answer,
    /// also one given after the page opened (second review of PR 960; LLM Response
    /// does the same, #791).
    var gleanRequestModel: String? {
        guard let pickedReadModel, pickedReadModel == readModel else { return nil }
        return pickedReadModel
    }
    /// The Glean source chosen in the list beside Glean on this page
    /// (NEWS_GLEAN_V1); it is remembered on the server too. Nil: Glean's own
    /// default here (the reply's source, else the user's choice).
    private(set) var pickedSource: String?
    var toolActionsExpanded = false
    var replyTarget: NodeTarget?
    var editTarget: NodeTarget?
    var deleteTarget: NodeTarget?
    var showPromptEditConfirm = false
    var showEditForm = false
    var pendingPromptDelete: (targetId: Int, withDescendants: Bool)?
    var showPromptDeleteDialog = false
    private(set) var deleteChecking = false
    /// Leaving the thread (a reader, Peter 2026-11-23): what the dialog says
    /// closes, from the server's preview; nil while no dialog is open.
    var leavePlan: CircleLeavePlan?
    private(set) var leaving = false

    @ObservationIgnored private var awaitHandled = false
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    @ObservationIgnored private var streamTask: Task<Void, Never>?
    @ObservationIgnored private var quotesKey = ""
    @ObservationIgnored private var quotesVersion = 0

    /// Write tool calls waiting for the user's approval in this thread (2026-11-12).
    @ObservationIgnored let approvals: ToolApprovalsModel
    /// The approval dialog opens by itself on the screen's first load only.
    @ObservationIgnored private var firstLoadDone = false

    init(nodeId: Int, awaitLLM: Int?, app: AppState) {
        self.nodeId = nodeId
        self.initialAwaitLLM = awaitLLM
        self.app = app
        selectedModel = app.user?.preferredModel
        approvals = ToolApprovalsModel(api: app.api, nodeId: nodeId)
        approvals.onApproved = { [weak app] item in
            // What the call wrote shows where it lives.
            ToolApprovalsModel.signalApproved(item, signals: app?.signals)
        }
        checklistEdits.onSaved = { [weak self] in self?.changes += 1 }
        approvals.onPendingChanged = { [weak self, weak app] _ in
            self?.changes += 1
            // A Voice conversation in this thread may be waiting for this decision
            // (its Record, the lock screen's too, comes back when nothing waits).
            app?.audio.toolApprovalsDecidedElsewhere()
        }
        approvals.onGroupDone = { [weak self] in
            // The reply's Actions taken (and what it changed) are new.
            Task { await self?.reload() }
        }
    }

    // MARK: Derived

    private var me: CurrentUser? { app?.user }

    var isOwner: Bool {
        guard let node else { return false }
        return ownedByMe(userId: node.user?.id, parentUserId: node.parentUserId, nodeType: node.nodeType,
                         humanOwnerUsername: node.humanOwnerUsername)
    }

    /// An AI reply belongs to the person who asked for it. Where the server
    /// names that person (`human_owner_username`, on AI replies in a shared
    /// thread) the name decides: under another person's node `parent_user_id`
    /// is that person, not the one who asked.
    func ownedByMe(userId: Int?, parentUserId: Int?, nodeType: NodeType, humanOwnerUsername: String? = nil) -> Bool {
        guard let me else { return false }
        if userId == me.id { return true }
        guard nodeType == .llm else { return false }
        if let human = humanOwnerUsername, !human.isEmpty { return human == me.username }
        return parentUserId == me.id
    }

    var isLLMNode: Bool { node.map { $0.nodeType == .llm || $0.llmModel != nil } ?? false }

    // MARK: "No other user sees this reply" (2026-11-12)

    /// A private AI reply of the viewer's under a node others can read. In a
    /// circle-shared thread the reply under another person's node is the
    /// viewer's by `humanOwnerUsername` (ownedByMe), not by `parentUserId`.
    func showsPrivateReplyNote(nodeType: NodeType, llmModel: String?, userId: Int?, parentUserId: Int?,
                               humanOwnerUsername: String? = nil, deleted: Bool = false,
                               privacy: PrivacyLevel?, parentPrivacy: PrivacyLevel?) -> Bool {
        SharedThread.showsPrivateReplyNote(
            isAIReply: nodeType == .llm || llmModel != nil,
            owned: ownedByMe(userId: userId, parentUserId: parentUserId, nodeType: nodeType,
                             humanOwnerUsername: humanOwnerUsername),
            deleted: deleted, privacy: privacy, parentPrivacy: parentPrivacy)
    }

    /// The focal node; its parent is the last ancestor.
    var focalShowsPrivateReplyNote: Bool {
        guard let node else { return false }
        return isOwner && SharedThread.showsPrivateReplyNote(
            isAIReply: isLLMNode, owned: true, privacy: node.privacyLevel,
            parentPrivacy: parentAncestor?.privacyLevel)
    }

    /// An ancestor; its parent is the one before it (the root has none shown).
    func showsPrivateReplyNote(ancestorAt index: Int) -> Bool {
        guard let ancestors = node?.ancestors, ancestors.indices.contains(index), index > 0 else { return false }
        let n = ancestors[index]
        return showsPrivateReplyNote(nodeType: n.nodeType, llmModel: n.llmModel, userId: n.userId,
                                     parentUserId: n.parentUserId, humanOwnerUsername: n.humanOwnerUsername,
                                     deleted: n.deleted, privacy: n.privacyLevel,
                                     parentPrivacy: ancestors[index - 1].privacyLevel)
    }

    /// A reply in the tree, under a parent with `parentPrivacy`.
    func showsPrivateReplyNote(_ n: TreeNode, parentPrivacy: PrivacyLevel?) -> Bool {
        showsPrivateReplyNote(nodeType: n.nodeType, llmModel: n.llmModel, userId: n.userId,
                              parentUserId: n.parentUserId, humanOwnerUsername: n.humanOwnerUsername,
                              deleted: n.deleted || n.inaccessible,
                              privacy: n.privacyLevel, parentPrivacy: parentPrivacy)
    }

    var isLLMPending: Bool { isLLMNode && (node?.llmTaskStatus?.isInFlight ?? false) }

    /// A read waiting in a provider batch (`_batch` submitted/cancelling).
    var isBatchWait: Bool {
        node?.toolCallsMeta?.contains { $0.name == "_batch" && ["submitted", "cancelling"].contains($0.status ?? "") } ?? false
    }

    var isPublicThread: Bool { node?.privacyLevel == .public }

    // Circles: a shared thread. An AI reply here works like an AI reply in a
    // private thread: every member (the author and each reader) can generate
    // one under their own nodes of the thread (the public rule, Peter
    // 2026-11-12), with their own model and profile, and it is marked with
    // their name. Like every AI reply it is created private
    // (Peter, 2026-11-12): only the one who asked reads it until they share it
    // with the thread through Edit. No auto-generate in the thread, for the
    // author too; no Voice Mode in someone else's.
    var audience: NodeAudience? { (app?.capabilities.circlesEnabled ?? false) ? node?.audience : nil }
    /// A node of a circle-shared thread the viewer reads as its author or a reader.
    var isCircleThread: Bool { audience != nil }
    var isForeignShared: Bool { audience.map { !$0.isAuthor } ?? false }
    /// The user's own Only-me node in a shared thread: an AI reply under it is
    /// an Only-me reply in that thread, asked about in the dialog when its key
    /// is not empty.
    var threadReads: ThreadAIReads? {
        guard app?.capabilities.circlesEnabled ?? false, audience == nil else { return nil }
        return node?.threadAIReads
    }
    /// The shared entry the next AI reply is written under, for what "Don't
    /// ask again in this thread" stores.
    private var aiReplyEntryId: Int? { audience?.entryId ?? threadReads?.entryId }
    /// What the open dialog says the reply reads of the user's data.
    var aiReplyReads: [String] { audience?.aiReads ?? threadReads?.aiReads ?? [] }
    /// The thread's prompt is an older version of Loore's own default: the
    /// dialog says so (Peter, 2026-11-12).
    var aiReplyOlderDefault: Bool { audience?.aiReadsOlderDefault ?? threadReads?.aiReadsOlderDefault ?? false }
    /// A prompt someone else wrote shows the user's own artifacts in place of
    /// its placeholders only in a shared thread (Circles); everywhere else a
    /// placeholder without an artifact reads "[… not available]", as before.
    var artifactsForOwner: Bool { isOwner || !isCircleThread }
    /// The "Generate an AI reply?" dialog. Closing it any other way than
    /// with its Generate button answers no.
    var showAIReplyDialog = false {
        didSet { if !showAIReplyDialog { answerAIReplyDialog(false) } }
    }
    @ObservationIgnored private var aiReplyAnswer: CheckedContinuation<Bool, Never>?
    /// The `ai_reads_key` of the list the open dialog shows.
    @ObservationIgnored private var aiReplyDialogKey = ""
    static let aiReadsChangedCode = "circle_ai_reads_changed"

    /// Why the AI-reply control is off in a shared thread, in a sentence, or
    /// nil when a reply can be generated.
    var aiReplyOffReason: String? {
        guard let audience, let node else { return nil }
        return CirclesWording.aiReplyOffReason(audience, nodeAIUsage: node.aiUsage,
                                               myDefaultAIUsage: me?.defaultAIUsage)
    }

    /// The people who read the thread, except the viewer (the reply dialog
    /// for typed replies names them).
    var aiReplyNames: [String] { CirclesWording.replyAudienceNames(audience, me: me?.username) }

    /// The go-ahead for an AI reply. `ack` is what the user agreed to (the
    /// dialog showed that list, or it was stored with "Don't ask again"); nil
    /// when the thread has no `ai_reads_key`.
    struct AIReplyGo: Equatable {
        var ack: String?
    }

    /// The prefix of an agreement given in the dialog before an AI reply. The
    /// reply is its requester's alone, so the dialog names no readers.
    static let aiReplyPrivateAckPrefix = "private:"

    /// What the dialog stores and sends for a key.
    static func aiReplyPrivateAck(_ key: String) -> String { aiReplyPrivateAckPrefix + key }

    /// Whether "Don't ask again in this thread" holds for the reply about to
    /// be generated, and what it then sends as `ai_reads_ack`. nil: the
    /// dialog is due. It holds for exactly the key it was stored for:
    /// `private:<key>`, or the bare key an earlier version stored for a
    /// reply shared with the thread (the server takes both for a private
    /// reply). Without a key there is nothing to agree to.
    static func aiReplyStanding(stored: String?, key: String) -> AIReplyGo? {
        if key.isEmpty { return AIReplyGo(ack: nil) }
        guard let stored, !stored.isEmpty else { return nil }
        if stored == key || stored == aiReplyPrivateAck(key) { return AIReplyGo(ack: stored) }
        return nil
    }

    /// Before an AI reply is generated in a shared thread whose prompt,
    /// written by someone else, reads the requester's data or turns tools on
    /// (a non-empty `ai_reads_key`), the dialog says what the reply reads
    /// ("Generate an AI reply?", "No other user will see it."). Not asked without
    /// a key, or when "Don't ask again in this thread" holds
    /// (`aiReplyStanding`). `force` asks whatever is stored (the server said
    /// the list changed). nil when the user cancels.
    func confirmAIReply(force: Bool = false) async -> AIReplyGo? {
        guard let entryId = aiReplyEntryId else { return AIReplyGo(ack: nil) }
        let key = audience?.aiReadsKey ?? threadReads?.aiReadsKey ?? ""
        if key.isEmpty { return AIReplyGo(ack: nil) }
        let stored = UserDefaults.standard.string(forKey: DefaultsKey.circleAiReplyAck(entryId: entryId, userId: me?.id))
        if !force, let standing = Self.aiReplyStanding(stored: stored, key: key) { return standing }
        answerAIReplyDialog(false)
        let go = await withCheckedContinuation { continuation in
            aiReplyAnswer = continuation
            aiReplyDialogKey = key
            showAIReplyDialog = true
        }
        return go ? AIReplyGo(ack: Self.aiReplyPrivateAck(key)) : nil
    }

    private func answerAIReplyDialog(_ go: Bool) {
        aiReplyAnswer?.resume(returning: go)
        aiReplyAnswer = nil
    }

    /// The AI-reply control was pressed: the reply is watched on its own page (#367).
    func aiReplyPressed() {
        guard app != nil, aiReplyOffReason == nil, !llmRequesting, !NodePrefetch.shared.isPending else { return }
        Task {
            do {
                if let newId = try await requestConfirmedLLM(for: nodeId) { openThread(newId, awaitLLM: newId) }
            } catch {
                handleLLMRequestError(error)
            }
        }
    }

    /// The dialog's Generate button. "Don't ask again in this thread" stores
    /// `private:<key>` of the list that was shown, so it stops holding when
    /// the list changes.
    func aiReplyConfirmed(dontAskAgain: Bool) {
        if dontAskAgain, let entryId = aiReplyEntryId, !aiReplyDialogKey.isEmpty {
            UserDefaults.standard.set(Self.aiReplyPrivateAck(aiReplyDialogKey),
                                      forKey: DefaultsKey.circleAiReplyAck(entryId: entryId, userId: me?.id))
        }
        answerAIReplyDialog(true)
        showAIReplyDialog = false
    }

    /// Asks first where that is due, then requests the reply. When the
    /// server answers that what the requester's AI reads has changed (409
    /// `circle_ai_reads_changed`), the dialog comes again with the new list,
    /// whatever was stored, and Generate sends the request with the new key.
    /// That happens once at most (`retried`): refused again, for whatever
    /// reason, the error goes to the caller, which shows its message.
    /// `automatic`: the request auto-generate makes (see requestLLM).
    /// nil when the user cancels.
    func requestConfirmedLLM(for parentId: Int, automatic: Bool = false, force: Bool = false,
                             retried: Bool = false) async throws -> Int? {
        guard let go = await confirmAIReply(force: force) else { return nil }
        llmRequesting = true
        do {
            let id = try await requestLLM(for: parentId, ack: go.ack, automatic: automatic)
            llmRequesting = false
            return id
        } catch let error as APIError where error.status == 409 && error.code == Self.aiReadsChangedCode && !retried {
            llmRequesting = false
            let extra = error.body?.extra ?? [:]
            var reads: [String] = []
            if case .array(let items)? = extra["ai_reads"] { reads = items.compactMap(\.stringValue) }
            let key = extra["ai_reads_key"]?.stringValue ?? ""
            let older = extra["ai_reads_older_default"]?.boolValue ?? false
            if node?.audience != nil {
                node?.audience?.aiReads = reads
                node?.audience?.aiReadsKey = key
                node?.audience?.aiReadsOlderDefault = older
            } else if let entryId = node?.threadAIReads?.entryId {
                node?.threadAIReads = ThreadAIReads(entryId: entryId, aiReads: reads, aiReadsKey: key,
                                                    aiReadsOlderDefault: older)
            }
            return try await requestConfirmedLLM(for: parentId, automatic: automatic, force: true, retried: true)
        } catch {
            llmRequesting = false
            throw error
        }
    }

    /// Other people can read the node a reply here would answer (public or
    /// circles): Loore never replies by itself (Peter, 2026-11-12).
    var isSharedThread: Bool { node?.privacyLevel.isSharedWithOthers ?? false }

    var autoGeneratePreference: Bool {
        get { UserDefaults.standard.object(forKey: DefaultsKey.autoGenerate) == nil
            ? true : UserDefaults.standard.bool(forKey: DefaultsKey.autoGenerate) }
        set { UserDefaults.standard.set(newValue, forKey: DefaultsKey.autoGenerate) }
    }

    /// Shared threads force auto-generate off (#228 for public; circles since
    /// 2026-11-12) without touching the stored preference.
    func autoGenerateActive(_ preference: Bool) -> Bool { isSharedThread ? false : preference }

    var parentAncestor: AncestorNode? { node?.ancestors.last }

    /// A gleaning (a read reply): a render or picks, a batch, the live or
    /// glean-again marker, or a read prompt right above it — so a pending one too.
    var isReadReply: Bool {
        guard isLLMNode, let node else { return false }
        return node.readReply
            || (node.toolCallsMeta?.contains { ["_batch", "_read", "_live"].contains($0.name) } ?? false)
            || ["read", "read_thread"].contains(parentAncestor?.systemPrompt.promptKey ?? "")
    }

    /// A reply typed or recorded under a read reply is a Text-mode message (#323,
    /// `submitReadReply`). Under someone else's Glean shared with a circle the reader
    /// replies as under any node of that shared thread: the plain reply path (the form's
    /// own `POST /api/nodes/` and save-as-node), which holds the reply to the thread's rules.
    var readReplyMessage: Bool {
        isReadReply && (isOwner || node?.privacyLevel != .circles)
    }

    var inReadThread: Bool { (node?.inReadThread ?? false) || isReadReply }
    var readReplyAbove: Bool { (node?.readReplyAbove ?? false) || isReadReply }

    /// The topmost visible ancestor, else the node itself.
    var threadRootIsSystemPrompt: Bool {
        guard let node else { return false }
        return node.ancestors.first?.systemPrompt.isSystemPrompt ?? node.systemPrompt.isSystemPrompt
    }
    var threadRootId: Int? { node?.ancestors.first?.id ?? node?.id }
    var threadRootIsPublic: Bool {
        guard let node else { return false }
        if let root = node.ancestors.first { return root.privacyLevel == .public }
        return node.privacyLevel == .public
    }

    var showProposal: Bool {
        guard let node, !node.content.isEmpty, !isLLMPending else { return false }
        if isLLMNode { return ProposalParser.hasProposalSections(node.content) }
        return isOwner && (me?.shareV1Enabled ?? false) && ProposalParser.hasShareBlocks(node.content)
    }

    // MARK: Errands (A.240, web NodeDetail)

    /// An offer of an errand stands under the reply, not in its text.
    var hasErrandOffer: Bool {
        guard let node, isLLMNode, !isLLMPending, ErrandText.offer(node.toolCallsMeta) != nil else { return false }
        return !ErrandText.splitOffer(node.content).line.isEmpty
    }

    /// The errand this entry came back from, for its owner.
    var errandOfResult: Int? { isOwner && !isLLMPending ? ErrandText.errandOfResult(node?.toolCallsMeta) : nil }

    /// Of what an errand brought back the answer stands in the entry's text; Loore's
    /// words on it and the rest follow under it (`ErrandUnderResult`).
    var errandParts: ErrandText.ResultParts? {
        guard let node, errandOfResult != nil else { return nil }
        return ErrandText.resultParts(node.toolCallsMeta, content: node.content)
    }

    /// The entry's text without what stands under it.
    var replyText: String {
        guard let node else { return "" }
        if hasErrandOffer { return ErrandText.splitOffer(node.content).rest }
        return errandParts?.lead ?? node.content
    }

    /// LLM Response: in craft mode, and in every shared thread, where it is the
    /// only way to a reply (auto-generate is off there). In a circle-shared
    /// thread it follows the public rule (Peter, 2026-11-12): a member has it
    /// under their own nodes only, and writes a reply first to ask under it;
    /// where AI usage closes it, it stays, disabled, with `aiReplyOffReason`.
    /// Not where the thread is too long for another reply (#648): the form
    /// offers a new thread instead.
    func showCraftBar(craftMode: Bool, autoGenerate: Bool) -> Bool {
        guard let node, !isLLMPending else { return false }
        if isCircleThread {
            return isOwner && (craftMode || isSharedThread) && !autoGenerateActive(autoGenerate)
                && !atThreadLimit
        }
        return isOwner && (craftMode || isSharedThread) && !autoGenerateActive(autoGenerate)
            && node.aiUsage != .off && !accountAIOff && !atThreadLimit
    }

    // MARK: Long threads (#648)

    /// The server's text from a refused reply request, shown in the form's limit state.
    private(set) var threadLimitMessage: String?

    /// How close the next AI reply here is to the thread's limit, for the owner:
    /// what the form shows above the composer (nil: nothing).
    var threadLength: ThreadLength? {
        guard isOwner, !isLLMPending else { return nil }
        return node?.threadLength
    }

    /// No AI reply here: LLM Response, Glean and the automatic reply are not
    /// offered; writing still works.
    var atThreadLimit: Bool { isOwner && node?.threadLength == .limit }

    /// The limit state's text: a refused request's own words first, then the
    /// server's reason with the node (`thread_length_message`: the thread is long,
    /// or an entry or what it quotes is too large), else the app's.
    var threadLimitText: String {
        threadLimitMessage ?? node?.threadLengthMessage ?? ThreadLength.limitText
    }

    /// A reply request came back `thread_too_long`: the form switches to its
    /// limit state (the GET that opened the page was under the notice, or older).
    func threadReachedLimit(message: String?) {
        let text = message?.trimmingCharacters(in: .whitespacesAndNewlines)
        threadLimitMessage = (text?.isEmpty ?? true) ? nil : text
        node?.threadLength = .limit
    }

    /// "Start a new thread": the Write screen (Text mode), the app's way to start one.
    func startNewThread() {
        app?.open(.textMode())
    }

    var tabTitle: String {
        guard let node else { return "Loore" }
        if isLLMPending { return isBatchWait ? "Processing…" : (isReadReply ? "Gleaning…" : "Thinking…") }
        let first = (node.content.jsTrimmed.jsLines.first ?? "")
        let line = JSRegex.replaceFirst(first, #"^[#>\s]+"#, "").jsPrefix(120)
        return line.isEmpty ? "Loore" : line
    }

    // MARK: Loading

    func start() async {
        await load()
        handleAwaitLLM()
    }

    func load() async {
        guard let app else { return }
        loading = node == nil
        do {
            guard let fetched = try await latestEntry(app) else { return }
            show(fetched)
            pageError = nil
            loading = false
            approvals.update(fetched.pendingApprovals, autoOpen: !firstLoadDone)
            firstLoadDone = true
            refreshQuotesIfNeeded()
            resumePendingIfNeeded()
            sayWhatIsShown()
        } catch let error as APIError {
            loading = false
            if error.status == 404 || error.status == 403 {
                // The same words for private, deleted and missing: the
                // server never says which (web NotSharedNotice, #704).
                pageError = Self.notSharedMessage
            } else if !error.isCancelled {
                pageError = "Error fetching node details."
            }
        } catch {
            loading = false
            pageError = "Error fetching node details."
        }
    }

    @ObservationIgnored private(set) var shownReport: Task<Void, Never>?

    /// In a thread of two the page says which entries it has on the screen, and
    /// Home has no line about them any more (web `useThreadShown`). Only the page
    /// says it: the Reply and Edit forms read an entry too and show none of the
    /// others. Not heard, Home keeps its line until the next page.
    private func sayWhatIsShown() {
        guard let app, let node, let audience = node.audience, audience.tells != nil else { return }
        let ids = node.shownIds
        shownReport = Task {
            let _: JSONValue? = try? await app.api.post(
                APIPath.circlesShown(audience.entryId),
                json: .object(["nodes": .array(ids.map { .number(Double($0)) })]))
        }
    }

    /// Refetches the focal node (tree included) and its quotes.
    func reload() async {
        await load()
        quotesVersion += 1
        refreshQuotesIfNeeded(force: true)
    }

    /// The entry as the server has it. An answer that was asked for before something was changed
    /// or saved on this page can hold the entry as it was before that. It isn't shown: the page
    /// waits for its saves and asks once more. Nil: that failed, and the page stays as it is.
    private func latestEntry(_ app: AppState) async throws -> NodeDetail? {
        var dropped = false
        while true {
            let asked = changes
            let fetched: NodeDetail
            do {
                // Opened from another node: fetched before the page opened (NodePrefetch),
                // or still on its way after a slow answer (the same request, not a second).
                switch node == nil ? NodePrefetch.shared.take(nodeId) : nil {
                case .arrived(let detail)?: fetched = detail
                case .inFlight(let request)?: fetched = try await request.value
                case nil: fetched = try await app.api.nodeDetail(nodeId)
                }
            } catch _ where dropped {
                return nil
            }
            guard node != nil, changes != asked || checklistEdits.isSaving else { return fetched }
            dropped = true
            await checklistEdits.settled()
        }
    }

    /// Puts the server's answer on the page, which is no change made here.
    private func show(_ fetched: NodeDetail) {
        let own = changes
        node = fetched
        changes = own
    }

    private func refreshQuotesIfNeeded(force: Bool = false) {
        guard let app, let node else { return }
        let key = ContentSegmenter.quoteMarkerKey(node.content)
        guard !key.isEmpty else {
            quotes = .none
            quotesKey = ""
            return
        }
        guard force || key != quotesKey else { return }
        quotesKey = key
        Task {
            do {
                let resolved: ResolvedQuotes = try await app.api.get(APIPath.resolveQuotes(nodeId))
                quotes = QuoteData(loaded: true,
                                   quotes: resolved.hasQuotes ? resolved.quotes.values : [:],
                                   external: resolved.hasQuotes ? resolved.externalQuotes.values : [:])
            } catch {
                // As on the web: quotes just do not render (here: shown as inaccessible).
                quotes = QuoteData(loaded: true)
            }
        }
    }

    func updateExternalRead(_ itemId: Int, readAt: Date?) {
        guard let item = quotes.external[itemId] ?? nil else { return }
        var copy = item
        copy.readAt = readAt
        quotes.external[itemId] = copy
    }

    func updateExternalFeedback(_ itemId: Int, feedback: String?) {
        guard let item = quotes.external[itemId] ?? nil else { return }
        var copy = item
        copy.feedback = feedback
        copy.feedbackShared = false
        quotes.external[itemId] = copy
    }

    /// A gleaning pick's other verdict, on Loore's intro to it (#502).
    func updateExternalIntroVerdict(_ itemId: Int, verdict: String?) {
        guard let item = quotes.external[itemId] ?? nil else { return }
        var copy = item
        copy.introVerdict = verdict
        quotes.external[itemId] = copy
    }

    /// A gleaning pick saved to the references or taken back out (its bookmark).
    func updateExternalSaved(_ itemId: Int, saved: Bool) {
        guard let item = quotes.external[itemId] ?? nil else { return }
        var copy = item
        copy.saved = saved
        quotes.external[itemId] = copy
    }

    // MARK: Read reply picks (web NodeDetail `pickIds`, ReadReplyTail)

    /// A read reply's picks: its `{quote_ext:N}` markers, in order, once each.
    var readPickIds: [Int] {
        guard isReadReply, let content = node?.content else { return [] }
        var seen = Set<Int>()
        return JSRegex.allMatches(content, #"\{quote_ext:\d+\}"#)
            .compactMap { Int($0.filter(\.isNumber)) }
            .filter { seen.insert($0).inserted }
    }

    /// Every pick's quote has been looked up (`pid in externalQuotes`).
    var readPicksLoaded: Bool {
        quotes.loaded && readPickIds.allSatisfy { quotes.external.keys.contains($0) }
    }

    var readPicksUnread: Int {
        readPickIds.filter { id in (quotes.external[id] ?? nil).map { $0.readAt == nil } ?? false }.count
    }

    /// "Mark all as read" answered `{item_id: read_at}`.
    func readPicksMarkedAll(_ readAt: [Int: Date]) {
        for (id, date) in readAt {
            guard var item = quotes.external[id] ?? nil else { continue }
            item.readAt = date
            quotes.external[id] = item
        }
    }

    // MARK: Moving to another node

    /// Another node's page from this one: it opens once the node is in, with the
    /// spinner meanwhile, instead of a "Loading node..." page (NodePrefetch).
    func openThread(_ id: Int, awaitLLM: Int?) {
        guard let app else { return }
        NodePrefetch.shared.openThread(id, awaitLLM: awaitLLM, app: app)
    }

    /// The same, in place of this page (a failed reply, a deleted node).
    private func replaceWithThread(_ id: Int) {
        guard let app else { return }
        NodePrefetch.shared.open(id, app: app) { app.router.replaceTop(with: .thread(id: id, awaitLLM: nil)) }
    }

    // MARK: Awaited replies (`?awaitLlm=`)

    /// An entry that arrives with its reply pending goes on to the reply at once
    /// (#367); the reply's own page watches it.
    private func handleAwaitLLM() {
        guard !awaitHandled, let awaitLLM = initialAwaitLLM, let app else { return }
        awaitHandled = true
        if awaitLLM == nodeId {
            track(awaitLLM)
        } else {
            app.router.replaceLast(.thread(id: nodeId, awaitLLM: awaitLLM), with: .thread(id: nodeId, awaitLLM: nil))
            openThread(awaitLLM, awaitLLM: awaitLLM)
        }
    }

    /// Opening a pending reply directly resumes watching it.
    private func resumePendingIfNeeded() {
        guard llmTaskNodeId == nil, isLLMPending, node?.id == nodeId else {
            startStreamIfNeeded()
            return
        }
        track(nodeId)
    }

    private func track(_ id: Int) {
        llmTaskNodeId = id
        llmPollStatus = nil
        startPolling(id)
        startStreamIfNeeded()
    }

    // MARK: Polling and streaming (map D §5.4)

    private func startPolling(_ id: Int) {
        pollTask?.cancel()
        guard let app else { return }
        pollTask = Task { [weak self] in
            var batch = self?.isBatchWait ?? false
            while !Task.isCancelled {
                let options = Poller.Options(interval: batch ? 15 : 2, maxDuration: batch ? 25 * 3600 : 30 * 60)
                var switchedToBatch = false
                let outcome = await Poller.run(options: options,
                    fetch: { try await app.api.get(APIPath.llmStatus(id), poll: true, as: LLMStatus.self) },
                    isTerminal: { status in
                        if status.status?.isTerminal == true { return true }
                        if status.stage == "batch" && !batch { switchedToBatch = true; return true }
                        return false
                    },
                    onUpdate: { [weak self] status in self?.llmPollStatus = status.status })
                guard let self, !Task.isCancelled else { return }
                if case .finished(let status) = outcome {
                    if switchedToBatch && status.status?.isTerminal != true {
                        if id != self.nodeId {
                            // Hand the batch wait to the pending node itself.
                            self.llmTaskNodeId = nil
                            self.openThread(id, awaitLLM: nil)
                            return
                        }
                        batch = true
                        continue
                    }
                    self.finish(status, trackedId: id)
                }
                return
            }
        }
    }

    private func startStreamIfNeeded() {
        guard let app, let node, streamTask == nil else { return }
        let streaming = (node.nodeType == .llm || node.llmModel != nil) && (node.llmTaskStatus?.isInFlight ?? false)
            && !isBatchWait
        guard streaming else { return }
        streamText = node.streamingContent ?? ""
        let id = node.id
        streamTask = Task { [weak self] in
            let stream = app.sse.subscribe(path: APIPath.sseLLMStream(id))
            do {
                for try await message in stream {
                    guard let self, !Task.isCancelled else { return }
                    guard case .event(let event) = message else { continue }
                    switch LLMStreamEvent(event) {
                    case .snapshot(let text): self.streamText = text
                    case .delta(let text): self.streamText += text
                    case .done, .close, .error: return
                    default: break
                    }
                }
            } catch {
                // Polling stays the source of truth.
            }
        }
    }

    /// The screen went away (another node pushed over it, or popped). A pending
    /// reply on this screen is picked up again by the reload on return.
    func stop() {
        pollTask?.cancel()
        pollTask = nil
        streamTask?.cancel()
        streamTask = nil
        llmTaskNodeId = nil
        answerAIReplyDialog(false)
        approvals.stop()
    }

    /// Completion, failure or cancellation of the tracked reply (map D §5.5–5.6).
    /// A gleaning that finished while its page was open also has its render now
    /// (which day it read, how many tweets: the window line and the empty day's
    /// count), which the poll does not carry. Fetch the node once more and keep
    /// the answer only when it is completed (web NodeDetail, #435 rework).
    private func reloadFinishedGleaning() {
        guard let app else { return }
        Task { [weak self] in
            guard let self, let fresh = try? await self.latestEntry(app),
                  fresh.llmTaskStatus == .completed else { return }
            self.show(fresh)
            self.refreshQuotesIfNeeded()
        }
    }

    private func finish(_ data: LLMStatus, trackedId: Int) {
        guard let app else { return }
        switch data.status {
        case .completed?:
            let completedId = data.node?.id ?? trackedId
            if let cont = data.continuationNodeId {
                llmTaskNodeId = nil
                openThread(cont, awaitLLM: cont)
                return
            }
            if completedId == nodeId {
                node?.content = data.content ?? node?.content ?? ""
                node?.interrupted = data.interrupted
                if let meta = data.toolCallsMeta { node?.toolCallsMeta = meta }
                if let picks = data.feedPicksCount { node?.feedPicksCount = picks }
                node?.llmTaskStatus = .completed
                // How long the thread is now (#648): the notice or the limit shows
                // on the turn it is reached, not on the next page load.
                node?.threadLength = data.threadLength
                node?.threadLengthMessage = data.threadLengthMessage
                streamTask?.cancel()
                streamTask = nil
                refreshQuotesIfNeeded()
                if isReadReply { reloadFinishedGleaning() }
                // Its write tool calls were kept while it was written: ask now.
                Task { [approvals] in await approvals.refresh(autoOpen: true) }
            } else {
                openThread(completedId, awaitLLM: nil)
            }
            llmTaskNodeId = nil
        case .cancelled?:
            app.toasts.show(data.error ?? "Read cancelled", duration: 8)
            if trackedId == nodeId {
                if let content = data.content {
                    node?.content = content
                    node?.interrupted = data.interrupted
                }
                if let meta = data.toolCallsMeta { node?.toolCallsMeta = meta }
                // Why, under the text (ReadCancelledLine); owner only, like the toast.
                if let error = data.error { node?.llmTaskError = error }
                node?.llmTaskStatus = .cancelled
            }
            llmTaskNodeId = nil
        case .failed?:
            // A reply refused for the thread's length (#648) is not a failure to
            // toast: the entry's page, where this goes back to, shows the limit.
            if !ThreadLength.isRefusal(data.errorCode) {
                app.toasts.show(data.error ?? "Task failed", duration: 8)
            } else if trackedId == nodeId && isReadReply {
                // A Glean's refusal never counts as the thread's length (#717),
                // so that page shows no limit: the toast says why (#746).
                app.toasts.show(ThreadLength.message(data.error) ?? ThreadLength.limitText, duration: 8)
            }
            if trackedId == nodeId, let parent = parentAncestor, !parent.deleted {
                // Back to the entry: pop when we came from it, else replace this dead node.
                if case .thread(let prevId, _)? = app.router.previousRoute, prevId == parent.id {
                    app.router.pop()
                } else {
                    replaceWithThread(parent.id)
                }
            }
            llmTaskNodeId = nil
        default:
            llmTaskNodeId = nil
        }
    }

    // MARK: Requesting replies (map D §5.2, §5.7)

    /// `automatic`: the request auto-generate makes after an entry, which the
    /// server refuses under a node other people can read (409 `auto_generate_off`).
    /// LLM Response is the user's own request and does not say so.
    func requestLLM(for parentId: Int, ack: String? = nil, automatic: Bool = false) async throws -> Int {
        guard let app else { throw CancellationError() }
        let answer: LLMRequestResponse = try await app.api.post(
            APIPath.nodeLLM(parentId), json: .object(llmRequestBody(ack: ack, automatic: automatic)))
        return answer.nodeId
    }

    /// The same request in every thread. The model is the one picked on this
    /// page (`requestModel`, #791), else none: the server continues on the
    /// thread's model, and in someone else's shared thread on the requester's
    /// own (`resolve_chat_model`: no reply made for another person sets it). The
    /// reply is created private in every thread (Peter, 2026-11-12). `ack` (what
    /// the user agreed to before a reply in a shared thread) goes as `ai_reads_ack`.
    func llmRequestBody(ack: String? = nil, automatic: Bool = false) -> [String: JSONValue] {
        var body: [String: JSONValue] = ["source_mode": .string("textmode")]
        if let requestModel { body["model"] = .string(requestModel) }
        if automatic { body["auto_generate"] = .bool(true) }
        if let ack, !ack.isEmpty { body["ai_reads_ack"] = .string(ack) }
        return body
    }

    func handleLLMRequestError(_ error: Error) {
        guard let app else { return }
        // The thread is too long for another reply (#648): the form says so and
        // offers a new thread, instead of a toast.
        if let apiError = error as? APIError, apiError.isThreadTooLong {
            threadReachedLimit(message: apiError.body?.error)
            return
        }
        // The spend cap's banner and a shared node's refused automatic reply show
        // no toast (LLMRequestError, which Write New Entry uses too).
        if let message = LLMRequestError.toastMessage(error) {
            app.toasts.show(message, duration: 8)
        }
    }

    /// Fires a reply when auto-generate is on and the whole chain allows AI;
    /// otherwise turns auto-generate off with the web's toast. `entryPrivacy` is
    /// the new entry's: a public or circles entry gets no automatic reply,
    /// whatever the page it was written on, and neither does one the server
    /// refuses as shared (nil: no reply, nothing shown). Any other refusal is
    /// thrown, the thread's length (#648) included, as the web's
    /// `tryAutoGenerateFor`: the caller knows which page shows the limit.
    func tryAutoGenerate(for parentId: Int, chainAIUsages: [AIUsage?], autoGenerate: Binding<Bool>,
                         entryPrivacy: PrivacyLevel? = nil) async throws -> Int? {
        guard autoGenerateActive(autoGenerate.wrappedValue) else { return nil }
        if entryPrivacy.isSharedWithOthers { return nil }
        // The thread is already too long for another reply (#648): the entry is
        // written, no reply is asked for (the new entry's page says why).
        if atThreadLimit { return nil }
        guard chainAIUsages.allSatisfy({ $0?.allowsAI == true }) else {
            autoGenerate.wrappedValue = false
            app?.toasts.show("Turning off auto-generate. AI usage on some nodes is turned off.", duration: 8)
            return nil
        }
        // Under the user's own Only-me node in a shared thread the automatic
        // reply asks first too, when the thread's prompt reads their data.
        do {
            return try await requestConfirmedLLM(for: parentId, automatic: true)
        } catch let error as APIError where error.isAutoGenerateOff {
            return nil
        }
    }

    var chainAIUsages: [AIUsage?] {
        guard let node else { return [] }
        return [node.aiUsage] + node.ancestors.map(\.aiUsage)
    }

    /// After the inline form's send (web `handleInlineSuccess`). A long entry is saved
    /// as a chain of parts: the reply is asked under the last one (`tipId`), so it reads
    /// the whole entry, and the thread opens there.
    func inlineReplySent(_ result: NodeFormResult, autoGenerate: Binding<Bool>) async {
        guard app != nil, let newId = result.tipId ?? result.id else { return }
        do {
            let llmId = try await askForReply(to: newId, result, autoGenerate: autoGenerate)
            if let llmId {
                openThread(newId, awaitLLM: llmId)
            } else {
                openThread(newId, awaitLLM: nil)
            }
        } catch {
            openThread(newId, awaitLLM: nil)
            // This entry took the thread past the limit (#648): its page, opening
            // now, shows it. This page's own next reply would not include the entry.
            if (error as? APIError)?.isThreadTooLong == true { return }
            handleLLMRequestError(error)
        }
    }

    /// The same when more was written after Send (#1014): the reply is asked for, the page stays with
    /// the form.
    func inlineReplySavedMeanwhile(_ result: NodeFormResult, autoGenerate: Binding<Bool>) async {
        guard app != nil, let newId = result.tipId ?? result.id else { return }
        do {
            _ = try await askForReply(to: newId, result, autoGenerate: autoGenerate)
        } catch {
            if (error as? APIError)?.isThreadTooLong == true { return }
            handleLLMRequestError(error)
        }
    }

    private func askForReply(to entry: Int, _ result: NodeFormResult, autoGenerate: Binding<Bool>) async throws -> Int? {
        try await ReplyOnce.ask(result.sendKey, under: entry) {
            try await self.tryAutoGenerate(for: entry, chainAIUsages: self.chainAIUsages, autoGenerate: autoGenerate,
                                           entryPrivacy: result.privacy)
        }
    }

    /// A reply typed under a read reply is a Text-mode message (#323).
    func submitReadReply(_ submission: NodeFormSubmission, autoGenerate: Bool) async throws -> NodeFormResult {
        guard let app else { throw CancellationError() }
        let auto = autoGenerateActive(autoGenerate) && !submission.privacy.isSharedWithOthers
        if let sid = submission.streamingSessionId {
            // The form's settings as they are now; with AI usage None the recording is a
            // plain note, as a typed one is below.
            var body: [String: JSONValue] = [
                "content": .string(submission.content), "privacy_level": .string(submission.privacy.rawString),
                "ai_usage": .string(submission.aiUsage.rawString), "parent_id": .int(nodeId),
                "send_key": .optional(submission.sendKey), "form_key": .optional(submission.formKey),
                "revision": .optional(submission.revision),
            ]
            if submission.aiUsage != .off && !accountAIOff {
                body["agentic"] = .bool(true)
                body["auto_generate"] = .bool(auto)
                if let requestModel { body["model"] = .string(requestModel) }
            }
            let answer: SaveAsNodeResponse = try await app.api.post(APIPath.streamingSaveAsNode(sid), json: .object(body))
            return NodeFormResult(id: answer.id, userNodeId: answer.userNodeId, llmNodeId: answer.llmNodeId,
                                  spendCapped: answer.spendCapped,
                                  spendCapLiftsWithPayment: answer.spendCapLiftsWithPayment,
                                  spendCapLiftsOn: answer.spendCapLiftsOn,
                                  spendCapFreePeriodMessage: answer.freePeriodCapMessage, llmError: answer.llmError,
                                  subscriptionMessage: answer.subscriptionNotice,
                                  llmErrorCode: answer.llmErrorCode, audienceSet: answer.audienceSet)
        }
        // With the account at None a plain note too; it keeps the thread's
        // setting, for when the account allows AI again (Peter, 2026-12-14).
        if submission.aiUsage == .off || accountAIOff {
            let created: NodeCreateResponse = try await app.api.post(APIPath.nodes, json: .object([
                "content": .string(submission.content), "parent_id": .int(nodeId),
                "privacy_level": .string(submission.privacy.rawString), "ai_usage": .string(submission.aiUsage.rawString),
                "send_key": .optional(submission.sendKey),
            ]))
            return NodeFormResult(id: created.id, audienceSet: created.audienceSet ?? false)
        }
        var body: [String: JSONValue] = [
            "content": .string(submission.content), "privacy_level": .string(submission.privacy.rawString),
            "ai_usage": .string(submission.aiUsage.rawString), "auto_generate": .bool(auto),
            "send_key": .optional(submission.sendKey),
        ]
        if let requestModel { body["model"] = .string(requestModel) }
        let answer: TextmodeStartResponse = try await app.api.post(APIPath.textmodeFromNode(nodeId), json: .object(body))
        return NodeFormResult(id: answer.userNodeId, userNodeId: answer.userNodeId, llmNodeId: answer.llmNodeId,
                              promptNodeId: answer.promptNodeId, spendCapped: answer.spendCapped,
                                  spendCapLiftsWithPayment: answer.spendCapLiftsWithPayment,
                                  spendCapLiftsOn: answer.spendCapLiftsOn,
                                  spendCapFreePeriodMessage: answer.freePeriodCapMessage, llmError: answer.llmError,
                              subscriptionMessage: answer.subscriptionNotice,
                              llmErrorCode: answer.llmErrorCode, audienceSet: answer.audienceSet)
    }

    func readReplySent(_ result: NodeFormResult) {
        guard let userId = result.userNodeId ?? result.id else { return }
        openThread(userId, awaitLLM: result.llmNodeId)
    }

    // MARK: Glean (#435, #475; the Community Archive read, map D §5.9)

    static let gleanAgainTitle = "Another pass over today's tweets, against everything in this thread so far — your marks on the earlier picks included."
    static let gleanTitle = "Loore reads today's Community Archive tweets and shows you those relevant for this thread."
    static let gleanMenuLabel = "Glean for this reflection"
    static let gleaningsTitle = "Today's gleanings"

    /// The label stays "Glean" after the first gleaning; the hint says what the
    /// next press does. With several sources (NEWS_GLEAN_V1) it names the source.
    var readLabel: String { GleanSources.label(sources: gleanSources, key: groupSource) }
    var readTitle: String {
        guard let source = groupSource, source != GleanSources.people else {
            return readReplyAbove ? Self.gleanAgainTitle : Self.gleanTitle
        }
        return GleanSources.titles[source] ?? Self.gleanTitle
    }

    /// The rollout gate and the user's own switch (`glean_enabled`); with Glean's
    /// sources, at least one enabled source.
    var gleanEnabled: Bool { app?.capabilities.gleanEnabled ?? false }
    /// The thread was started from the Glean card.
    var gleanThread: Bool { node?.gleanThread ?? false }

    // MARK: Glean's sources (NEWS_GLEAN_V1, web NodeDetail + GleanSourceGroup)

    /// The sources the Glean menus offer: People alone outside the experiment.
    var gleanSources: [GleanSourceRow] { app?.capabilities.gleanSources ?? [] }
    private var gleanKeys: [String] { gleanSources.map(\.key) }

    /// The user's own source: the one chosen on this page, else the one
    /// remembered for them. "Glean for this reflection" gleans it.
    var userSource: String? {
        if let pickedSource, gleanKeys.contains(pickedSource) { return pickedSource }
        return app?.capabilities.gleanSource
    }

    /// The node's own source: a glean's reply names it (`glean_source`), a glean's
    /// entry by its prompt.
    var nodeSource: String? {
        guard let node else { return nil }
        if let source = node.gleanSource { return source }
        guard node.systemPrompt.isSystemPrompt, let key = node.systemPrompt.promptKey else { return nil }
        return GleanSources.sourceOfPromptKey[key]
    }

    /// What Glean in the action row gleans: one chosen in its list here, else this
    /// node's own when it is a glean's reply or entry ("Glean again" repeats it),
    /// else the user's.
    var groupSource: String? {
        if let pickedSource, gleanKeys.contains(pickedSource) { return pickedSource }
        if let nodeSource, gleanKeys.contains(nodeSource) { return nodeSource }
        return userSource
    }

    /// A source chosen beside Glean or in the ⋯ menu: Glean here gleans it, and it
    /// is remembered for the user (the home card and the next threads show it too).
    func chooseGleanSource(_ key: String) {
        guard let app, gleanKeys.contains(key) else { return }
        pickedSource = key
        app.setGleanSource(key)
    }

    /// A row of the list beside Glean. The row already checked changes nothing
    /// (web `GleanSourceGroup.choose`): under an older People gleaning, whose
    /// Glean reads People, tapping People to close the list must not make People
    /// the user's source.
    func gleanSourceListChose(_ key: String) {
        guard key != groupSource else { return }
        chooseGleanSource(key)
    }

    /// The Glean entry: the prompt a glean attaches (shown as "Glean"), while its
    /// source is one the user has. With the experiment off a news entry is an
    /// ordinary prompt, as before.
    var isGleanEntry: Bool {
        guard let node, node.systemPrompt.isSystemPrompt,
              let source = GleanSources.sourceOfPromptKey[node.systemPrompt.promptKey ?? ""] else { return false }
        return gleanKeys.contains(source)
    }

    /// The Glean button (and its model picker) in the action row, for its owner,
    /// whenever they could act (web `readActions`): every turn of a Glean-card
    /// thread, and the Glean entry in any thread (Peter, 2026-10-09: it is Glean's
    /// own entry, and where a failed gleaning is tried again). No other system
    /// prompt: there is no reflection to glean from.
    func readActions(craftMode: Bool) -> Bool {
        guard let node else { return false }
        return isOwner && gleanEnabled && (gleanThread || isGleanEntry) && node.aiUsage != .off
            && !accountAIOff && !isLLMPending && (!node.systemPrompt.isSystemPrompt || isGleanEntry)
            && !atThreadLimit  // a glean reads the thread too (#648)
    }

    /// A gleaning that failed (#435): the page says so instead of its placeholder.
    var gleaningFailed: Bool { isReadReply && node?.llmTaskStatus == .failed }

    /// "Glean for this reflection" in an entry's ⋯ menu (web `gleanFromMenu`): in
    /// any thread NOT started from the Glean card, on the user's own entries, at
    /// any time. Not on a system prompt, a reply still being written, or a node
    /// whose AI usage is None.
    static func offersGleanInMenu(gleanEnabled: Bool, gleanThread: Bool, owned: Bool, deleted: Bool,
                                  isSystemPrompt: Bool, aiUsage: AIUsage?, pending: Bool) -> Bool {
        gleanEnabled && !gleanThread && owned && !deleted && !isSystemPrompt && aiUsage != .off && !pending
    }

    func offersGleanInMenu(owned: Bool, deleted: Bool, isSystemPrompt: Bool, aiUsage: AIUsage?,
                           pending: Bool = false) -> Bool {
        Self.offersGleanInMenu(gleanEnabled: gleanEnabled, gleanThread: gleanThread, owned: owned,
                               deleted: deleted, isSystemPrompt: isSystemPrompt, aiUsage: aiUsage, pending: pending)
            && !accountAIOff
    }

    /// Where a glean asked for on this page's node starts (#435 review): a
    /// failed reply is never read, so a glean on one (the Glean button or its
    /// ⋯ entry) starts from its parent. The server applies the same rule.
    var gleanTarget: Int {
        if let node, node.isLLM, node.llmTaskStatus == .failed,
           let parent = parentAncestor, !parent.deleted {
            return parent.id
        }
        return nodeId
    }

    /// The action row's Glean: on the model picked beside it (none unpicked: the
    /// server's default), from `gleanTarget`, of the source it names.
    func gleanHere() {
        glean(under: gleanTarget, model: gleanRequestModel, source: groupSource)
    }

    /// "Glean for this reflection" in an entry's ⋯ menu: the user's own source,
    /// on the server's default model. With several sources the menu names one
    /// (`source`): it is gleaned and becomes the user's choice, as one chosen in
    /// the list beside Glean does.
    func gleanFromMenu(under targetId: Int, source: String? = nil) {
        if let source, source != userSource { chooseGleanSource(source) }
        glean(under: targetId, source: source ?? userSource)
    }

    /// `POST /api/read/from-node/<id>` (billed, a live call): a glean under the
    /// node; the click is the request, so auto-generate does not apply. The menu
    /// entry sends no model: the server's default, a read model of the user's own
    /// provider. Lands on the pending gleaning, which its page watches. `source`
    /// (NEWS_GLEAN_V1) picks the route: People (the tweets, as above), News
    /// (`/api/read/news/from-node/<id>`) or World risks (`…/world-risks/…`).
    func glean(under targetId: Int, model: String? = nil, source: String? = nil) {
        guard let app, !readLoading, !NodePrefetch.shared.isPending else { return }
        readLoading = true
        pageError = nil
        Task {
            do {
                let answer: GleanStartResponse = try await app.api.post(GleanSources.path(source, nodeId: targetId),
                                                                        json: GleanRequest.body(model: model))
                readLoading = false
                if let id = answer.openId { openThread(id, awaitLLM: nil) }
            } catch {
                readLoading = false
                if SpendCap.isSpendCapError(error) { return }
                app.toasts.show((error as? APIError)?.userMessage(fallback: "Could not start the glean.")
                                ?? "Could not start the glean.", duration: 6)
            }
        }
    }

    // MARK: The gleaning's head (web NodeDetail, #435)

    var gleaningDone: Bool { isReadReply && node?.llmTaskStatus == .completed }

    /// A finished gleaning with no picks: an empty day. Old replies that kept their
    /// picks in rows only (FeedPicks) are not empty.
    var gleaningEmpty: Bool {
        gleaningDone && node?.readWindow != nil && readPickIds.isEmpty && (node?.feedPicksCount ?? 0) <= 0
    }

    /// "N tweets from today, chosen for what you said." once the picks are in; a
    /// news or World risks gleaning names its articles or items (NEWS_GLEAN_V1).
    var gleaningsSubline: String? {
        guard gleaningDone else { return nil }
        return Self.gleaningsSubline(picks: readPickIds.count,
                                     noun: GleanSources.pickNoun(source: node?.gleanSource))
    }

    static func gleaningsSubline(picks: Int, noun: String = "tweet") -> String? {
        guard picks > 0 else { return nil }
        return "\(picks) \(picks == 1 ? noun : noun + "s") from today, chosen for what you said."
    }

    /// The empty day's small line, from the reply's `read_window.tweets`.
    static func emptyDayDetail(tweetsRead: Int) -> String {
        tweetsRead > 0 ? "Loore read all \(jsLocaleNumber(tweetsRead)) of today's tweets in the archive."
            : "The archive had no new tweets today."
    }

    // MARK: Voice hand-off

    func startVoice() {
        guard let app, !voiceLoading else { return }
        // Before the request, which would have a reply written for this entry.
        if app.returnToRecording() { return }
        voiceLoading = true
        pageError = nil
        Task {
            do {
                // No model: Voice continues on the thread's model (#784); the LLM
                // Response picker's choice is for LLM Response.
                let answer: VoiceFromNodeResponse = try await app.api.post(APIPath.voiceFromNode(nodeId),
                                                                           json: .object([:]))
                // A thread started from the Glean card keeps its Glean button on the
                // Voice screen too (#435). A gleaning answers "ready": nothing plays.
                let glean = gleanThread && gleanEnabled
                if answer.mode == "processing" {
                    app.open(.voice(parentId: answer.parentId, resumeLLMId: answer.llmNodeId, glean: glean))
                } else {
                    app.open(.voice(parentId: answer.parentId, resumeLLMId: nil, glean: glean))
                }
                voiceLoading = false
            } catch {
                voiceLoading = false
                if SpendCap.isSpendCapError(error) { return }
                if VoiceAIBlock.from(error, fallback: .thread) != nil {
                    // AI usage is `none` in this thread: the Voice screen says why
                    // and where to change it (web: navigate to /voice?parent=<id>).
                    app.open(.voice(parentId: nodeId, resumeLLMId: nil))
                    return
                }
                if let apiError = error as? APIError, apiError.status == 410 {
                    // Deleted after the page opened (#480): a toast, as for LLM Response,
                    // so the thread stays on screen instead of an error page.
                    app.toasts.show(apiError.userMessage(fallback: "This node has been deleted."), duration: 8)
                    return
                }
                pageError = (error as? APIError)?.userMessage(fallback: "Error starting voice session.")
                    ?? "Error starting voice session."
            }
        }
    }

    // MARK: Pin

    var canPin: Bool { isOwner && node?.privacyLevel != .private }

    var pinTitle: String {
        if !isOwner { return "Only the owner can pin" }
        if node?.privacyLevel == .private { return "Cannot pin a private node" }
        return node?.pinnedAt != nil ? "Unpin from your public page" : "Pin to the top of your public page"
    }

    /// The speaker generated new audio for the focal node (web `onTtsGenerated`):
    /// a later edit of its text then asks whether to regenerate the audio.
    func ttsGenerated() {
        node?.hasTTS = true
    }

    func togglePin() {
        guard let app, let node, !pinLoading, canPin else { return }
        pinLoading = true
        Task {
            defer { pinLoading = false }
            do {
                if node.pinnedAt != nil {
                    _ = try await app.api.delete(APIPath.pin(nodeId), as: EmptyResponse.self)
                    self.node?.pinnedAt = nil
                } else {
                    let answer: PinResponse = try await app.api.post(APIPath.pin(nodeId))
                    self.node?.pinnedAt = answer.pinnedAt ?? Date()
                }
            } catch {
                // The web replaces the page with the error (a quirk kept for parity).
                pageError = (error as? APIError)?.userMessage(fallback: "Error toggling pin.") ?? "Error toggling pin."
            }
        }
    }

    // MARK: Checklists and proposal edits on the focal node

    /// What the screen says when a tick or "+" was refused because the entry
    /// changed elsewhere (#795). The thread loads again when it is opened again.
    static let newerEntryMessage =
        "There's a newer version of this entry, so your change wasn't saved. Go back and open it again before continuing."

    /// Ticks and the row "+" in the focal entry: shown at once, saved one after
    /// the other, each only over the text the screen shows (#795). The proposal card under the
    /// entry saves the same text and uses it too.
    @ObservationIgnored let checklistEdits = ContentEditQueue()

    func applyContentEdit(_ edit: @escaping (String) -> String, failure: @escaping (String) -> String) {
        guard let app else { return }
        let id = nodeId
        checklistEdits.apply(edit, to: ContentEditQueue.Target(
            onScreen: { [weak self] in self?.node.map(\.content) },
            show: { [weak self] in self?.node?.content = $0 },
            save: { content, base in
                let _: NodeUpdateResponse = try await app.api.put(APIPath.node(id), json: .object([
                    "content": .string(content),
                    "base_content": .string(base),
                ]))
            },
            notify: { [weak app] in app?.toasts.show($0, duration: 8) },
            newerMessage: Self.newerEntryMessage
        ), failure: failure)
    }

    /// A tick on the line `line` names: which of the lines with that text was
    /// tapped, so equal lines are not ticked together (`MarkdownEdits.LineRef`).
    func toggleCheckbox(_ line: MarkdownEdits.LineRef, checked: Bool) {
        guard let content = node?.content, !content.isEmpty else { return }
        applyContentEdit({ MarkdownEdits.toggleCheckbox($0, line, currentChecked: checked) }) {
            "Couldn't save change — reverted (\($0))"
        }
    }

    func insertTask(after line: MarkdownEdits.LineRef, _ newText: String) {
        guard node?.content != nil else { return }
        applyContentEdit({
            MarkdownEdits.insertItemAfter($0, afterItemText: line.key, newText: newText,
                                          occurrence: line.occurrence, count: line.count)
        }) {
            "Couldn't add task — reverted (\($0))"
        }
    }

    /// The proposal card changed the content (tick / "+"), already saved or reverted by it.
    func setContent(_ content: String) {
        node?.content = content
    }

    func updateToolMeta(_ name: String, _ updates: [String: JSONValue]) {
        guard var meta = node?.toolCallsMeta else { return }
        for i in meta.indices where meta[i].name == name {
            meta[i].raw.merge(updates) { _, new in new }
        }
        node?.toolCallsMeta = meta
    }

    // MARK: Kebab targets

    func target(focal node: NodeDetail) -> NodeTarget {
        NodeTarget(id: node.id, content: node.content, privacy: node.privacyLevel, aiUsage: node.aiUsage,
                   childCount: node.childCount, hasChildren: node.childCount > 0 || !node.children.isEmpty,
                   hasTTS: node.hasTTS, hasPromptArtifact: node.systemPrompt.contextArtifacts?.prompt != nil,
                   isAIReply: node.nodeType == .llm, trainRefused: node.trainRefused,
                   replyAIUsage: node.replyAIUsage)
    }

    func target(_ n: AncestorNode) -> NodeTarget {
        NodeTarget(id: n.id, content: n.content ?? "", privacy: n.privacyLevel, aiUsage: n.aiUsage,
                   childCount: n.childCount, hasChildren: n.childCount > 0, hasTTS: false,
                   hasPromptArtifact: n.systemPrompt.contextArtifacts?.prompt != nil, isAIReply: n.nodeType == .llm,
                   trainRefused: n.trainRefused)
    }

    func target(_ n: TreeNode) -> NodeTarget {
        NodeTarget(id: n.id, content: n.content ?? "", privacy: n.privacyLevel, aiUsage: n.aiUsage,
                   childCount: n.childCount, hasChildren: n.childCount > 0 || !n.children.isEmpty, hasTTS: n.hasTTS,
                   hasPromptArtifact: n.systemPrompt.contextArtifacts?.prompt != nil, isAIReply: n.nodeType == .llm,
                   trainRefused: n.trainRefused)
    }

    func beginEdit(_ target: NodeTarget) {
        editTarget = target
        replyTarget = nil
        deleteTarget = nil
        if target.hasPromptArtifact {
            showPromptEditConfirm = true
        } else {
            showEditForm = true
        }
    }

    func beginReply(_ target: NodeTarget) {
        replyTarget = target
        editTarget = nil
        deleteTarget = nil
    }

    func beginDelete(_ target: NodeTarget) {
        deleteTarget = target
        replyTarget = nil
        editTarget = nil
    }

    // MARK: Edit (map D §4.7)

    func editSaved(_ result: NodeFormResult, autoGenerate: Binding<Bool>) async {
        guard let node else { return }
        let wasFocal = editTarget?.id == node.id
        changes += 1
        showEditForm = false
        editTarget = nil
        await showEdit(result, wasFocal: wasFocal)
        guard wasFocal, let updated = self.node, !(updated.nodeType == .llm || updated.llmModel != nil) else { return }
        do {
            if let llmId = try await tryAutoGenerate(for: updated.id, chainAIUsages: chainAIUsages,
                                                     autoGenerate: autoGenerate, entryPrivacy: updated.privacyLevel) {
                openThread(llmId, awaitLLM: llmId)
            }
        } catch {
            // The edit is saved. An edit that made the thread too long for a reply
            // (#648) switches this page's form to the limit now (#747), as the web
            // does; the PUT's answer does not carry the thread's length.
            handleLLMRequestError(error)
        }
    }

    /// The same when more was written after Send (#1014): the page shows the edit under the form,
    /// which stays open, and asks for no reply.
    func editSavedMeanwhile(_ result: NodeFormResult) async {
        await showEdit(result, wasFocal: editTarget?.id == node?.id)
    }

    /// The page shows an edit that was saved.
    private func showEdit(_ result: NodeFormResult, wasFocal: Bool) async {
        guard let app, let node else { return }
        if result.descendantsUpdated > 0 {
            let n = result.descendantsUpdated
            app.toasts.show("Applied to \(n) repl\(n == 1 ? "y" : "ies") too")
        }
        if let kept = PrivacySelectorView.keptFromTrainRepliesNote(result.keptFromTrain,
                                                                    reason: result.keptFromTrainMessage) {
            app.toasts.show(kept)
        }
        if !wasFocal {
            await reload()
            return
        }
        if result.descendantsUpdated > 0 {
            await load()
        } else if let edited = result.editedNode {
            self.node?.content = edited.content
            self.node?.rawContent = edited.rawContent
            self.node?.interrupted = edited.interrupted
            self.node?.privacyLevel = edited.privacyLevel
            // What a reply starts with changes with it. Where the answer doesn't name that, the
            // reply form takes the new AI usage and asks.
            if edited.replyAIUsage != nil || edited.aiUsage != node.aiUsage { self.node?.replyAIUsage = edited.replyAIUsage }
            self.node?.aiUsage = edited.aiUsage
            self.node?.updatedAt = edited.updatedAt
            self.node?.pinnedAt = edited.pinnedAt
            self.node?.hasTTS = edited.hasTTS
            self.node?.permalink = edited.permalink
            self.node?.systemPrompt = edited.systemPrompt
        }
        refreshQuotesIfNeeded()
    }

    // MARK: Delete (map D §4.8)

    /// The dialog stays up while the orphaned-prompt check runs, so the
    /// follow-up replaces it in place (one presenter for both).
    func confirmDelete(withDescendants: Bool) {
        guard let app, let target = deleteTarget, !deleteChecking else { return }
        guard threadRootIsSystemPrompt, target.id != threadRootId else {
            deleteTarget = nil
            performDelete(target.id, withDescendants: withDescendants, includePrompt: false)
            return
        }
        deleteChecking = true
        Task {
            let impact: DeleteImpactResponse? = try? await app.api.get(APIPath.deleteImpact(target.id), query: [
                URLQueryItem(name: "delete_descendants", value: withDescendants ? "true" : "false"),
            ])
            deleteChecking = false
            if impact?.orphanedSystemPromptId != nil {
                pendingPromptDelete = (target.id, withDescendants)
                showPromptDeleteDialog = true
                deleteTarget = nil
            } else {
                deleteTarget = nil
                performDelete(target.id, withDescendants: withDescendants, includePrompt: false)
            }
        }
    }

    func confirmPromptDelete(includePrompt: Bool) {
        showPromptDeleteDialog = false
        guard let pending = pendingPromptDelete else { return }
        pendingPromptDelete = nil
        performDelete(pending.targetId, withDescendants: pending.withDescendants, includePrompt: includePrompt)
    }

    // MARK: Leaving a shared thread (Peter, 2026-11-23)

    /// "Leave" on the banner: asks the server what leaving would close (the
    /// circles through which the user reads this entry, and their name on it),
    /// then opens the dialog with those numbers. Nothing changes yet.
    func beginLeave() async {
        guard let app, let audience, !audience.isAuthor, !leaving else { return }
        do {
            leavePlan = try await app.api.post(APIPath.circlesLeavePreview,
                                               json: .object(["entry_id": .int(audience.entryId)]),
                                               as: CircleLeavePlan.self)
        } catch {
            app.toasts.show((error as? APIError)?.userMessage(fallback: CirclesWording.leaveFailed)
                            ?? CirclesWording.leaveFailed, duration: 8)
        }
    }

    /// The dialog's "Leave": the user is out of the thread's audience, which is
    /// now closed to them, so the screen goes to Shared with you (back to it
    /// when the thread was opened from there).
    func confirmLeave() async {
        guard let app, let audience, !leaving else { return }
        leaving = true
        defer { leaving = false }
        do {
            _ = try await app.api.post(APIPath.circlesLeave,
                                       json: .object(["entry_id": .int(audience.entryId)]),
                                       as: CircleLeavePlan.self)
            leavePlan = nil
            if app.router.previousRoute == .sharedWithYou {
                app.router.pop()
            } else {
                app.router.popToRoot()
                app.open(.sharedWithYou)
            }
        } catch {
            leavePlan = nil
            app.toasts.show((error as? APIError)?.userMessage(fallback: CirclesWording.leaveFailed)
                            ?? CirclesWording.leaveFailed, duration: 8)
        }
    }

    /// The switch in the banner of a thread of two: whether Home has a line for
    /// the user when the other person writes there. False when it did not work.
    func setTells(_ on: Bool) async -> Bool {
        guard let app, let audience else { return false }
        do {
            let answer = try await app.api.put(APIPath.circlesTells(audience.entryId), json: .object(["on": .bool(on)]),
                                               as: ThreadTellsAnswer.self)
            node?.audience?.tells = answer.tells
            return true
        } catch {
            return false
        }
    }

    private func performDelete(_ targetId: Int, withDescendants: Bool, includePrompt: Bool) {
        guard let app, let node else { return }
        let wasFocal = targetId == node.id
        Task {
            do {
                let answer: NodeDeleteResponse = try await app.api.delete(APIPath.node(targetId), query: [
                    URLQueryItem(name: "delete_descendants", value: withDescendants ? "true" : "false"),
                    URLQueryItem(name: "delete_orphaned_prompt", value: includePrompt ? "true" : "false"),
                ])
                changes += 1
                let n = answer.scheduled ?? 1
                app.toasts.show("Deleted \(n) node\(n == 1 ? "" : "s")")
                app.signals.post(.logChanged)
                @MainActor func leaveThread(isPublic: Bool) {
                    if isPublic && (app.user?.shareV1Enabled ?? false) {
                        app.router.popToRoot()
                        app.open(.commons)
                    } else {
                        app.router.popToRoot()
                        app.open(.log)
                    }
                }
                if answer.orphanedPromptDeleted != nil && answer.orphanedPromptDeleted != 0 {
                    leaveThread(isPublic: threadRootIsPublic)
                    return
                }
                let ancestorIdx = !wasFocal && withDescendants ? node.ancestors.firstIndex { $0.id == targetId } : nil
                if !wasFocal && ancestorIdx == nil {
                    await reload()
                    return
                }
                let upper = ancestorIdx ?? node.ancestors.count
                if let alive = node.ancestors.prefix(upper).last(where: { !$0.deleted }) {
                    replaceWithThread(alive.id)
                    return
                }
                leaveThread(isPublic: node.privacyLevel == .public)
            } catch {
                pageError = "Error deleting node."
            }
        }
    }
}
