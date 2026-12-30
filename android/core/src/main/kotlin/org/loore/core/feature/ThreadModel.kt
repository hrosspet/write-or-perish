package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.contentOrNull
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.isSpendCap
import org.loore.core.markdown.MarkdownEdits
import org.loore.core.model.AIUsage
import org.loore.core.model.AccountAI
import org.loore.core.model.AncestorNode
import org.loore.core.model.ChildRow
import org.loore.core.model.DeleteImpactResponse
import org.loore.core.model.LLMRequestError
import org.loore.core.model.LLMRequestResponse
import org.loore.core.model.LLMStatus
import org.loore.core.model.NodeDeleteResponse
import org.loore.core.model.NodeDetail
import org.loore.core.model.NodeType
import org.loore.core.model.NodeUpdateResponse
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.SharedThread
import org.loore.core.model.TaskStatus
import org.loore.core.model.ThreadLength
import org.loore.core.model.TreeNode
import org.loore.core.model.isAutoGenerateOff
import org.loore.core.model.isSharedWithOthers
import org.loore.core.model.isThreadTooLong
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.net.LLMStreamEvent
import org.loore.core.net.Poller
import org.loore.core.net.SseClient
import org.loore.core.net.SseMessage
import org.loore.core.state.AppState
import org.loore.core.state.PrefKey
import org.loore.core.text.JsText
import java.time.Instant

/** The nodes whose LLM Response request is on its way, kept per sign-in session. */
class LLMRequestsInFlight {
    private val _ids = MutableStateFlow<Set<Int>>(emptySet())
    val ids: StateFlow<Set<Int>> = _ids.asStateFlow()

    /** False when a request for [nodeId] is already on its way. */
    fun begin(nodeId: Int): Boolean {
        var started = false
        _ids.update { if (nodeId in it) it else it + nodeId.also { started = true } }
        return started
    }

    fun end(nodeId: Int) = _ids.update { it - nodeId }

    /**
     * Other paid or state-changing starts, by name ("glean/<node>", "export",
     * a proposal's accept buttons, a share's publish): one at a time across
     * the session, also when the page is opened again (review 3, finding 4).
     */
    private val _keys = MutableStateFlow<Set<String>>(emptySet())
    val keys: StateFlow<Set<String>> = _keys.asStateFlow()

    /** False when [key] is already on its way. */
    fun begin(key: String): Boolean {
        var started = false
        _keys.update { if (key in it) it else it + key.also { started = true } }
        return started
    }

    fun end(key: String) = _keys.update { it - key }
}

/** A node the kebab actions act on (focal, ancestor or reply). */
data class NodeTarget(
    val id: Int,
    val content: String,
    val privacy: PrivacyLevel?,
    val aiUsage: AIUsage?,
    val childCount: Int,
    val hasChildren: Boolean,
    val hasTTS: Boolean,
    val hasPromptArtifact: Boolean,
    /** Fetched through the X API: the editor offers no Train (#689). */
    val trainRefused: Boolean = false,
)

/**
 * One thread page (port of `ThreadModel.swift`, the web's `NodeDetail`):
 * loading (the NodePrefetch hand-off, else `GET /api/nodes/<id>`), the
 * owner's actions (reply, edit, delete, pin, checklists), AI replies
 * (LLM Response, the automatic reply after an entry, watching a pending
 * reply by polling `llm-status` and its stream) and long and shared threads.
 * Each page on a stack has its own model, as the web remounts per node.
 * Glean, Voice mode, quotes and tool approvals come in later pieces.
 */
class ThreadModel(
    val nodeId: Int,
    private val initialAwaitLLM: Int?,
    private val app: AppState,
    private val prefetch: NodePrefetch?,
    private val scope: CoroutineScope,
    private val sse: SseClient = SseClient(app.api),
    /** LLM Response requests on their way, by node, shared by the session's pages (review B6). */
    private val inFlight: LLMRequestsInFlight = LLMRequestsInFlight(),
) {
    /** The nodes whose LLM Response request is on its way (a page opened again sees it too). */
    val llmRequestsInFlight: StateFlow<Set<Int>> get() = inFlight.ids

    data class PromptDelete(val targetId: Int, val withDescendants: Boolean)

    data class State(
        val loading: Boolean = true,
        val node: NodeDetail? = null,
        val rows: List<ChildRow> = emptyList(),
        /** Replaces the page, as on the web. */
        val pageError: String? = null,
        val llmTaskNodeId: Int? = null,
        val llmRequesting: Boolean = false,
        val llmPollStatus: TaskStatus? = null,
        val streamText: String = "",
        /** The model the LLM Response picker shows. */
        val selectedModel: String? = null,
        /** The model the person picked in that picker on this page. */
        val pickedModel: String? = null,
        val pinLoading: Boolean = false,
        /** The server's text from a refused reply request, shown in the form's limit state. */
        val threadLimitMessage: String? = null,
        val replyTarget: NodeTarget? = null,
        val editTarget: NodeTarget? = null,
        val deleteTarget: NodeTarget? = null,
        val showPromptEditConfirm: Boolean = false,
        val showEditForm: Boolean = false,
        val pendingPromptDelete: PromptDelete? = null,
        val deleteChecking: Boolean = false,
        /** The quotes the focal content names (`resolve-quotes`). */
        val quotes: org.loore.core.model.QuoteData = org.loore.core.model.QuoteData(),
    )

    private val _state = MutableStateFlow(State(selectedModel = app.user.value?.preferredModel))
    val state: StateFlow<State> = _state.asStateFlow()

    /** `loore_auto_generate` (default on); shared threads force it off without changing it. */
    private val _autoGenerate = MutableStateFlow(app.prefs.bool(PrefKey.AUTO_GENERATE) ?: true)
    val autoGenerate: StateFlow<Boolean> = _autoGenerate.asStateFlow()

    fun setAutoGenerate(on: Boolean) {
        _autoGenerate.value = on
        app.prefs.setBool(PrefKey.AUTO_GENERATE, on)
    }

    /**
     * Raised by everything this page changes or saves in its thread: an edit, a tick, a pin, a
     * deleted reply, a decision, a finished reply. See [latestEntry].
     */
    private var changes = 0

    /** Write tool calls waiting for the person's approval in this thread (2026-11-12). */
    val approvals = ToolApprovalsModel(app.api, nodeId, scope).also { model ->
        model.onApproved = { item ->
            // What the call wrote shows where it lives.
            if (item.isArtifactWrite) app.signals.postArtifactsChanged()
            if (item.tool == "apply_todo_changes") app.signals.postTodoChanged()
        }
        model.onPendingChanged = {
            changes++
            // A Voice conversation in this thread may be waiting for this decision
            // (its Record, the lock screen's too, comes back when nothing waits).
            app.signals.postApprovalsDecided()
        }
        // The reply's Actions taken (and what it changed) are new.
        model.onGroupDone = { scope.launch { reload() } }
    }

    /** The approval dialog opens by itself on the page's first load only. */
    private var firstLoadDone = false
    private var started = false
    private var awaitHandled = false
    private var loadJob: Job? = null
    private var pollJob: Job? = null
    private var streamJob: Job? = null
    private val checklistEdits = ContentEditQueue(scope)

    val node: NodeDetail? get() = _state.value.node

    private fun setNode(node: NodeDetail) {
        _state.update { it.copy(node = node, rows = ChildRow.flatten(node.children, node.privacyLevel)) }
    }

    private fun patchNode(change: (NodeDetail) -> NodeDetail) {
        val current = _state.value.node ?: return
        changes++
        setNode(change(current))
    }

    // Derived

    private val me: Int? get() = app.user.value?.id

    val isOwner: Boolean
        get() {
            val node = node ?: return false
            val me = me ?: return false
            return node.user?.id == me || (node.nodeType == NodeType.LLM && node.parentUserId == me)
        }

    fun ownedByMe(userId: Int?, parentUserId: Int?, nodeType: NodeType): Boolean {
        val me = me ?: return false
        return userId == me || (nodeType == NodeType.LLM && parentUserId == me)
    }

    val isLLMNode: Boolean get() = node?.let { it.isLLM || it.llmModel != null } ?: false

    val isLLMPending: Boolean get() = isLLMNode && node?.llmTaskStatus?.isInFlight == true

    /** A read waiting in a provider batch (`_batch` submitted/cancelling). */
    val isBatchWait: Boolean
        get() = node?.toolCallsMeta?.any { it.name == "_batch" && it.status in setOf("submitted", "cancelling") } ?: false

    val isPublicThread: Boolean get() = node?.privacyLevel == PrivacyLevel.PUBLIC

    /** Others can read the node a reply here answers: Loore never replies by itself (2026-11-12). */
    val isSharedThread: Boolean get() = node?.privacyLevel.isSharedWithOthers

    /** Shared threads force auto-generate off without touching the stored preference. */
    fun autoGenerateActive(preference: Boolean): Boolean = if (isSharedThread) false else preference

    val parentAncestor: AncestorNode? get() = node?.ancestors?.lastOrNull()

    /** A gleaning: a render or picks, a batch, or a read prompt right above it. */
    val isReadReply: Boolean
        get() {
            val node = node ?: return false
            if (!isLLMNode) return false
            return node.readReply ||
                node.toolCallsMeta?.any { it.name in setOf("_batch", "_read", "_live") } == true ||
                parentAncestor?.systemPrompt?.promptKey in setOf("read", "read_thread")
        }

    val threadRootIsSystemPrompt: Boolean
        get() {
            val node = node ?: return false
            return node.ancestors.firstOrNull()?.systemPrompt?.isSystemPrompt ?: node.systemPrompt.isSystemPrompt
        }
    val threadRootId: Int? get() = node?.ancestors?.firstOrNull()?.id ?: node?.id
    val threadRootIsPublic: Boolean
        get() {
            val node = node ?: return false
            return (node.ancestors.firstOrNull()?.privacyLevel ?: node.privacyLevel) == PrivacyLevel.PUBLIC
        }

    /** "No other user sees this reply": a private AI reply of the viewer's under a node others can read. */
    fun showsPrivateReplyNote(n: TreeNode, parentPrivacy: PrivacyLevel?): Boolean = SharedThread.showsPrivateReplyNote(
        isAIReply = n.nodeType == NodeType.LLM || n.llmModel != null,
        owned = ownedByMe(n.userId, n.parentUserId, n.nodeType),
        deleted = n.deleted || n.inaccessible, privacy = n.privacyLevel, parentPrivacy = parentPrivacy,
    )

    fun showsPrivateReplyNote(ancestorAt: Int): Boolean {
        val ancestors = node?.ancestors ?: return false
        if (ancestorAt !in ancestors.indices || ancestorAt == 0) return false
        val n = ancestors[ancestorAt]
        return SharedThread.showsPrivateReplyNote(
            isAIReply = n.nodeType == NodeType.LLM || n.llmModel != null,
            owned = ownedByMe(n.userId, n.parentUserId, n.nodeType),
            deleted = n.deleted, privacy = n.privacyLevel, parentPrivacy = ancestors[ancestorAt - 1].privacyLevel,
        )
    }

    val focalShowsPrivateReplyNote: Boolean
        get() {
            val node = node ?: return false
            return isOwner && SharedThread.showsPrivateReplyNote(
                isAIReply = isLLMNode, owned = true, privacy = node.privacyLevel, parentPrivacy = parentAncestor?.privacyLevel,
            )
        }

    /**
     * LLM Response: in craft mode, and in every shared thread, where it is the
     * only way to a reply. Not where the thread is too long for another reply (#648).
     */
    fun showCraftBar(craftMode: Boolean, autoGenerate: Boolean): Boolean {
        val node = node ?: return false
        return isOwner && (craftMode || isSharedThread) && !autoGenerateActive(autoGenerate) &&
            node.aiUsage != AIUsage.OFF && !accountAIOff && !isLLMPending && !atThreadLimit
    }

    /**
     * The account's Default AI usage is None: no control here starts a request (LLM Response, Glean,
     * Auto-generate), whatever an entry is marked (Peter, 2026-12-14: "account ai usage None means no AI
     * requests go out"). Speech already made still plays.
     */
    val accountAIOff: Boolean get() = AccountAI.off(app.user.value?.defaultAIUsage)

    // Long threads (#648)

    /** How close the next AI reply here is to the thread's limit, for the owner. */
    val threadLength: ThreadLength?
        get() = if (!isOwner || isLLMPending) null else node?.threadLength

    /** No AI reply here: LLM Response, Glean and the automatic reply are not offered; writing still works. */
    val atThreadLimit: Boolean get() = isOwner && node?.threadLength == ThreadLength.LIMIT

    val threadLimitText: String
        get() = _state.value.threadLimitMessage ?: node?.threadLengthMessage ?: ThreadLength.LIMIT_TEXT

    /** A reply request came back `thread_too_long`: the form switches to its limit state. */
    fun threadReachedLimit(message: String?) {
        _state.update { it.copy(threadLimitMessage = ThreadLength.message(message)) }
        patchNode { it.copy(threadLength = ThreadLength.LIMIT) }
    }

    /** "Start a new thread": Text mode, the app's way to start one. */
    fun startNewThread() = app.open(AppRoute.TextMode())

    val tabTitle: String
        get() {
            val node = node ?: return "Loore"
            if (isLLMPending) return if (isBatchWait) "Processing…" else if (isReadReply) "Gleaning…" else "Thinking…"
            val first = JsText.trim(node.spokenOver?.saidOnly ?: node.content).split("\n").first()
            val line = JsText.prefix(TITLE_PREFIX.replaceFirst(first, ""), 120)
            return line.ifEmpty { "Loore" }
        }

    // Model picker (#791)

    /** The picker's row was chosen (not the default it fills in by itself). */
    fun modelPicked(id: String) = _state.update { it.copy(selectedModel = id, pickedModel = id) }

    /** The picker filled in the thread's model by itself. */
    fun modelSuggested(id: String) = _state.update { it.copy(selectedModel = id) }

    /** The model a reply asked for on this page names: the one picked here, while the picker still shows it. */
    val requestModel: String?
        get() {
            val s = _state.value
            return s.pickedModel?.takeIf { it == s.selectedModel }
        }

    // Loading

    /** The first load (once), then the awaited reply. */
    suspend fun start() {
        if (started) return
        started = true
        load()
        handleAwaitLLM()
    }

    /** The page appeared for the first time ([again] false) or again (back from another page). */
    fun appeared(again: Boolean) {
        if (loadJob?.isActive == true) return
        loadJob = scope.launch { if (again && started) reload() else start() }
    }

    suspend fun load() {
        _state.update { it.copy(loading = it.node == null) }
        try {
            val fetched = latestEntry()
            setNode(fetched)
            _state.update { it.copy(pageError = null, loading = false) }
            approvals.update(ToolApproval.list(fetched.pendingApprovals), autoOpen = !firstLoadDone)
            firstLoadDone = true
            refreshQuotesIfNeeded()
            resumePendingIfNeeded()
        } catch (e: ApiError) {
            if (e.isCancelled) return
            // A page already shown stays (a failed reload); a first load says why.
            val shown = _state.value.node != null
            _state.update { it.copy(loading = false, pageError = if (shown) it.pageError else pageError(e)) }
        }
    }

    /**
     * The entry as the server has it. An answer that was asked for before something was changed or
     * saved on this page can hold the entry as it was before that. It isn't shown: the page waits
     * for its saves and asks once more.
     */
    private suspend fun latestEntry(): NodeDetail {
        while (true) {
            val asked = changes
            val fetched = when (val handoff = if (node == null) prefetch?.take(nodeId) else null) {
                is NodePrefetch.Handoff.Arrived -> handoff.node
                is NodePrefetch.Handoff.InFlight -> try {
                    handoff.request.await()
                } catch (e: ApiError) {
                    throw e
                } catch (e: Exception) {
                    if (e is CancellationException && !handoff.request.isCancelled) throw e
                    fetch(app.api, nodeId)
                }
                null -> fetch(app.api, nodeId)
            }
            if (node == null || (changes == asked && !checklistEdits.isSaving)) return fetched
            checklistEdits.settled()
        }
    }

    /** Refetches the focal node (tree included) and its quotes. */
    suspend fun reload() {
        load()
        refreshQuotesIfNeeded(force = true)
    }

    private var quotesKey = ""

    /** `GET /api/nodes/<id>/resolve-quotes`, again only when the set of quote markers changes. */
    fun refreshQuotesIfNeeded(force: Boolean = false) {
        val node = node ?: return
        val key = org.loore.core.markdown.ContentSegmenter.quoteMarkerKey(node.content)
        if (key.isEmpty()) {
            quotesKey = ""
            _state.update { it.copy(quotes = org.loore.core.model.QuoteData.NONE) }
            return
        }
        if (!force && key == quotesKey) return
        quotesKey = key
        scope.launch {
            val data = try {
                app.api.get(ApiPath.resolveQuotes(nodeId), read = org.loore.core.model.QuoteData::from)
            } catch (e: ApiError) {
                // As on the web: the quotes just do not render (shown as inaccessible).
                org.loore.core.model.QuoteData(loaded = true)
            }
            _state.update { it.copy(quotes = data) }
        }
    }

    // Moving to another node

    /** Another node's page from this one: it opens once the node is in (NodePrefetch). */
    fun openThread(id: Int, awaitLLM: Int?) {
        val prefetch = prefetch
        if (prefetch == null) app.open(AppRoute.Thread(id, awaitLLM)) else prefetch.openThread(id, app.router, app::open, awaitLLM)
    }

    /** The same, in place of this page (a failed reply, a deleted node). */
    private fun replaceWithThread(id: Int) {
        val prefetch = prefetch
        if (prefetch == null) {
            app.router.replaceTop(AppRoute.Thread(id))
        } else {
            prefetch.open(id, app.router) { app.router.replaceTop(AppRoute.Thread(id)) }
        }
    }

    // Awaited replies (`?awaitLlm=`)

    /** An entry that arrives with its reply pending goes on to the reply at once (#367). */
    private fun handleAwaitLLM() {
        if (awaitHandled) return
        val awaitLLM = initialAwaitLLM ?: return
        awaitHandled = true
        if (awaitLLM == nodeId) {
            track(awaitLLM)
        } else {
            app.router.replaceLast(AppRoute.Thread(nodeId, awaitLLM), AppRoute.Thread(nodeId, null))
            openThread(awaitLLM, awaitLLM)
        }
    }

    /** Opening a pending reply directly resumes watching it. */
    private fun resumePendingIfNeeded() {
        if (_state.value.llmTaskNodeId != null || !isLLMPending || node?.id != nodeId) {
            startStreamIfNeeded()
            return
        }
        track(nodeId)
    }

    private fun track(id: Int) {
        _state.update { it.copy(llmTaskNodeId = id, llmPollStatus = null) }
        startPolling(id)
        startStreamIfNeeded()
    }

    // Polling and streaming

    private fun startPolling(id: Int) {
        pollJob?.cancel()
        pollJob = scope.launch {
            var batch = isBatchWait
            while (isActive) {
                var switchedToBatch = false
                val options = if (batch) {
                    Poller.Options(intervalMs = 15_000, maxDurationMs = 25L * 3600 * 1000)
                } else {
                    Poller.Options(intervalMs = 2_000, maxDurationMs = 30L * 60 * 1000)
                }
                val outcome = Poller.run(
                    options,
                    fetch = { app.api.get(ApiPath.llmStatus(id), poll = true, read = LLMStatus::from) },
                    isTerminal = { status ->
                        when {
                            status.status?.isTerminal == true -> true
                            status.stage == "batch" && !batch -> {
                                switchedToBatch = true
                                true
                            }
                            else -> false
                        }
                    },
                    onUpdate = { status -> _state.update { it.copy(llmPollStatus = status.status) } },
                )
                if (outcome is Poller.Outcome.Finished) {
                    val status = outcome.value
                    if (switchedToBatch && status.status?.isTerminal != true) {
                        if (id != nodeId) {
                            // Hand the batch wait to the pending node itself.
                            _state.update { it.copy(llmTaskNodeId = null) }
                            openThread(id, null)
                            return@launch
                        }
                        batch = true
                        continue
                    }
                    finish(status, id)
                }
                return@launch
            }
        }
    }

    private fun startStreamIfNeeded() {
        val node = node ?: return
        if (streamJob != null) return
        val streaming = (node.isLLM || node.llmModel != null) && node.llmTaskStatus?.isInFlight == true && !isBatchWait
        if (!streaming) return
        _state.update { it.copy(streamText = node.streamingContent ?: "") }
        streamJob = scope.launch {
            try {
                sse.subscribe(ApiPath.sseLLMStream(node.id)).collect { message ->
                    val event = (message as? SseMessage.Event)?.event ?: return@collect
                    when (val e = LLMStreamEvent.from(event)) {
                        is LLMStreamEvent.Snapshot -> _state.update { it.copy(streamText = e.text) }
                        is LLMStreamEvent.Delta -> _state.update { it.copy(streamText = it.streamText + e.text) }
                        else -> {}
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // Polling stays the source of truth.
            }
        }
    }

    /** The page went away (another page pushed over it, or popped). A pending reply is picked up by the reload on return. */
    fun stop() {
        pollJob?.cancel()
        pollJob = null
        streamJob?.cancel()
        streamJob = null
        _state.update { it.copy(llmTaskNodeId = null) }
        approvals.stop()
    }

    /** Completion, failure or cancellation of the tracked reply. */
    private fun finish(data: LLMStatus, trackedId: Int) {
        when (data.status) {
            TaskStatus.COMPLETED -> {
                val completedId = data.completedNodeId ?: trackedId
                data.continuationNodeId?.let { next ->
                    _state.update { it.copy(llmTaskNodeId = null) }
                    openThread(next, next)
                    return
                }
                if (completedId == nodeId) {
                    patchNode {
                        it.copy(
                            content = data.content ?: it.content,
                            spokenOver = data.spokenOver,
                            toolCallsMeta = data.toolCallsMeta ?: it.toolCallsMeta,
                            feedPicksCount = data.feedPicksCount ?: it.feedPicksCount,
                            llmTaskStatus = TaskStatus.COMPLETED,
                            // How long the thread is now (#648): shown on the turn it is reached.
                            threadLength = data.threadLength,
                            threadLengthMessage = data.threadLengthMessage,
                        )
                    }
                    streamJob?.cancel()
                    streamJob = null
                    refreshQuotesIfNeeded()
                    // Its write tool calls were kept while it was written: ask now.
                    scope.launch { approvals.refresh(autoOpen = true) }
                } else {
                    openThread(completedId, null)
                }
                _state.update { it.copy(llmTaskNodeId = null) }
            }
            TaskStatus.CANCELLED -> {
                app.toasts.show(data.error ?: "Read cancelled", 8.0)
                if (trackedId == nodeId) {
                    patchNode {
                        it.copy(
                            content = data.content ?: it.content,
                            spokenOver = data.spokenOver,
                            toolCallsMeta = data.toolCallsMeta ?: it.toolCallsMeta,
                            llmTaskError = data.error ?: it.llmTaskError,
                            llmTaskStatus = TaskStatus.CANCELLED,
                        )
                    }
                }
                _state.update { it.copy(llmTaskNodeId = null) }
            }
            TaskStatus.FAILED -> {
                // A reply refused for the thread's length (#648) is not a failure to toast.
                if (!ThreadLength.isRefusal(data.errorCode)) {
                    app.toasts.show(data.error ?: "Task failed", 8.0)
                } else if (trackedId == nodeId && isReadReply) {
                    // A Glean's refusal never counts as the thread's length (#717): the toast says why (#746).
                    app.toasts.show(ThreadLength.message(data.error) ?: ThreadLength.LIMIT_TEXT, 8.0)
                }
                val parent = parentAncestor
                if (trackedId == nodeId && parent != null && !parent.deleted) {
                    // Back to the entry: pop when we came from it, else replace this dead node.
                    if ((app.router.previousRoute as? AppRoute.Thread)?.id == parent.id) {
                        app.router.pop()
                    } else {
                        replaceWithThread(parent.id)
                    }
                }
                _state.update { it.copy(llmTaskNodeId = null) }
            }
            else -> _state.update { it.copy(llmTaskNodeId = null) }
        }
    }

    // Requesting replies

    /**
     * `POST /api/nodes/<id>/llm`. [automatic]: the request auto-generate makes
     * after an entry, which the server refuses under a node others can read.
     */
    suspend fun requestLLM(parentId: Int, automatic: Boolean = false): Int {
        val body = buildJsonObject {
            put("source_mode", "textmode")
            requestModel?.let { put("model", it) }
            if (automatic) put("auto_generate", true)
        }
        return app.api.post(ApiPath.nodeLLM(parentId), body, LLMRequestResponse::from).nodeId
    }

    fun handleLLMRequestError(error: Throwable) {
        // The thread is too long for another reply (#648): the form says so instead of a toast.
        if (error is ApiError && error.isThreadTooLong) {
            threadReachedLimit(error.body?.error)
            return
        }
        LLMRequestError.toastMessage(error)?.let { app.toasts.show(it, 8.0) }
    }

    private val _voiceLoading = MutableStateFlow(false)

    /** "Voice Mode" was pressed and the server has not answered yet ("Starting…"). */
    val voiceLoading: StateFlow<Boolean> = _voiceLoading.asStateFlow()

    /**
     * Voice Mode (the iPhone's `startVoice`): continue this conversation by
     * voice. The server answers with the node Voice continues from, and with
     * the reply being written when one is under way.
     */
    fun startVoice() {
        if (_voiceLoading.value) return
        _voiceLoading.value = true
        _state.update { it.copy(pageError = null) }
        scope.launch {
            try {
                // No model: Voice continues on the thread's model (#784); the LLM
                // Response picker's choice is for LLM Response.
                val (mode, parentId, llmId) = app.api.post(ApiPath.voiceFromNode(nodeId), JsonObject(emptyMap())) { o ->
                    Triple(o.string("mode"), o.int("parent_id"), o.int("llm_node_id"))
                }
                // A thread started from the Glean card keeps its Glean button on the
                // Voice screen too (#435). A gleaning answers "ready": nothing plays.
                val glean = gleanThread && gleanEnabled
                _voiceLoading.value = false
                app.open(AppRoute.Voice(parentId, if (mode == "processing") llmId else null, glean))
            } catch (e: CancellationException) {
                _voiceLoading.value = false
                throw e
            } catch (e: ApiError) {
                _voiceLoading.value = false
                if (e.isSpendCap) return@launch
                if (org.loore.core.voice.VoiceAIBlock.from(e, org.loore.core.voice.VoiceAIBlock.Scope.THREAD) != null) {
                    // AI usage is `none` in this thread: the Voice screen says why
                    // and where to change it.
                    app.open(AppRoute.Voice(parentId = nodeId))
                    return@launch
                }
                if (e.status == 410) {
                    // Deleted after the page opened (#480): a toast, as for LLM Response.
                    app.toasts.show(e.userMessage("This node has been deleted."), 8.0)
                    return@launch
                }
                _state.update { it.copy(pageError = e.userMessage("Error starting voice session.")) }
            }
        }
    }

    /** LLM Response: the reply is watched on its own page (#367). */
    fun llmResponsePressed() {
        if (_state.value.llmRequesting || prefetch?.isPending?.value == true) return
        // One request per node at a time, also across the page being opened again (review B6).
        if (!inFlight.begin(nodeId)) return
        _state.update { it.copy(llmRequesting = true) }
        scope.launch {
            try {
                val newId = requestLLM(nodeId)
                openThread(newId, newId)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                handleLLMRequestError(e)
            } finally {
                inFlight.end(nodeId)
                _state.update { it.copy(llmRequesting = false) }
            }
        }
    }

    val chainAIUsages: List<AIUsage?>
        get() {
            val node = node ?: return emptyList()
            return listOf<AIUsage?>(node.aiUsage) + node.ancestors.map { it.aiUsage }
        }

    /**
     * Asks for a reply when auto-generate is on and the whole chain allows AI;
     * otherwise turns auto-generate off with the web's toast. A public or
     * circles entry gets no automatic reply, nor does one the server refuses
     * as shared (null). Any other refusal is thrown, the thread's length included.
     * [sendKey]: the press that saved a new entry; its reply is asked for once (`AskOnce`).
     */
    suspend fun tryAutoGenerate(
        parentId: Int, chainAIUsages: List<AIUsage?>, entryPrivacy: PrivacyLevel? = null, sendKey: String? = null,
    ): Int? {
        if (!autoGenerateActive(_autoGenerate.value)) return null
        if (entryPrivacy.isSharedWithOthers) return null
        if (atThreadLimit) return null
        // The account is None: the entry is a plain note that keeps its thread's setting; no reply is asked
        // for, and the sentence the server would answer with is said (Peter, 2026-12-14).
        if (accountAIOff) {
            app.toasts.show(AccountAI.OFF_MESSAGE, 8.0)
            return null
        }
        if (!chainAIUsages.all { it?.allowsAI == true }) {
            setAutoGenerate(false)
            app.toasts.show(AUTO_GENERATE_TURNED_OFF, 8.0)
            return null
        }
        return try {
            app.askOnce.ask(sendKey, parentId) { requestLLM(parentId, automatic = true) }
        } catch (e: ApiError) {
            if (e.isAutoGenerateOff) null else throw e
        }
    }

    /**
     * After the inline form's send. A long entry is saved as a chain of parts:
     * the reply is asked under the last one (`tipId`), and the thread opens there.
     */
    suspend fun inlineReplySent(result: NodeFormResult) {
        val newId = result.tipId ?: result.id ?: return
        try {
            val llmId = tryAutoGenerate(newId, chainAIUsages, result.privacy, result.sendKey)
            openThread(newId, llmId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            openThread(newId, null)
            // This entry took the thread past the limit (#648): its page, opening now, shows it.
            if (e is ApiError && e.isThreadTooLong) return
            handleLLMRequestError(e)
        }
    }

    /** The same when a form stays open with what was changed since (#1014): the reply is asked for, and this page stays. */
    suspend fun inlineReplySavedMeanwhile(result: NodeFormResult) {
        val newId = result.tipId ?: result.id ?: return
        try {
            tryAutoGenerate(newId, chainAIUsages, result.privacy, result.sendKey)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            handleLLMRequestError(e)
        }
    }

    // Glean (#435; the product name is Glean, the routes say "read")

    private val _readLoading = MutableStateFlow(false)

    /** A glean of this page's node is starting, here or from this page opened earlier (review 3, finding 4). */
    val readLoading: StateFlow<Boolean> = kotlinx.coroutines.flow.combine(_readLoading, inFlight.keys) { local, keys ->
        local || "glean/$nodeId" in keys || "glean/$gleanTarget" in keys
    }.stateIn(scope, kotlinx.coroutines.flow.SharingStarted.WhileSubscribed(), false)

    /** The Glean button's own model (read models only); null until its picker fills it in. */
    val readModel = MutableStateFlow<String?>(null)

    /** The read model the person picked in that picker on this page, else null. */
    private var pickedReadModel: String? = null

    /** The Glean picker filled in its default by itself (not a pick). */
    fun readModelSuggested(id: String) {
        readModel.value = id
    }

    /** The Glean picker's row was chosen. */
    fun readModelPicked(id: String) {
        readModel.value = id
        pickedReadModel = id
    }

    /**
     * The model a Glean asked for on this page names: the one picked here, while the
     * picker still shows it. Otherwise none, and the server takes the default at that
     * moment, which follows the both-providers answer, also one given after the page
     * opened (second review of PR 960; LLM Response does the same, #791).
     */
    val gleanRequestModel: String?
        get() = pickedReadModel?.takeIf { it == readModel.value }

    /**
     * A source chosen in the list beside Glean on this page. The screen watches
     * it: choosing the source the person already has changes nothing else.
     */
    val pickedGleanSource: StateFlow<String?> get() = _pickedGleanSource.asStateFlow()
    private val _pickedGleanSource = MutableStateFlow<String?>(null)
    private val pickedSource: String? get() = _pickedGleanSource.value

    val gleanEnabled: Boolean get() = app.capabilities.gleanEnabled
    val gleanThread: Boolean get() = node?.gleanThread ?: false
    val gleanSources: List<org.loore.core.model.GleanSourceRow> get() = app.capabilities.gleanSources
    private val gleanKeys: List<String> get() = gleanSources.map { it.key }

    /** The user's own source: the one chosen on this page, else the one remembered for them. */
    val userSource: String? get() = pickedSource?.takeIf { it in gleanKeys } ?: app.capabilities.gleanSource

    /** The node's own source: a glean's reply names it, a glean's entry by its prompt. */
    val nodeSource: String?
        get() {
            val node = node ?: return null
            node.gleanSource?.let { return it }
            if (!node.systemPrompt.isSystemPrompt) return null
            return org.loore.core.model.GleanSources.sourceOfPromptKey[node.systemPrompt.promptKey ?: return null]
        }

    /** What Glean in the action row gleans: chosen here, else this node's own, else the user's. */
    val groupSource: String?
        get() = pickedSource?.takeIf { it in gleanKeys } ?: nodeSource?.takeIf { it in gleanKeys } ?: userSource

    val readLabel: String get() = org.loore.core.model.GleanSources.label(gleanSources, groupSource)

    val readTitle: String
        get() {
            val source = groupSource
            if (source == null || source == org.loore.core.model.GleanSources.PEOPLE) {
                return if ((node?.readReplyAbove ?: false) || isReadReply) GLEAN_AGAIN_TITLE else GLEAN_TITLE
            }
            return org.loore.core.model.GleanSources.titles[source] ?: GLEAN_TITLE
        }

    /** A source chosen beside Glean: Glean here gleans it, and it is remembered for the user. */
    fun chooseGleanSource(key: String) {
        if (key !in gleanKeys || key == groupSource) return
        _pickedGleanSource.value = key
        app.setGleanSource(key)
    }

    /** The Glean entry: the prompt a glean attaches, while its source is one the user has. */
    val isGleanEntry: Boolean
        get() {
            val node = node ?: return false
            if (!node.systemPrompt.isSystemPrompt) return false
            val source = org.loore.core.model.GleanSources.sourceOfPromptKey[node.systemPrompt.promptKey ?: ""] ?: return false
            return source in gleanKeys
        }

    /** The Glean button in the action row: every turn of a Glean-card thread, and the Glean entry. */
    fun readActions(): Boolean {
        val node = node ?: return false
        return isOwner && gleanEnabled && (gleanThread || isGleanEntry) && node.aiUsage != AIUsage.OFF && !accountAIOff &&
            !isLLMPending && (!node.systemPrompt.isSystemPrompt || isGleanEntry) && !atThreadLimit
    }

    /** "Glean for this reflection" in an entry's kebab: in threads not started from the Glean card. */
    fun offersGleanInMenu(owned: Boolean, deleted: Boolean, isSystemPrompt: Boolean, aiUsage: AIUsage?, pending: Boolean = false): Boolean =
        gleanEnabled && !gleanThread && owned && !deleted && !isSystemPrompt && aiUsage != AIUsage.OFF && !pending && !accountAIOff

    /** A failed reply is never read: a glean on one starts from its parent. */
    val gleanTarget: Int
        get() {
            val node = node
            val parent = parentAncestor
            if (node != null && node.isLLM && node.llmTaskStatus == TaskStatus.FAILED && parent != null && !parent.deleted) return parent.id
            return nodeId
        }

    /** The action row's Glean: on the model picked beside it (none unpicked: the server's default), of the source it names. */
    fun gleanHere() = glean(gleanTarget, gleanRequestModel, groupSource)

    /** "Glean for this reflection": the user's own source, on the server's default model. */
    fun gleanFromMenu(targetId: Int) = glean(targetId, null, userSource)

    /**
     * `POST /api/read/from-node/<id>` (or the source's route; billed, a live
     * call): lands on the pending gleaning, which its page watches.
     */
    fun glean(targetId: Int, model: String?, source: String?) {
        if (_readLoading.value || prefetch?.isPending?.value == true) return
        // One paid gleaning per node at a time, across the session.
        val key = "glean/$targetId"
        if (!inFlight.begin(key)) return
        _readLoading.value = true
        scope.launch {
            try {
                // A picked model goes with `model_picked`: for an account that keeps
                // to one provider, a model of the other provider runs only then.
                val body = buildJsonObject {
                    if (!model.isNullOrEmpty()) {
                        put("model", model)
                        put("model_picked", true)
                    }
                }
                val openId = app.api.post(org.loore.core.model.GleanSources.path(source, targetId), body) {
                    it.int("llm_node_id") ?: it.int("prompt_node_id")
                }
                _readLoading.value = false
                inFlight.end(key)
                openId?.let { openThread(it, null) }
            } catch (e: ApiError) {
                _readLoading.value = false
                inFlight.end(key)
                if (e.isSpendCap) return@launch
                app.toasts.show(e.userMessage("Could not start the glean."), 6.0)
            }
        }
    }

    // The gleaning's head

    /** A gleaning's picks: its `{quote_ext:N}` markers, in order, once each. */
    val readPickIds: List<Int>
        get() {
            if (!isReadReply) return emptyList()
            return Regex("""\{quote_ext:(\d+)\}""").findAll(node?.content ?: "").map { it.groupValues[1].toInt() }.distinct().toList()
        }

    val readPicksLoaded: Boolean get() = _state.value.quotes.loaded && readPickIds.all { it in _state.value.quotes.external.keys }

    val readPicksUnread: Int get() = readPickIds.count { id -> _state.value.quotes.external[id]?.let { it.readAt == null } ?: false }

    val gleaningDone: Boolean get() = isReadReply && node?.llmTaskStatus == TaskStatus.COMPLETED

    val gleaningFailed: Boolean get() = isReadReply && node?.llmTaskStatus == TaskStatus.FAILED

    /** A finished gleaning with no picks: an empty day. */
    val gleaningEmpty: Boolean
        get() = gleaningDone && node?.readWindow != null && readPickIds.isEmpty() && (node?.feedPicksCount ?: 0) <= 0

    val gleaningsSubline: String?
        get() = if (!gleaningDone) null else gleaningsSubline(readPickIds.size, org.loore.core.model.GleanSources.pickNoun(node?.gleanSource))

    /** "Mark all as read": `POST /api/nodes/<id>/feed-picks/read` → `{read_at: {item_id: iso}}`. */
    fun markAllPicksRead() {
        scope.launch {
            val readAt = try {
                app.api.post(ApiPath.feedPicksRead(nodeId)) { o ->
                    o.obj("read_at")?.entries?.mapNotNull { (k, v) ->
                        val id = k.toIntOrNull() ?: return@mapNotNull null
                        val at = (v as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull?.let(org.loore.core.model.LooreDate::parse)
                        id to at
                    }?.toMap() ?: emptyMap()
                }
            } catch (e: ApiError) {
                app.toasts.show("Could not mark the list as read.", 4.0)
                return@launch
            }
            _state.update { s ->
                s.copy(quotes = s.quotes.copy(external = s.quotes.external.mapValues { (id, item) ->
                    val at = readAt[id]
                    if (item != null && at != null) item.copy(readAt = at) else item
                }))
            }
        }
    }

    // Pin

    val canPin: Boolean get() = isOwner && node?.privacyLevel != PrivacyLevel.PRIVATE

    val pinTitle: String
        get() = when {
            !isOwner -> "Only the owner can pin"
            node?.privacyLevel == PrivacyLevel.PRIVATE -> "Cannot pin a private node"
            node?.pinnedAt != null -> "Unpin from your public page"
            else -> "Pin to the top of your public page"
        }

    fun togglePin() {
        val node = node ?: return
        if (_state.value.pinLoading || !canPin) return
        _state.update { it.copy(pinLoading = true) }
        scope.launch {
            try {
                if (node.pinnedAt != null) {
                    app.api.send(ApiRequest("DELETE", ApiPath.pin(nodeId)))
                    patchNode { it.copy(pinnedAt = null) }
                } else {
                    val at = app.api.post(ApiPath.pin(nodeId), null) { it.instant("pinned_at") }
                    patchNode { it.copy(pinnedAt = at ?: Instant.now()) }
                }
            } catch (e: ApiError) {
                // The web replaces the page with the error (a quirk kept for parity).
                _state.update { it.copy(pageError = e.userMessage("Error toggling pin.")) }
            } finally {
                _state.update { it.copy(pinLoading = false) }
            }
        }
    }

    /** The speaker generated audio for the focal node: a later edit of its text asks about regenerating it. */
    fun ttsGenerated() = patchNode { it.copy(hasTTS = true) }

    // Checklists on the focal node (#795)

    fun applyContentEdit(edit: (String) -> String, failure: (String) -> String) {
        val id = nodeId
        checklistEdits.apply(
            edit,
            ContentEditQueue.Target(
                onScreen = { node?.content },
                show = { text -> patchNode { it.copy(content = text) } },
                save = { content, base ->
                    app.api.put(ApiPath.node(id), buildJsonObject {
                        put("content", content)
                        put("base_content", base)
                    }, NodeUpdateResponse::from)
                    changes++
                },
                notify = { app.toasts.show(it, 8.0) },
                newerMessage = NEWER_ENTRY_MESSAGE,
            ),
            failure,
        )
    }

    fun toggleCheckbox(itemText: String, checked: Boolean) {
        if (node?.content.isNullOrEmpty()) return
        applyContentEdit({ MarkdownEdits.toggleCheckbox(it, itemText, checked) }) { "Couldn't save change — reverted ($it)" }
    }

    fun insertTask(afterItemText: String, newText: String) {
        if (node == null) return
        applyContentEdit({ MarkdownEdits.insertItemAfter(it, afterItemText, newText) }) { "Couldn't add task — reverted ($it)" }
    }

    /** Resolves once the checklist saves have finished (tests). */
    suspend fun checklistsSettled() = checklistEdits.settled()

    /** The proposal card changed the content, already saved or reverted by it. */
    fun setContent(content: String) = patchNode { it.copy(content = content) }

    /** An accept in the proposal card, written into the reply's `tool_calls_meta`. */
    fun updateToolMeta(name: String, updates: JsonObject) = patchNode { n ->
        val meta = n.toolCallsMeta ?: return@patchNode n
        n.copy(toolCallsMeta = meta.map { if (it.name == name) it.copy(raw = JsonObject(it.raw + updates)) else it })
    }

    /** The proposal card under the focal node: an AI reply's proposals, or the owner's share fences. */
    val showProposal: Boolean
        get() {
            val node = node ?: return false
            if (node.content.isEmpty() || isLLMPending) return false
            if (isLLMNode) return ProposalParser.hasProposalSections(node.content)
            return isOwner && app.user.value?.shareV1Enabled == true && ProposalParser.hasShareBlocks(node.content)
        }

    // Kebab targets

    fun target(focal: NodeDetail) = NodeTarget(
        focal.id, focal.content, focal.privacyLevel, focal.aiUsage, focal.childCount,
        focal.childCount > 0 || focal.children.isNotEmpty(), focal.hasTTS, focal.systemPrompt.hasPromptArtifact,
        focal.trainRefused,
    )

    fun target(n: AncestorNode) = NodeTarget(
        n.id, n.content ?: "", n.privacyLevel, n.aiUsage, n.childCount, n.childCount > 0, false,
        n.systemPrompt.hasPromptArtifact, n.trainRefused,
    )

    fun target(n: TreeNode) = NodeTarget(
        n.id, n.content ?: "", n.privacyLevel, n.aiUsage, n.childCount, n.childCount > 0 || n.children.isNotEmpty(),
        n.hasTTS, n.systemPrompt.hasPromptArtifact, n.trainRefused,
    )

    fun beginEdit(target: NodeTarget) = _state.update {
        it.copy(
            editTarget = target, replyTarget = null, deleteTarget = null,
            showPromptEditConfirm = target.hasPromptArtifact, showEditForm = !target.hasPromptArtifact,
        )
    }

    /** "Edit Text" in "Edit prompt for this thread only?". */
    fun confirmPromptEdit() = _state.update { it.copy(showPromptEditConfirm = false, showEditForm = true) }

    fun cancelEdit() = _state.update { it.copy(showPromptEditConfirm = false, showEditForm = false, editTarget = null) }

    fun beginReply(target: NodeTarget) = _state.update { it.copy(replyTarget = target, editTarget = null, deleteTarget = null) }

    fun cancelReply() = _state.update { it.copy(replyTarget = null) }

    fun beginDelete(target: NodeTarget) = _state.update { it.copy(deleteTarget = target, replyTarget = null, editTarget = null) }

    fun cancelDelete() = _state.update { it.copy(deleteTarget = null, pendingPromptDelete = null) }

    /** A reply sent from the Reply sheet: its page opens. */
    fun replySent(result: NodeFormResult) {
        _state.update { it.copy(replyTarget = null) }
        result.id?.let { openThread(it, null) }
    }

    // Edit

    suspend fun editSaved(result: NodeFormResult) {
        val wasFocal = _state.value.editTarget?.id == node?.id
        _state.update { it.copy(showEditForm = false, editTarget = null) }
        showEdit(result, wasFocal)
        val updated = node ?: return
        if (!wasFocal || updated.isLLM || updated.llmModel != null) return
        try {
            tryAutoGenerate(updated.id, chainAIUsages, updated.privacyLevel)?.let { openThread(it, it) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // The edit is saved. An edit that made the thread too long switches this page's form to the limit (#747).
            handleLLMRequestError(e)
        }
    }

    /** The edit is saved, and its form stays open with what was changed since (#1014): no reply is asked for before its Save. */
    suspend fun editSavedMeanwhile(result: NodeFormResult) = showEdit(result, _state.value.editTarget?.id == node?.id)

    /** The page shows the entry as it is saved now. [isFocal]: it is this page's own. */
    private suspend fun showEdit(result: NodeFormResult, isFocal: Boolean) {
        val node = node ?: return
        changes++
        if (result.descendantsUpdated > 0) {
            val n = result.descendantsUpdated
            app.toasts.show("Applied to $n repl${if (n == 1) "y" else "ies"} too")
        }
        keptFromTrainRepliesNote(result.keptFromTrain, result.keptFromTrainMessage)?.let { app.toasts.show(it) }
        if (!isFocal) {
            reload()
            return
        }
        val edited = result.editedNode
        val usageChanged = edited != null && edited.aiUsage != node.aiUsage
        if (edited != null) {
            patchNode {
                it.copy(
                    content = edited.content, rawContent = edited.rawContent, spokenOver = edited.spokenOver,
                    privacyLevel = edited.privacyLevel, aiUsage = edited.aiUsage,
                    updatedAt = edited.updatedAt, pinnedAt = edited.pinnedAt, hasTTS = edited.hasTTS,
                    permalink = edited.permalink, systemPrompt = edited.systemPrompt,
                    // What a reply here starts with now: the form below follows it.
                    replyAIUsage = edited.replyAIUsage ?: if (usageChanged) edited.aiUsage else it.replyAIUsage,
                )
            }
        }
        // An older server's answer does not name that value (under a gleaning it is the thread's): the page asks.
        if (result.descendantsUpdated > 0 || (usageChanged && edited?.replyAIUsage == null)) load()
        refreshQuotesIfNeeded()
    }

    // Delete

    /** The dialog stays up while the orphaned-prompt check runs, so the follow-up replaces it in place. */
    fun confirmDelete(withDescendants: Boolean) {
        val target = _state.value.deleteTarget ?: return
        if (_state.value.deleteChecking) return
        if (!threadRootIsSystemPrompt || target.id == threadRootId) {
            _state.update { it.copy(deleteTarget = null) }
            performDelete(target.id, withDescendants, includePrompt = false)
            return
        }
        _state.update { it.copy(deleteChecking = true) }
        scope.launch {
            val impact = try {
                app.api.get(ApiPath.deleteImpact(target.id), listOf("delete_descendants" to "$withDescendants"),
                    read = DeleteImpactResponse::from)
            } catch (e: ApiError) {
                null
            }
            _state.update { it.copy(deleteChecking = false, deleteTarget = null) }
            if (impact?.orphanedSystemPromptId != null) {
                _state.update { it.copy(pendingPromptDelete = PromptDelete(target.id, withDescendants)) }
            } else {
                performDelete(target.id, withDescendants, includePrompt = false)
            }
        }
    }

    fun confirmPromptDelete(includePrompt: Boolean) {
        val pending = _state.value.pendingPromptDelete ?: return
        _state.update { it.copy(pendingPromptDelete = null) }
        performDelete(pending.targetId, pending.withDescendants, includePrompt)
    }

    private fun performDelete(targetId: Int, withDescendants: Boolean, includePrompt: Boolean) {
        val node = node ?: return
        val wasFocal = targetId == node.id
        scope.launch {
            val answer = try {
                app.api.delete(
                    ApiPath.node(targetId),
                    listOf("delete_descendants" to "$withDescendants", "delete_orphaned_prompt" to "$includePrompt"),
                    NodeDeleteResponse::from,
                )
            } catch (e: ApiError) {
                _state.update { it.copy(pageError = "Error deleting node.") }
                return@launch
            }
            changes++
            val n = answer.scheduled ?: 1
            app.toasts.show("Deleted $n node${if (n == 1) "" else "s"}")
            app.signals.postLogChanged()
            fun leaveThread(isPublic: Boolean) {
                app.router.popToRoot()
                app.open(if (isPublic && app.user.value?.shareV1Enabled == true) AppRoute.Commons else AppRoute.Log)
            }
            if ((answer.orphanedPromptDeleted ?: 0) != 0) {
                leaveThread(threadRootIsPublic)
                return@launch
            }
            val ancestorIdx = if (!wasFocal && withDescendants) node.ancestors.indexOfFirst { it.id == targetId }.takeIf { it >= 0 } else null
            if (!wasFocal && ancestorIdx == null) {
                reload()
                return@launch
            }
            val upper = ancestorIdx ?: node.ancestors.size
            val alive = node.ancestors.take(upper).lastOrNull { !it.deleted }
            if (alive != null) {
                replaceWithThread(alive.id)
                return@launch
            }
            leaveThread(node.privacyLevel == PrivacyLevel.PUBLIC)
        }
    }

    companion object {
        const val NOT_SHARED = "This entry isn't shared with you. It may be private, or it may have been deleted."
        const val FETCH_FAILED = "Error fetching node details."
        const val AUTO_GENERATE_TURNED_OFF = "Turning off auto-generate. AI usage on some nodes is turned off."
        const val GLEAN_AGAIN_TITLE = "Another pass over today's tweets, against everything in this thread so far — your marks on the earlier picks included."
        const val GLEAN_TITLE = "Loore reads today's Community Archive tweets and shows you those relevant for this thread."
        const val GLEAN_MENU_LABEL = "Glean for this reflection"
        const val GLEANINGS_TITLE = "Today's gleanings"

        fun gleaningsSubline(picks: Int, noun: String = "tweet"): String? =
            if (picks <= 0) null else "$picks ${if (picks == 1) noun else noun + "s"} from today, chosen for what you said."

        /** The empty day's small line, from the reply's `read_window.tweets`. */
        fun emptyDayDetail(tweetsRead: Int): String =
            if (tweetsRead > 0) "Loore read all ${JsText.localeNumber(tweetsRead)} of today's tweets in the archive." else "The archive had no new tweets today."

        /** "n unread" / "u of n unread", or "All read."; null while loading or empty. */
        fun readStateText(unread: Int, total: Int, loaded: Boolean): String? = when {
            !loaded || total <= 0 -> null
            unread == 0 -> "All read."
            unread == total -> "$total unread"
            else -> "$unread of $total unread"
        }

        /** A tick or "+" refused because the entry changed elsewhere (#795). */
        const val NEWER_ENTRY_MESSAGE =
            "There's a newer version of this entry, so your change wasn't saved. Go back and open it again before continuing."

        private val TITLE_PREFIX = Regex("^(?:[#>]|${JsText.WS})+")

        /** 404 or 403: not shared (#704); anything else: the fetch failed. */
        fun pageError(e: ApiError): String = if (e.status == 404 || e.status == 403) NOT_SHARED else FETCH_FAILED

        /** `GET /api/nodes/<id>`: the node with its whole reply tree, decoded at any depth. */
        suspend fun fetch(api: ApiClient, id: Int): NodeDetail {
            val path = ApiPath.node(id)
            val response = api.execute(ApiRequest("GET", path))
            return try {
                NodeDetail.parse(response.body)
            } catch (e: Exception) {
                throw ApiError.Decoding("$path: ${e.message}")
            }
        }

        /** Whether the thread is shared (its privacy is not private). */
        fun isShared(privacy: PrivacyLevel): Boolean = privacy.isSharedWithOthers

        /** The toast after "apply to my replies" left replies off Train (web `keptFromTrainRepliesNote`, #689). */
        fun keptFromTrainRepliesNote(count: Int, reason: String? = null): String? {
            if (count <= 0) return null
            // The server says which rule it was (an errand's result, A.240).
            val why = reason?.ifEmpty { null } ?: TRAIN_REFUSED_MESSAGE
            return "$count ${if (count == 1) "reply stays" else "replies stay"} at Chat. $why"
        }

        /** The server's words when it refuses Train (backend `TRAIN_REFUSED_MESSAGE`). */
        const val TRAIN_REFUSED_MESSAGE = "Posts fetched from X can't be used for training, under X's rules for developers."
    }
}
