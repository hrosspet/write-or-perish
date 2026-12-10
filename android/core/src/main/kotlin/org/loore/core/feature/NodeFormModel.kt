package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.AIUsage
import org.loore.core.model.Draft
import org.loore.core.model.LLMRequestError
import org.loore.core.model.LLMRequestResponse
import org.loore.core.model.NODE_CHAR_CAP
import org.loore.core.model.NodeCreateResponse
import org.loore.core.model.NodeDetail
import org.loore.core.model.NodeType
import org.loore.core.model.NodeUpdateResponse
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.QuotesNotPublic
import org.loore.core.model.TextmodeStartResponse
import org.loore.core.model.ThreadLength
import org.loore.core.model.isContentChanged
import org.loore.core.model.isSharedWithOthers
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.state.DevicePrefs
import org.loore.core.state.PrefKey
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat
import java.time.Instant
import java.time.ZoneId

/** What the host passes to a writing form (web `NodeForm` props). */
data class NodeFormConfig(
    val parentId: Int? = null,
    /** The parent's privacy as the host shows it now (a reply). */
    val parentPrivacy: PrivacyLevel? = null,
    /** The parent is the viewer's own, as the host knows it; the form's own request for the parent replaces it. */
    val parentOwned: Boolean? = null,
    val edit: Edit? = null,
    val hidePowerFeatures: Boolean = false,
    val compact: Boolean = false,
    val placeholder: String? = null,
    /** The Write New Entry form: Agentic Reply and Auto-generate toggles. */
    val allowAgenticPrompt: Boolean = false,
    /** Text mode: AI usage always starts from the account default, not the last choice. */
    val aiUsageFromGlobalDefault: Boolean = false,
    /** A page-specific submit (Text mode, Glean replies). Skips `POST /nodes/`. */
    val submitOverride: (suspend (NodeFormSubmission) -> NodeFormResult)? = null,
    /** A form in a sheet: closes the sheet before another node's page opens from the form. */
    val leaveForNode: (() -> Unit)? = null,
) {
    data class Edit(
        val nodeId: Int,
        val initialContent: String,
        val initialPrivacy: PrivacyLevel? = null,
        val initialAIUsage: AIUsage? = null,
        /** The node has a pinned prompt: a text change detaches it. */
        val detachPrompt: Boolean = false,
        val hasGeneratedTTS: Boolean = false,
        val hasChildren: Boolean = false,
        /** Fetched through the X API: the AI usage select offers no Train (#689). */
        val trainRefused: Boolean = false,
    )

    val isEdit: Boolean get() = edit != null
}

/** What a custom submit receives. */
data class NodeFormSubmission(
    val content: String,
    val parentId: Int?,
    val privacy: PrivacyLevel,
    val aiUsage: AIUsage,
)

/** What the form hands to its host after a successful send (the web's `onSuccess(data)`). */
data class NodeFormResult(
    /** The node to open. */
    val id: Int? = null,
    /** A pending reply to watch (`?awaitLlm=`). */
    val awaitLLM: Int? = null,
    val userNodeId: Int? = null,
    val llmNodeId: Int? = null,
    val promptNodeId: Int? = null,
    val tipId: Int? = null,
    /** Edit: the node's own fields after the save. */
    val editedNode: NodeDetail? = null,
    val descendantsUpdated: Int = 0,
    val keptFromTrain: Int = 0,
    val spendCapped: Boolean = false,
    val spendCapLiftsWithPayment: Boolean = false,
    val llmError: String? = null,
    val subscriptionMessage: String? = null,
    val llmErrorCode: String? = null,
    /** The saved entry's privacy: a public or circles entry gets no automatic reply from the host. */
    val privacy: PrivacyLevel? = null,
)

/**
 * The writing form's state and its submit decision tree (port of
 * `NodeFormModel.swift`, the web's `NodeForm.handleSubmit`). Typed text only:
 * dictation, recovered recordings and audio files are not built on Android
 * yet (they need a device to verify).
 *
 * Privacy and AI usage go to the server exactly as the selectors show them;
 * nothing is sent before the person presses Send, except the draft of what
 * they typed (`/api/drafts/`, private to them).
 */
class NodeFormModel(
    val config: NodeFormConfig,
    private val app: AppState,
    private val scope: CoroutineScope,
    private val prefs: DevicePrefs = app.prefs,
    /** Opens a node's page (NodePrefetch); the "Not public yet" dialog's rows use it. */
    private val openNode: (Int) -> Unit = {},
    debounceMs: Long = 1_000,
    intervalMs: Long = 3_000,
) {
    sealed interface Dialog {
        data object Tts : Dialog
        data object Scope : Dialog
        data object Split : Dialog
        data object PublicReply : Dialog
        data class QuotesRefused(val refusal: QuotesNotPublic) : Dialog
    }

    data class State(
        val content: String,
        val error: String? = null,
        val loading: Boolean = false,
        val hasDraft: Boolean = false,
        val privacy: PrivacyLevel,
        val aiUsage: AIUsage,
        val parentPrivacy: PrivacyLevel? = null,
        val parentOwned: Boolean = false,
        val useAgenticPrompt: Boolean,
        val useAutoGenerate: Boolean,
        val dialog: Dialog? = null,
        val pendingPaste: String? = null,
        /** An edit draft saved before the entry changed (#761), offered beside the form's text. */
        val olderDraft: Draft.OlderEdit? = null,
        val entryChangedAt: Instant? = null,
        /** The edit's Save was refused: the entry changed since the form was opened (#799). */
        val newerVersion: Boolean = false,
        /** The entry's text this edit form works on (sent as `base_content`). */
        val base: String,
        /** False while an edit form reads the entry and its draft: the editor waits. */
        val ready: Boolean,
    )

    val drafts = DraftAutosaver(
        app.api, config.edit?.nodeId, if (config.isEdit) null else config.parentId,
        config.edit?.initialContent, scope, debounceMs, intervalMs,
    )

    private val _state: MutableStateFlow<State>
    val state: StateFlow<State>

    var onSuccess: (NodeFormResult) -> Unit = {}

    /** The submit a dialog answer started; tests join it. */
    var dialogSubmit: Job? = null
        private set

    private var started = false
    private var privacyChosen = false
    private var aiUsageChosen = false
    private var splitAcknowledged = false
    private var pendingRegenerateTts: Boolean? = null
    /** The privacy and AI usage the edit form opened on; a Save that changes either asks whether replies follow. */
    var openedPrivacy: PrivacyLevel? = config.edit?.initialPrivacy
        private set
    var openedAIUsage: AIUsage? = config.edit?.initialAIUsage
        private set

    init {
        val user = app.user.value
        val remembers = !config.isEdit && config.parentId == null
        fun remembered(key: String): String? = if (remembers) prefs.string(key) else null
        val privacy = config.edit?.initialPrivacy
            ?: remembered(PrefKey.LAST_PRIVACY_LEVEL)?.let(::PrivacyLevel)
            ?: user?.defaultPrivacyLevel ?: PrivacyLevel.PRIVATE
        val aiUsage = config.edit?.initialAIUsage
            ?: if (config.aiUsageFromGlobalDefault) {
                user?.defaultAIUsage ?: AIUsage.OFF
            } else {
                remembered(PrefKey.LAST_AI_USAGE)?.let(::AIUsage) ?: user?.defaultAIUsage ?: AIUsage.OFF
            }
        fun persisted(key: String): Boolean = config.allowAgenticPrompt && (prefs.bool(key) ?: true)
        _state = MutableStateFlow(
            State(
                content = config.edit?.initialContent ?: "",
                privacy = privacy,
                aiUsage = aiUsage,
                useAgenticPrompt = persisted(PrefKey.AGENTIC_REPLY),
                useAutoGenerate = persisted(PrefKey.AUTO_GENERATE),
                base = config.edit?.initialContent ?: "",
                ready = !config.isEdit,
            ),
        )
        state = _state.asStateFlow()
    }

    // Properties the form and the tests read and set, as on the iPhone.

    var content: String
        get() = _state.value.content
        set(value) = _state.update { it.copy(content = value) }

    val error: String? get() = _state.value.error
    val loading: Boolean get() = _state.value.loading
    val hasDraft: Boolean get() = _state.value.hasDraft
    val dialog: Dialog? get() = _state.value.dialog
    val olderDraft: Draft.OlderEdit? get() = _state.value.olderDraft
    val parentPrivacy: PrivacyLevel? get() = _state.value.parentPrivacy
    val base: String get() = _state.value.base

    /** Fresh top-level entries remember the last privacy / AI usage (#63). */
    private val remembersChoices: Boolean get() = !config.isEdit && config.parentId == null

    var privacy: PrivacyLevel
        get() = _state.value.privacy
        set(value) {
            _state.update { it.copy(privacy = value) }
            if (remembersChoices) prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, value.raw)
        }

    var aiUsage: AIUsage
        get() = _state.value.aiUsage
        set(value) {
            _state.update { it.copy(aiUsage = value) }
            if (remembersChoices && !config.aiUsageFromGlobalDefault) prefs.setString(PrefKey.LAST_AI_USAGE, value.raw)
        }

    var useAgenticPrompt: Boolean
        get() = _state.value.useAgenticPrompt
        set(value) {
            _state.update { it.copy(useAgenticPrompt = value) }
            if (config.allowAgenticPrompt) prefs.setBool(PrefKey.AGENTIC_REPLY, value)
        }

    var useAutoGenerate: Boolean
        get() = _state.value.useAutoGenerate
        set(value) {
            _state.update { it.copy(useAutoGenerate = value) }
            if (config.allowAgenticPrompt) prefs.setBool(PrefKey.AUTO_GENERATE, value)
        }

    private val isOnline: Boolean get() = app.online.value

    /** Loads the draft and, for replies, the parent's settings. Call once. */
    suspend fun start() {
        if (started) return
        started = true
        coroutineScope {
            val draftLoad = async { drafts.load() }
            config.edit?.let { readCurrentEntry(it) }
            val parentId = config.parentId
            if (parentId != null && !config.isEdit) {
                config.parentPrivacy?.let { parentPrivacyChanged(it) }
                config.parentOwned?.let { owned -> _state.update { it.copy(parentOwned = owned) } }
                val parent = try {
                    ThreadModel.fetch(app.api, parentId)
                } catch (e: ApiError) {
                    null
                }
                if (parent != null) {
                    // An AI reply belongs to the user who asked for it.
                    val ownerId = if (parent.nodeType == NodeType.LLM) parent.parentUserId else parent.user?.id
                    val me = app.user.value?.id
                    _state.update { it.copy(parentOwned = ownerId != null && ownerId == me) }
                    parentPrivacyChanged(parent.privacyLevel)
                    // A None picked before this answer arrived stays None.
                    if (!aiUsageChosen) aiUsage = parent.replyAIUsage ?: parent.aiUsage
                }
            }
            draftLoad.await()
        }
        val draft = drafts.draft
        if (draft != null && draft.content.isNotEmpty()) {
            if (config.isEdit && draft.olderThanEntry) {
                // Saved before the entry changed: offered, never loaded over the newer text (#761).
                if (draft.content != base) {
                    _state.update {
                        it.copy(
                            olderDraft = Draft.OlderEdit(draft.id, draft.content, draft.updatedAt),
                            entryChangedAt = draft.entryUpdatedAt,
                        )
                    }
                }
            } else {
                _state.update { it.copy(content = draft.content, hasDraft = true) }
                // Typed after an older edit was offered, which is still kept (#766).
                val older = draft.olderDraft
                if (config.isEdit && older != null && older.content != draft.content) {
                    _state.update { it.copy(olderDraft = older, entryChangedAt = draft.entryUpdatedAt) }
                }
            }
        }
        _state.update { it.copy(ready = true) }
    }

    /** An edit form works on the entry as the server has it now (#799 review). Offline: the page's copy. */
    private suspend fun readCurrentEntry(edit: NodeFormConfig.Edit) {
        val fresh = try {
            ThreadModel.fetch(app.api, edit.nodeId)
        } catch (e: ApiError) {
            return
        }
        if (fresh.content != base) {
            val untouched = content == base
            _state.update { it.copy(content = if (untouched) fresh.content else it.content, base = fresh.content) }
            drafts.base = fresh.content
        }
        // A setting the person already changed here stays theirs (#797, #799 second review).
        if (!privacyChosen && privacy == openedPrivacy) privacy = fresh.privacyLevel
        openedPrivacy = fresh.privacyLevel
        if (!aiUsageChosen && aiUsage == openedAIUsage) aiUsage = fresh.aiUsage
        openedAIUsage = fresh.aiUsage
    }

    /**
     * The parent's privacy now: the reply takes it, unless the person chose
     * the reply's level themselves.
     */
    fun parentPrivacyChanged(level: PrivacyLevel) {
        if (config.parentId == null || config.isEdit) return
        _state.update { it.copy(parentPrivacy = level) }
        if (!privacyChosen) privacy = level
    }

    /** The person picked a level in the selector. */
    fun choosePrivacy(level: PrivacyLevel) {
        privacyChosen = true
        privacy = level
    }

    /** The person picked an AI usage in the selector. */
    fun chooseAIUsage(usage: AIUsage) {
        aiUsageChosen = true
        aiUsage = usage
    }

    /** The form left the screen: save the pending draft now. */
    fun formDisappeared() {
        scope.launch { drafts.suspend() }
    }

    fun formAppeared() = drafts.resume()

    /** Replying under someone else's public node: the reply is public (#228). */
    val lockPrivacy: Boolean
        get() = !config.isEdit && parentPrivacy == PrivacyLevel.PUBLIC && !_state.value.parentOwned

    val effectivePrivacy: PrivacyLevel get() = if (lockPrivacy) PrivacyLevel.PUBLIC else privacy

    /** "This reply will be public" asks first: a public reply under a public node. */
    val asksPublicReply: Boolean
        get() = !config.isEdit && parentPrivacy == PrivacyLevel.PUBLIC && effectivePrivacy == PrivacyLevel.PUBLIC

    /** A public or circles entry gets no automatic reply (2026-11-12): the toggle shows off and locked. */
    val autoGenerateLocked: Boolean get() = effectivePrivacy.isSharedWithOthers

    val autoGenerateOn: Boolean get() = useAutoGenerate && !autoGenerateLocked

    val showsAgenticToggles: Boolean
        get() = config.allowAgenticPrompt && !config.isEdit && config.parentId == null && !config.hidePowerFeatures &&
            aiUsage != AIUsage.OFF

    val canSubmit: Boolean get() = JsText.trim(content).isNotEmpty() && !loading && isOnline

    val sendLabel: String get() = if (loading) "Sending..." else "Send"

    // Typing

    /** The text changed (typing or paste). Mirrors the web's onChange/onPaste. */
    fun contentChanged(old: String, new: String) {
        // A paste that pushes the entry over the cap is intercepted; typing one character past it is left to Send.
        if (new.length > NODE_CHAR_CAP && new.length - old.length > 1) {
            if (config.isEdit || config.submitOverride != null) {
                _state.update {
                    it.copy(
                        content = old,
                        error = "Pasting this would make the entry ${JsText.localeNumber(new.length)} characters — " +
                            "above the ${JsText.localeNumber(NODE_CHAR_CAP)}-character limit.",
                    )
                }
                return
            }
            _state.update { it.copy(content = old, pendingPaste = new, dialog = Dialog.Split) }
            return
        }
        _state.update { it.copy(content = new) }
        if (JsText.trim(new).isNotEmpty()) {
            // With an older edit on offer the server saves this in a row of its own (#766).
            drafts.save(new)
            _state.update { it.copy(hasDraft = true) }
        }
    }

    fun discardDraft() {
        val older = olderDraft
        scope.launch { if (older != null) drafts.deleteOwn(older.id) else drafts.delete() }
        _state.update { it.copy(hasDraft = false, content = if (config.isEdit) it.base else "") }
    }

    /** "Use my edit" is offered while the form still shows the entry's text: it never replaces text typed here. */
    val canUseOlderDraft: Boolean
        get() = olderDraft != null && content == (if (config.isEdit) base else "")

    /** "Use my edit": the older edit becomes the form's text; its older row goes once that save landed. */
    fun useOlderDraft() {
        val older = olderDraft
        if (!canUseOlderDraft || older == null) return
        _state.update { it.copy(olderDraft = null, content = older.content, hasDraft = true) }
        drafts.save(older.content)
        scope.launch {
            drafts.flush()
            if (!drafts.hasPendingChanges) drafts.deleteRow(older.id)
        }
    }

    /** "Discard": only the older edit's row goes; the form's text stays. */
    fun discardOlderDraft() {
        val older = olderDraft ?: return
        _state.update { it.copy(olderDraft = null) }
        scope.launch { drafts.deleteRow(older.id) }
    }

    // Dialog answers

    fun cancelDialog() = _state.update { it.copy(dialog = null) }

    fun answerTts(regenerate: Boolean) {
        dialogSubmit = scope.launch { submit(regenerateTts = regenerate) }
    }

    fun answerScope(applyToReplies: Boolean) {
        dialogSubmit = scope.launch { submit(regenerateTts = pendingRegenerateTts, applyToReplies = applyToReplies) }
    }

    fun answerPublicReply() {
        dialogSubmit = scope.launch { submit(publicConfirmed = true) }
    }

    /** "Don't show this again" on the public-reply question. */
    fun acknowledgePublicReplies() = prefs.setString(PrefKey.PUBLIC_REPLY_ACK, "true")

    fun confirmSplit() {
        splitAcknowledged = true
        val paste = _state.value.pendingPaste
        if (paste != null) {
            _state.update { it.copy(dialog = null, content = paste, hasDraft = true, pendingPaste = null) }
            drafts.save(paste)
        } else {
            dialogSubmit = scope.launch { submit(splitConfirmed = true) }
        }
    }

    fun cancelSplit() = _state.update { it.copy(dialog = null, pendingPaste = null) }

    /** A quoted entry tapped in "Not public yet": its page opens; a form in a sheet closes the sheet first. */
    fun openQuoted(id: Int) {
        _state.update { it.copy(dialog = null) }
        val leave = config.leaveForNode
        if (leave == null) {
            openNode(id)
            return
        }
        scope.launch {
            delay(300)
            leave()
            openNode(id)
        }
    }

    // Submit

    /** The Send button: the submit runs in the form's scope, so leaving the screen does not cancel it. */
    fun launchSubmit() {
        if (!canSubmit) return
        scope.launch { submit() }
    }

    suspend fun submit(
        regenerateTts: Boolean? = null,
        splitConfirmed: Boolean = false,
        publicConfirmed: Boolean = false,
        applyToReplies: Boolean? = null,
    ) {
        val edit = config.edit
        val s = _state.value
        if (JsText.trim(s.content).isEmpty()) {
            _state.update { it.copy(dialog = null, error = "Content is required.") }
            return
        }
        if (edit != null && edit.hasGeneratedTTS && regenerateTts == null && s.content != s.base) {
            _state.update { it.copy(dialog = Dialog.Tts) }
            return
        }
        if (edit != null && edit.hasChildren && applyToReplies == null &&
            ((openedPrivacy != null && s.privacy != openedPrivacy) || (openedAIUsage != null && s.aiUsage != openedAIUsage))
        ) {
            pendingRegenerateTts = regenerateTts
            _state.update { it.copy(dialog = Dialog.Scope) }
            return
        }
        if (s.content.length > NODE_CHAR_CAP) {
            if (edit != null || config.submitOverride != null) {
                _state.update {
                    it.copy(
                        dialog = null,
                        error = "This entry is ${JsText.localeNumber(s.content.length)} characters — above the " +
                            "${JsText.localeNumber(NODE_CHAR_CAP)}-character limit. Please move part of it into separate entries.",
                    )
                }
                return
            }
            if (!splitAcknowledged && !splitConfirmed) {
                _state.update { it.copy(dialog = Dialog.Split) }
                return
            }
        }
        if (asksPublicReply && !publicConfirmed && prefs.string(PrefKey.PUBLIC_REPLY_ACK) != "true") {
            _state.update { it.copy(dialog = Dialog.PublicReply) }
            return
        }

        _state.update { it.copy(dialog = null, loading = true, error = null, newerVersion = false) }
        try {
            val result = send(regenerateTts, applyToReplies)
            _state.update { it.copy(loading = false) }
            onSuccess(result)
        } catch (e: CancellationException) {
            _state.update { it.copy(loading = false) }
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(loading = false) }
            failed(e)
        }
    }

    private suspend fun failed(e: Exception) {
        val refusal = QuotesNotPublic.from(e)
        val apiError = e as? ApiError
        when {
            // Nothing was saved: the form keeps its text and settings.
            refusal != null -> _state.update { it.copy(dialog = Dialog.QuotesRefused(refusal)) }
            config.isEdit && apiError?.isContentChanged == true -> {
                // The entry changed since the form was opened (#799): the text stays here and in a draft.
                _state.update { it.copy(newerVersion = true, error = NEWER_ENTRY_EDIT_MESSAGE) }
                if (content != base) {
                    drafts.save(content)
                    drafts.flush()
                    _state.update { it.copy(hasDraft = true) }
                }
            }
            apiError != null -> _state.update { it.copy(error = apiError.userMessage("Error submitting form.")) }
            else -> _state.update { it.copy(error = e.message?.takeIf { m -> m.isNotEmpty() } ?: "Error submitting form.") }
        }
    }

    private suspend fun send(regenerateTts: Boolean?, applyToReplies: Boolean?): NodeFormResult {
        val api = app.api
        val privacyLevel = effectivePrivacy
        val s = _state.value

        // Custom submit (Text mode, Glean replies).
        val override = config.submitOverride
        if (override != null && !config.isEdit) {
            val result = override(NodeFormSubmission(s.content, config.parentId, privacyLevel, s.aiUsage))
            clearAfterSend()
            if (result.spendCapped) app.notifySpendBlocked(result.spendCapLiftsWithPayment)
            result.subscriptionMessage?.let { app.notifySubscriptionRequired(it) }
            val llmError = result.llmError
            if (llmError != null && !ThreadLength.isRefusal(result.llmErrorCode)) app.toasts.show(llmError, 10.0)
            return result
        }

        // Agentic top-level entry (Write New Entry with Agentic Reply on). An entry above the cap goes
        // here too: the server splits it and puts the reply under the last part.
        if (s.useAgenticPrompt && !config.isEdit && config.parentId == null && s.aiUsage != AIUsage.OFF) {
            val body = buildJsonObject {
                put("content", s.content)
                put("privacy_level", privacyLevel.raw)
                put("ai_usage", s.aiUsage.raw)
                put("auto_generate", autoGenerateOn)
            }
            val answer = api.post(ApiPath.TEXTMODE_START, body, TextmodeStartResponse::from)
            clearAfterSend()
            if (answer.spendCapped) app.notifySpendBlocked(answer.spendCapLiftsWithPayment)
            answer.subscriptionNotice?.let { app.notifySubscriptionRequired(it) }
            val llmError = answer.llmError
            if (llmError != null && !ThreadLength.isRefusal(answer.llmErrorCode)) app.toasts.show(llmError, 10.0)
            return NodeFormResult(
                id = answer.userNodeId, awaitLLM = answer.llmNodeId, userNodeId = answer.userNodeId,
                llmNodeId = answer.llmNodeId, tipId = answer.tipId, spendCapped = answer.spendCapped,
                llmError = answer.llmError, llmErrorCode = answer.llmErrorCode,
            )
        }

        val edit = config.edit
        if (edit != null) {
            val body = buildJsonObject {
                put("content", s.content)
                put("privacy_level", s.privacy.raw)
                put("ai_usage", s.aiUsage.raw)
                // The text the form was opened on (#799): saved only while it is still the entry's text.
                put("base_content", s.base)
                if (edit.detachPrompt && s.content != s.base) put("detach_prompt", true)
                if (regenerateTts == true) put("regenerate_tts", true)
                if (applyToReplies == true) put("apply_to_descendants", true)
            }
            val answer = api.put(ApiPath.node(edit.nodeId), body, NodeUpdateResponse::from)
            clearAfterSend()
            return NodeFormResult(
                id = answer.node.id, editedNode = answer.node, descendantsUpdated = answer.descendantsUpdated,
                keptFromTrain = answer.keptFromTrain, privacy = answer.node.privacyLevel,
            )
        }

        val body = buildJsonObject {
            put("content", s.content)
            put("privacy_level", privacyLevel.raw)
            put("ai_usage", s.aiUsage.raw)
            config.parentId?.let { put("parent_id", it) }
        }
        val created = api.post(ApiPath.NODES, body, NodeCreateResponse::from)
        clearAfterSend()
        app.signals.postNodeCreated(created.id)

        // Auto-generate without Agentic Reply (Write New Entry only). A long entry is a chain of parts: the
        // reply goes under the last one. The request says it is automatic: the server refuses it (409
        // `auto_generate_off`) under a shared entry, which just means no reply.
        val entryPrivacy = created.privacyLevel ?: privacyLevel
        if (autoGenerateOn && !entryPrivacy.isSharedWithOthers && config.allowAgenticPrompt && config.parentId == null &&
            s.aiUsage != AIUsage.OFF && !s.useAgenticPrompt
        ) {
            try {
                val reply = api.post(
                    ApiPath.nodeLLM(created.tipId ?: created.id),
                    buildJsonObject {
                        put("source_mode", "textmode")
                        put("auto_generate", true)
                    },
                    LLMRequestResponse::from,
                )
                return NodeFormResult(id = reply.nodeId, awaitLLM = reply.nodeId, tipId = created.tipId, privacy = entryPrivacy)
            } catch (e: ApiError) {
                // No subscription (#438): the banner says it, with no toast beside it.
                if (e !is ApiError.SubscriptionRequired) LLMRequestError.toastMessage(e)?.let { app.toasts.show(it, 8.0) }
            }
        }
        return NodeFormResult(id = created.id, tipId = created.tipId, privacy = entryPrivacy)
    }

    /** A successful send deletes the place's drafts, an older edit on offer included (#761). */
    private suspend fun clearAfterSend() {
        if (config.isEdit) {
            // Only the rows this form showed: another device's unsaved edit stays (#799 review).
            drafts.deleteShown(olderDraft?.id)
        } else {
            drafts.delete()
        }
        _state.update { it.copy(hasDraft = false, olderDraft = null) }
    }

    companion object {
        /** What the form says when its Save was refused for a newer version (#799). */
        const val NEWER_ENTRY_EDIT_MESSAGE =
            "There's a newer version of this entry, so your edit wasn't saved. Your text is still here: copy it, " +
                "go back and open the entry again, then apply your changes to the newer version."

        /** The split dialog's count: N = max(2, ⌈length / 100,000⌉). */
        fun splitParts(count: Int): Int = maxOf(2, (count + NODE_CHAR_CAP - 1) / NODE_CHAR_CAP)

        /** The words above the older edit's text. */
        fun olderDraftNotice(
            older: Draft.OlderEdit,
            entryChangedAt: Instant?,
            formShowsNewerText: Boolean,
            zone: ZoneId = ZoneId.systemDefault(),
        ): String {
            val saved = LooreDateFormat.dateTime(older.updatedAt, zone = zone)
            val changed = entryChangedAt?.let { " (${LooreDateFormat.dateTime(it, zone = zone)})" } ?: ""
            return (if (saved.isEmpty()) "Your unsaved edit." else "Your unsaved edit from $saved.") +
                " The entry changed after it$changed, so the form shows " +
                (if (formShowsNewerText) "what you typed since." else "the entry as it is now.")
        }
    }
}
