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
import org.loore.core.audio.DictationController
import org.loore.core.audio.DictationPermissions
import org.loore.core.audio.RecordingDevice
import org.loore.core.model.AIUsage
import org.loore.core.model.AccountAI
import org.loore.core.model.CirclesWording
import org.loore.core.model.Draft
import org.loore.core.model.LLMRequestError
import org.loore.core.model.LLMRequestResponse
import org.loore.core.model.NODE_CHAR_CAP
import org.loore.core.model.NodeAudience
import org.loore.core.model.NodeCreateResponse
import org.loore.core.model.NodeDetail
import org.loore.core.model.NodeType
import org.loore.core.model.NodeUpdateResponse
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.QuotesNotPublic
import org.loore.core.model.SaveAsNodeResponse
import org.loore.core.model.TextmodeStartResponse
import org.loore.core.model.ThreadLength
import org.loore.core.model.isContentChanged
import org.loore.core.model.isSharedWithOthers
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.net.Poller
import org.loore.core.state.AppState
import org.loore.core.state.DevicePrefs
import org.loore.core.state.PrefKey
import org.loore.core.state.SendKeys
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat
import org.loore.core.voice.StreamingSessionStatus
import org.loore.core.voice.StreamingStatus
import java.time.Instant
import java.time.ZoneId

/** What the host passes to a writing form (web `NodeForm` props). */
data class NodeFormConfig(
    val parentId: Int? = null,
    /** The parent's privacy as the host shows it now (a reply). */
    val parentPrivacy: PrivacyLevel? = null,
    /** What a reply under the parent starts with, as the host has it now (`reply_ai_usage`, else the parent's own). */
    val replyAIUsage: AIUsage? = null,
    /** The parent is the viewer's own, as the host knows it; the form's own request for the parent replaces it. */
    val parentOwned: Boolean? = null,
    /** Who reads the shared thread the reply goes into, as the host shows it (Circles); replaced the same way. */
    val parentAudience: NodeAudience? = null,
    val edit: Edit? = null,
    val hidePowerFeatures: Boolean = false,
    val compact: Boolean = false,
    val placeholder: String? = null,
    /** The Write New Entry form: Agentic Reply and Auto-generate toggles. */
    val allowAgenticPrompt: Boolean = false,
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
    /** Goes along as `send_key`: Send pressed again after a lost answer gets the entry that is there (#1008). */
    val sendKey: String,
    /** A recorded transcript: the streaming draft becomes the entry (`save-as-node`). */
    val streamingSessionId: String? = null,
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
    /** The server's sentence about why. */
    val keptFromTrainMessage: String? = null,
    val spendCapped: Boolean = false,
    val spendCapLiftsWithPayment: Boolean = false,
    /** The day the cap resets, from the answer. */
    val spendCapLiftsOn: Instant? = null,
    /** A free period's cap: the server's sentence, from the answer. */
    val spendCapFreePeriodMessage: String? = null,
    val llmError: String? = null,
    val subscriptionMessage: String? = null,
    val llmErrorCode: String? = null,
    /** The saved entry's privacy: a public or circles entry gets no automatic reply from the host. */
    val privacy: PrivacyLevel? = null,
    /** The press's key, for a host that asks for the reply itself (`AskOnce`). */
    val sendKey: String? = null,
)

/**
 * The writing form's state and its submit decision tree (port of
 * `NodeFormModel.swift`, the web's `NodeForm.handleSubmit`): typed text,
 * dictation ([dictation], saved with `save-as-node`) and recovered
 * recordings (a draft with stored chunks). Audio files are not built on
 * Android yet (the picker needs a device to verify).
 *
 * Privacy and AI usage go to the server exactly as the selectors show them;
 * nothing is sent before the person presses Send, except the draft of what
 * they typed with the settings they chose for it (`/api/drafts/`, private to
 * them) and, after they tap the microphone, the recording for its transcript.
 *
 * The privacy and AI usage chosen by hand belong to the draft (A.245): they
 * are saved with it ([saveDraft], at once: [saveChoice]; while a recording's
 * text is still to come, with the recording's draft: [RecordingSettings]) and
 * stand in the form again when it is opened again ([takeSettings]). Send
 * ends both, and so does Discard draft, unless a recording's text is still to
 * come: then they are for that. What was not chosen is the form's own start: the
 * account's defaults, the thread's or the entry's settings, as they are then.
 * Without craft mode the form shows its selectors only for such a draft
 * ([showsSelectors]).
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
    /** Makes the form's dictation (the app's audio); null: no microphone button (tests, previews). */
    makeDictation: (() -> DictationController)? = null,
    /** Recovered audio: `/status` every 3 s for up to 5 minutes (tests shorten them). */
    private val recoveryPoll: Poller.Options =
        Poller.Options(intervalMs = 3_000, maxDurationMs = 5L * 60 * 1000, maxConsecutiveErrors = 1),
) {
    sealed interface Dialog {
        data object Tts : Dialog
        data object Scope : Dialog
        data object Split : Dialog
        data object PublicReply : Dialog
        /** A reply in a shared thread (Circles): the people who will see it, by name. */
        data object SharedReply : Dialog
        data object Discard : Dialog
        data class QuotesRefused(val refusal: QuotesNotPublic) : Dialog
    }

    data class State(
        val content: String,
        val error: String? = null,
        val loading: Boolean = false,
        val hasDraft: Boolean = false,
        val privacy: PrivacyLevel,
        val aiUsage: AIUsage,
        /** The draft in the form brought a privacy or AI usage chosen by hand. */
        val draftHasSettings: Boolean = false,
        val parentPrivacy: PrivacyLevel? = null,
        val parentOwned: Boolean = false,
        /** Who reads the shared thread this reply goes into, or the entry this form edits (Circles). */
        val audience: NodeAudience? = null,
        /** The server answered about that node: without an [audience] no other user reads it. */
        val audienceRead: Boolean = false,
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
        /** Set when a recording's transcript is in the form (Send saves it through `save-as-node`). */
        val streamingSessionId: String? = null,
        /** The dictation runs, from the record tap to its transcript: Send waits. */
        val isRecording: Boolean = false,
        /** "Transcribing recovered audio...": a draft's stored chunks are being transcribed. */
        val isRecoveringAudio: Boolean = false,
    )

    val drafts = DraftAutosaver(
        app.api, config.edit?.nodeId, if (config.isEdit) null else config.parentId,
        config.edit?.initialContent, scope, debounceMs, intervalMs,
    )

    /** The dictation, or the recovered recording, whose text is still to come. */
    private val recordingSettings = RecordingSettings(app.api, scope, intervalMs)

    private val _state: MutableStateFlow<State>
    val state: StateFlow<State>

    var onSuccess: (NodeFormResult) -> Unit = {}

    /** The submit a dialog answer started; tests join it. */
    var dialogSubmit: Job? = null
        private set

    private var started = false
    /** The text of this form's draft, as last queued or loaded; null while it has none. */
    private var draftText: String? = null
    private var privacyChosen = false
    private var aiUsageChosen = false
    private var splitAcknowledged = false
    private var pendingRegenerateTts: Boolean? = null
    /** The privacy and AI usage the edit form opened on; a Save that changes either asks whether replies follow. */
    var openedPrivacy: PrivacyLevel? = config.edit?.initialPrivacy
        private set
    var openedAIUsage: AIUsage? = config.edit?.initialAIUsage
        private set

    /** The AI usage is the account's default (not an edited entry's or a parent's). */
    private var aiUsageIsAccountDefault = false

    /** What a reply starts with, from the thread: as the host has it, then as the form has read it. */
    private var threadAIUsage: AIUsage? = null

    /** What the host last said of the entry above: its privacy, its readers, and what replies under it start with. */
    private var hostPrivacy: PrivacyLevel? = null
    private var hostAudience: NodeAudience? = null
    private var hostAIUsage: AIUsage? = null

    /**
     * A new top-level entry (not an edit, not a reply). It starts from the account's defaults, with or
     * without craft mode: the simple form sends them, and the full form's selectors start at them
     * (Peter, 2026-12-14: "the account defaults are always taken in this simplified view"; "in the craft
     * mode the visible settings should also be populated from account defaults, not from last setting
     * used"; web `NodeForm` 1526bf74), and keeps following them ([followAccountDefaults]). Nothing is
     * remembered from an earlier entry. An edit shows the entry's own settings; a reply follows the
     * thread it replies to ([start] reads the parent).
     */
    private val newEntry: Boolean = !config.isEdit && config.parentId == null

    /** Watches the account's defaults while the form is on screen ([formAppeared]). */
    private var defaultsWatch: Job? = null

    /**
     * The account's default privacy for this form. For a new entry, one it cannot be sent with
     * (Circles, set only through the API: `/api/textmode/start` refuses it) is not used: Private.
     */
    private fun accountPrivacy(user: org.loore.core.model.CurrentUser?): PrivacyLevel =
        sendable(user?.defaultPrivacyLevel ?: PrivacyLevel.PRIVATE)

    /** [level], or Private in place of one a new entry cannot be sent with. */
    private fun sendable(level: PrivacyLevel): PrivacyLevel =
        if (!newEntry || level in NEW_ENTRY_PRIVACY) level else PrivacyLevel.PRIVATE

    init {
        val user = app.user.value
        val privacy = config.edit?.initialPrivacy ?: accountPrivacy(user)
        val aiUsage = config.edit?.initialAIUsage
            ?: (user?.defaultAIUsage ?: AIUsage.OFF).also { aiUsageIsAccountDefault = true }
        fun persisted(key: String): Boolean = config.allowAgenticPrompt && (prefs.bool(key) ?: true)
        _state = MutableStateFlow(
            State(
                content = config.edit?.initialContent ?: "",
                privacy = privacy,
                aiUsage = aiUsage,
                audience = config.parentAudience,
                useAgenticPrompt = persisted(PrefKey.AGENTIC_REPLY),
                useAutoGenerate = persisted(PrefKey.AUTO_GENERATE),
                base = config.edit?.initialContent ?: "",
                ready = !config.isEdit,
            ),
        )
        state = _state.asStateFlow()
    }

    /**
     * The form's dictation (the iPhone's `StreamingMicButton` controller):
     * new entries and replies, not edits. It lives as long as the form, so a
     * rotation, a tab switch or a page pushed over the form keeps the
     * recording going; [leave] ends it when the form goes for good (#753).
     */
    val dictation: DictationController? = if (config.isEdit) null else makeDictation?.invoke()?.also { d ->
        d.callbacks = DictationController.Callbacks(
            started = ::dictationStarted,
            session = recordingSettings::named,
            transcript = ::dictationTranscript,
            finished = ::dictationFinished,
            failed = { message, refused ->
                if (message == null && !refused) {
                    recordingSettings.leave()
                    _state.update { it.copy(isRecording = false) }
                } else {
                    dictationFailed(message, refused)
                }
            },
        )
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
    val isRecording: Boolean get() = _state.value.isRecording
    val isRecoveringAudio: Boolean get() = _state.value.isRecoveringAudio

    /** Set when a recording's transcript is in the form: Send saves it through `save-as-node`. */
    var streamingSessionId: String?
        get() = _state.value.streamingSessionId
        set(value) = _state.update { it.copy(streamingSessionId = value) }

    var privacy: PrivacyLevel
        get() = _state.value.privacy
        set(value) = _state.update { it.copy(privacy = value) }

    var aiUsage: AIUsage
        get() = _state.value.aiUsage
        set(value) = _state.update { it.copy(aiUsage = value) }

    var useAgenticPrompt: Boolean
        get() = _state.value.useAgenticPrompt
        set(value) {
            _state.update { it.copy(useAgenticPrompt = value) }
            if (config.allowAgenticPrompt && !config.hidePowerFeatures) prefs.setBool(PrefKey.AGENTIC_REPLY, value)
        }

    var useAutoGenerate: Boolean
        get() = _state.value.useAutoGenerate
        set(value) {
            _state.update { it.copy(useAutoGenerate = value) }
            if (config.allowAgenticPrompt && !config.hidePowerFeatures) prefs.setBool(PrefKey.AUTO_GENERATE, value)
        }

    private val isOnline: Boolean get() = app.online.value

    /** Loads the draft and, for replies, the parent's settings. Call once. */
    suspend fun start() {
        if (started) return
        started = true
        // Read before the draft: an earlier press still under way (its page left, its sheet closed) can take the
        // draft and the key away while this form loads.
        val copyOfKey = if (config.isEdit) null else SendKeys.copy(config.parentId, prefs)
        coroutineScope {
            val draftLoad = async { drafts.load() }
            config.edit?.let { readCurrentEntry(it) }
            val parentId = config.parentId
            if (parentId != null && !config.isEdit) {
                config.parentPrivacy?.let { parentPrivacyChanged(it, config.parentAudience) }
                config.parentOwned?.let { owned -> _state.update { it.copy(parentOwned = owned) } }
                config.replyAIUsage?.let { replyAIUsageChanged(it) }
                val privacyBefore = hostPrivacy
                val audienceBefore = hostAudience
                val usageBefore = hostAIUsage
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
                    // Where the parent was edited on its page since the form asked, this answer is the older word.
                    if (hostPrivacy == privacyBefore && hostAudience == audienceBefore) {
                        _state.update { it.copy(audience = parent.audience, audienceRead = true) }
                        followPrivacy(parent.privacyLevel)
                    }
                    if (hostAIUsage == usageBefore) followThread(parent.replyAIUsage ?: parent.aiUsage)
                }
            }
            draftLoad.await()
        }
        // The key of a text that is no longer there (the app was ended while a saved entry's draft was being
        // deleted) must not meet the same words written anew. After a press in this form the key is its own.
        if (drafts.hasNone && ownSendKey == null) forgetSendKey()
        val draft = drafts.draft
        val chosenHere = privacyChosen || aiUsageChosen
        if (draft != null && draft.content.isNotEmpty()) {
            if (config.isEdit && draft.olderThanEntry) {
                // Saved before the entry changed: offered, never loaded over the newer text (#761).
                if (draft.content != base) {
                    _state.update {
                        it.copy(
                            olderDraft = Draft.OlderEdit(
                                draft.id, draft.content, draft.updatedAt, draft.privacyLevel, draft.aiUsage,
                            ),
                            entryChangedAt = draft.entryUpdatedAt,
                        )
                    }
                }
            } else {
                takeSettings(draft.privacyLevel, draft.aiUsage)
                draftText = draft.content
                _state.update { it.copy(content = draft.content, hasDraft = true) }
                // The text and its key belong together (#1008).
                if (ownSendKey == null) ownSendKey = copyOfKey
                // Typed after an older edit was offered, which is still kept (#766).
                val older = draft.olderDraft
                if (config.isEdit && older != null && older.content != draft.content) {
                    _state.update { it.copy(olderDraft = older, entryChangedAt = draft.entryUpdatedAt) }
                }
            }
        }
        _state.update { it.copy(ready = true) }
        // A recording left in this place's draft (a dictation the app lost) whose chunks are stored, not transcribed.
        val sid = draft?.sessionId
        if (sid != null && draft.hasStoredChunks) {
            takeSettings(draft.privacyLevel, draft.aiUsage)
            // Its row takes no typed text: until the transcript is here a choice goes to the recording alone.
            draftText = null
            recordingSettings.begin(sid)
            if (chosenHere) saveChoice()
            recoverAudio(sid)
        } else if (chosenHere) {
            // Chosen here before the draft arrived: saved with its text now.
            saveChoice()
        }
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
        _state.update { it.copy(audience = fresh.audience, audienceRead = true) }
        // A setting the person already changed here stays theirs (#797, #799 second review).
        if (!privacyChosen && privacy == openedPrivacy) privacy = fresh.privacyLevel
        openedPrivacy = fresh.privacyLevel
        if (!aiUsageChosen && aiUsage == openedAIUsage) aiUsage = fresh.aiUsage
        openedAIUsage = fresh.aiUsage
    }

    /**
     * The parent's privacy as its page has it now, and with Circles who reads the shared thread: a change of
     * it moves the reply's. The same value again (the page is drawn again) is no change: what the form has read
     * itself since then is newer.
     */
    fun parentPrivacyChanged(level: PrivacyLevel, audience: NodeAudience? = null) {
        if (config.parentId == null || config.isEdit) return
        if (level == hostPrivacy && audience == hostAudience) return
        hostPrivacy = level
        hostAudience = audience
        // Readers the page doesn't name are not known until the form reads the parent itself.
        _state.update { it.copy(audience = audience, audienceRead = false) }
        followPrivacy(level)
    }

    /** The parent's privacy now: the reply takes it, unless the person chose the reply's level themselves. */
    private fun followPrivacy(level: PrivacyLevel) {
        _state.update { it.copy(parentPrivacy = level) }
        if (!privacyChosen) privacy = level
    }

    /**
     * What a reply under the parent starts with, as the parent's page has it now: a change of it moves the
     * reply's AI usage as the parent's privacy moves the reply's.
     */
    fun replyAIUsageChanged(usage: AIUsage) {
        if (config.parentId == null || config.isEdit || usage == hostAIUsage) return
        hostAIUsage = usage
        followThread(usage)
    }

    /** The thread's AI usage for a reply, unless the person chose one here or with the draft. */
    private fun followThread(usage: AIUsage) {
        threadAIUsage = usage
        if (aiUsageChosen) return
        aiUsage = usage
        aiUsageIsAccountDefault = false
    }

    /** The person picked a level in the selector. */
    fun choosePrivacy(level: PrivacyLevel) {
        privacyChosen = true
        privacy = level
        saveChoice()
    }

    /** The person picked an AI usage in the selector. */
    fun chooseAIUsage(usage: AIUsage) {
        aiUsageChosen = true
        aiUsageIsAccountDefault = false
        aiUsage = usage
        saveChoice()
    }

    /**
     * What was chosen by hand for the draft whose text the form shows holds as if it had been chosen in this
     * form (the server answers what stands now); a choice already made here stays.
     */
    private fun takeSettings(level: PrivacyLevel?, usage: AIUsage?) {
        _state.update { it.copy(draftHasSettings = level != null || usage != null) }
        if (level != null && !privacyChosen) {
            privacyChosen = true
            privacy = sendable(level)
        }
        if (usage != null && !aiUsageChosen) {
            aiUsageChosen = true
            aiUsageIsAccountDefault = false
            aiUsage = usage
        }
    }

    /** What was chosen goes with the draft: the entry's, the thread's or the account's settings again, as they are now. */
    private fun forgetSettings() {
        privacyChosen = false
        aiUsageChosen = false
        _state.update { it.copy(draftHasSettings = false) }
        val user = app.user.value
        privacy = openedPrivacy ?: parentPrivacy ?: accountPrivacy(user)
        val own = openedAIUsage ?: threadAIUsage
        aiUsageIsAccountDefault = own == null
        aiUsage = own ?: user?.defaultAIUsage ?: AIUsage.OFF
    }

    /** Queues [text] with the settings chosen by hand for it. */
    private fun saveDraft(text: String = content) {
        draftText = text
        drafts.save(text, privacy.takeIf { privacyChosen }, aiUsage.takeIf { aiUsageChosen })
    }

    /**
     * A choice counts at once: it is saved with the draft's text, also when no letter follows it, and with a
     * recording whose text is still to come. While there is neither, the first text saved takes it along.
     */
    private fun saveChoice() {
        recordingSettings.save(privacy.takeIf { privacyChosen }, aiUsage.takeIf { aiUsageChosen })
        saveDraft(draftText ?: return)
        scope.launch { drafts.flush() }
    }

    /**
     * A new entry's form follows the account's defaults until the person picks a value by hand in it:
     * a form kept between visits (Text mode's, until it is sent) that the person did not change gets
     * the privacy and AI usage the account has now, so a default changed in Account in the meantime
     * reaches the entry, and Record opens once Default AI usage allows it. A value picked in the
     * selector stays, one that came with the draft too. Replies and edits are left alone.
     */
    fun followAccountDefaults(user: org.loore.core.model.CurrentUser? = app.user.value) {
        if (!newEntry || user == null) return
        val privacyNow = accountPrivacy(user)
        if (!privacyChosen && privacy != privacyNow) privacy = privacyNow
        if (!aiUsageChosen) {
            aiUsageIsAccountDefault = true
            if (aiUsage != user.defaultAIUsage) aiUsage = user.defaultAIUsage
        }
    }

    /** The form left the screen: save the pending draft now; the account's defaults are read again when it returns. */
    fun formDisappeared() {
        defaultsWatch?.cancel()
        defaultsWatch = null
        scope.launch { drafts.suspend() }
    }

    /** The form is on screen: the account's defaults now, and any change of them while it stays. */
    fun formAppeared() {
        drafts.resume()
        followAccountDefaults()
        if (newEntry && defaultsWatch == null) {
            defaultsWatch = scope.launch { app.user.collect { followAccountDefaults(it) } }
        }
    }

    /** Replying under someone else's public node: the reply is public (#228). */
    val lockPrivacy: Boolean
        get() = !config.isEdit && parentPrivacy == PrivacyLevel.PUBLIC && !_state.value.parentOwned

    /**
     * Circles is on for this account. The server names an entry's readers only then, so an answer that names them
     * counts too: the account's own data may be from before it was switched on.
     */
    val circlesOn: Boolean get() = app.capabilities.circlesEnabled || _state.value.audience != null

    /**
     * A reply in a shared thread: its people read it, as a reply in a public thread is public. The level is not the
     * writer's to choose (the web's rule; the server refuses any other). Also while the parent hasn't been read yet;
     * not under an entry at Circles that nobody was chosen for.
     */
    val repliesInSharedThread: Boolean
        get() = !config.isEdit && circlesOn && parentPrivacy == PrivacyLevel.CIRCLES &&
            _state.value.run { audience != null || !audienceRead }

    /** Who will see a reply in the shared thread, without the one writing it. Null: not known yet. Empty: all have left. */
    val sharedReplyReaders: List<String>? get() = _state.value.audience?.replyReaders(app.user.value?.username)

    /** Under the level Circles: who can read the entry. Null while Circles is off, when "coming soon" is true. */
    val circlesNote: String?
        get() {
            if (!circlesOn) return null
            val audience = _state.value.audience
            return when {
                repliesInSharedThread -> CirclesWording.threadNote(sharedReplyReaders)
                config.isEdit && audience?.isEntry == false -> CirclesWording.replyNote(sharedReplyReaders.orEmpty())
                else -> CirclesWording.entryNote(audience?.readers ?: if (_state.value.audienceRead) emptyList() else null)
            }
        }

    /**
     * "Send this reply?" names the people who will see it, once per thread after "Don't ask again" (web
     * `CircleReplyDialog`): also without craft mode, where no level is shown. Not when nobody is left to name.
     */
    private val asksSharedReply: Boolean
        get() = repliesInSharedThread && sharedReplyReaders?.isEmpty() != true && _state.value.audience?.let { prefs.string(sharedReplyKey(it)) } != "true"

    private fun sharedReplyKey(audience: NodeAudience) =
        "${PrefKey.CIRCLE_REPLY_ACK}_${app.user.value?.id}_${audience.entryId}"

    val effectivePrivacy: PrivacyLevel
        get() = if (lockPrivacy) PrivacyLevel.PUBLIC else if (repliesInSharedThread) PrivacyLevel.CIRCLES else privacy

    /** "This reply will be public" asks first: a public reply under a public node. */
    val asksPublicReply: Boolean
        get() = !config.isEdit && parentPrivacy == PrivacyLevel.PUBLIC && effectivePrivacy == PrivacyLevel.PUBLIC

    /** A public or circles entry gets no automatic reply (2026-11-12): the toggle shows off and locked. */
    val autoGenerateLocked: Boolean get() = effectivePrivacy.isSharedWithOthers

    val autoGenerateOn: Boolean get() = useAutoGenerate && !autoGenerateLocked

    /**
     * The privacy and AI usage selectors: without craft mode only for a draft that brought one of the two chosen
     * by hand, until Discard draft or Send, so that the person sees what will be used and can change it.
     */
    val showsSelectors: Boolean get() = !config.hidePowerFeatures || _state.value.draftHasSettings

    val showsAgenticToggles: Boolean
        get() = config.allowAgenticPrompt && !config.isEdit && config.parentId == null && !config.hidePowerFeatures && aiOn

    /**
     * The account's Default AI usage is None (Peter, 2026-12-14: "account ai usage None means no AI
     * requests go out"): nothing this form sends goes to a model, whatever the entry is marked. A new
     * entry takes the account's None ([followAccountDefaults]); a reply keeps its thread's setting and an
     * edit the entry's own mark, so the thread works again once the account allows AI.
     */
    val accountAIOff: Boolean get() = AccountAI.off(app.user.value?.defaultAIUsage)

    /** Whether this entry's text may go to a model: its own AI usage and the account's. Record and the reply toggles follow it. */
    val aiOn: Boolean get() = aiUsage != AIUsage.OFF && !accountAIOff

    val canSubmit: Boolean get() = JsText.trim(content).isNotEmpty() && !loading && isOnline && !isRecording

    /**
     * Why Record is unavailable (the web's tooltip, #62). Without the AI usage
     * control ([showsSelectors]) it names a place the person can reach: Account's
     * Default AI usage when the None is the account's default, else craft mode.
     */
    val audioDisabledReason: String?
        get() = when {
            // With the account set to None the Account page's setting is the one that matters, also in
            // the full form (choosing Chat here would not help).
            accountAIOff -> AI_OFF_REASON_ACCOUNT
            aiUsage == AIUsage.OFF -> when {
                showsSelectors -> AI_OFF_REASON
                aiUsageIsAccountDefault -> AI_OFF_REASON_ACCOUNT
                else -> AI_OFF_REASON_CRAFT
            }
            !isOnline -> "You're offline — reconnect to record or upload audio."
            isRecording -> "Finish the current recording first."
            else -> null
        }

    /**
     * Without the privacy control ([showsSelectors]), a new entry that will not
     * be private says so near Send (Peter, 2026-12-11). Only Public can be
     * sent from there: an account default of Circles falls back (see `init`).
     */
    val hiddenPrivacyNotice: String?
        get() = if (!showsSelectors && !config.isEdit && config.parentId == null && effectivePrivacy == PrivacyLevel.PUBLIC) {
            PUBLIC_ENTRY_NOTICE
        } else {
            null
        }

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
            saveDraft(new)
            _state.update { it.copy(hasDraft = true) }
        } else {
            forgetSendKey()
        }
    }

    /** "Discard draft": asks first for a text longer than [ASK_BEFORE_DISCARD_CHARS]. */
    fun discardPressed() {
        if (JsText.trim(_state.value.content).length > ASK_BEFORE_DISCARD_CHARS) {
            _state.update { it.copy(dialog = Dialog.Discard) }
        } else {
            discardDraft()
        }
    }

    fun answerDiscard() {
        cancelDialog()
        discardDraft()
    }

    fun discardDraft() {
        val older = olderDraft
        forgetSendKey()
        scope.launch { if (older != null) drafts.deleteOwn(older.id) else drafts.delete() }
        _state.update { it.copy(hasDraft = false, content = if (config.isEdit) it.base else "") }
        draftText = null
        // What was chosen is for the recording's text, if one is still to come.
        if (isRecording || isRecoveringAudio) return
        // A recording whose text was here goes with it: what is written next is a typed text.
        streamingSessionId = null
        recordingSettings.leave()
        forgetSettings()
    }

    /** "Use my edit" is offered while the form still shows the entry's text: it never replaces text typed here. */
    val canUseOlderDraft: Boolean
        get() = olderDraft != null && content == (if (config.isEdit) base else "")

    /** "Use my edit": the older edit becomes the form's text; its older row goes once that save landed. */
    fun useOlderDraft() {
        val older = olderDraft
        if (!canUseOlderDraft || older == null) return
        _state.update { it.copy(olderDraft = null, content = older.content, hasDraft = true) }
        takeSettings(older.privacyLevel, older.aiUsage)
        saveDraft()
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

    /** "Send reply" in a shared thread; [dontAskAgain]: for this thread and this account, on this phone. */
    fun answerSharedReply(dontAskAgain: Boolean = false) {
        if (dontAskAgain) _state.value.audience?.let { prefs.setString(sharedReplyKey(it), "true") }
        dialogSubmit = scope.launch { submit(readersNamed = true) }
    }

    fun confirmSplit() {
        splitAcknowledged = true
        val paste = _state.value.pendingPaste
        if (paste != null) {
            _state.update { it.copy(dialog = null, content = paste, hasDraft = true, pendingPaste = null) }
            saveDraft()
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
        readersNamed: Boolean = false,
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
            if (edit != null || (config.submitOverride != null && s.streamingSessionId == null)) {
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
        if (asksSharedReply && !readersNamed) {
            _state.update { it.copy(dialog = Dialog.SharedReply) }
            return
        }

        _state.update { it.copy(dialog = null, loading = true, error = null, newerVersion = false) }
        try {
            val result = send(regenerateTts, applyToReplies)
            _state.update { it.copy(loading = false) }
            if (!config.isEdit) app.markHasOwnEntries()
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
        // The recording is no longer open, and this press saved nothing (#1008): the server's words say that the
        // next Send saves the text, as a typed entry.
        if (apiError?.code == RECORDING_CLOSED_CODE) streamingSessionId = null
        when {
            // Nothing was saved: the form keeps its text and settings.
            refusal != null -> _state.update { it.copy(dialog = Dialog.QuotesRefused(refusal)) }
            config.isEdit && apiError?.isContentChanged == true -> {
                // The entry changed since the form was opened (#799): the text stays here and in a draft.
                _state.update { it.copy(newerVersion = true, error = NEWER_ENTRY_EDIT_MESSAGE) }
                if (content != base) {
                    saveDraft()
                    drafts.flush()
                    _state.update { it.copy(hasDraft = true) }
                }
            }
            apiError != null -> _state.update { it.copy(error = apiError.userMessage("Error submitting form.")) }
            else -> _state.update { it.copy(error = e.message?.takeIf { m -> m.isNotEmpty() } ?: "Error submitting form.") }
        }
    }

    /**
     * Goes along with every new entry, the same one until an answer says that the entry is saved: a press after
     * a lost answer gets the entry that is there (#1008, `docs/SEND-ONCE.md`). The server compares the text and
     * the settings, the form nothing.
     */
    private fun sendKey(): String = SendKeys.of(config.parentId, ownSendKey, prefs).also { ownSendKey = it }

    /**
     * This form's key: since its first press, or since it took the draft as its text. Another form at the same place
     * (Write New Entry beside Text mode, a reply open in two tabs) that is sent or discarded takes only the phone's
     * copy away.
     */
    private var ownSendKey: String? = null

    /** The entry is saved, the box was emptied or the draft discarded: what is written next is new. An edit has no key. */
    private fun forgetSendKey() {
        if (config.isEdit) return
        ownSendKey = null
        SendKeys.forget(config.parentId, prefs)
    }

    private suspend fun send(regenerateTts: Boolean?, applyToReplies: Boolean?): NodeFormResult {
        val api = app.api
        val privacyLevel = effectivePrivacy
        val s = _state.value

        // Custom submit (Text mode, Glean replies).
        val override = config.submitOverride
        if (override != null && !config.isEdit) {
            val result = override(
                NodeFormSubmission(s.content, config.parentId, privacyLevel, s.aiUsage, sendKey(), s.streamingSessionId),
            )
            clearAfterSend()
            streamingSessionId = null
            if (result.spendCapped) {
                app.notifySpendBlocked(result.spendCapLiftsWithPayment, result.spendCapLiftsOn, result.spendCapFreePeriodMessage)
            }
            result.subscriptionMessage?.let { app.notifySubscriptionRequired(it) }
            val llmError = result.llmError
            if (llmError != null && !ThreadLength.isRefusal(result.llmErrorCode)) app.toasts.show(llmError, 10.0)
            return result
        }

        // Agentic top-level entry (Write New Entry with Agentic Reply on). An entry above the cap goes
        // here too: the server splits it and puts the reply under the last part.
        if (s.useAgenticPrompt && !config.isEdit && s.streamingSessionId == null && config.parentId == null &&
            s.aiUsage != AIUsage.OFF && !accountAIOff
        ) {
            val body = buildJsonObject {
                put("content", s.content)
                put("privacy_level", privacyLevel.raw)
                put("ai_usage", s.aiUsage.raw)
                put("auto_generate", autoGenerateOn)
                put("send_key", sendKey())
            }
            val answer = api.post(ApiPath.TEXTMODE_START, body, TextmodeStartResponse::from)
            clearAfterSend()
            if (answer.spendCapped) {
                app.notifySpendBlocked(answer.spendCapLiftsWithPayment, answer.spendCapLiftsOn, answer.freePeriodCapMessage)
            }
            answer.subscriptionNotice?.let { app.notifySubscriptionRequired(it) }
            val llmError = answer.llmError
            if (llmError != null && !ThreadLength.isRefusal(answer.llmErrorCode)) app.toasts.show(llmError, 10.0)
            return NodeFormResult(
                id = answer.userNodeId, awaitLLM = answer.llmNodeId, userNodeId = answer.userNodeId,
                llmNodeId = answer.llmNodeId, tipId = answer.tipId, spendCapped = answer.spendCapped,
                llmError = answer.llmError, llmErrorCode = answer.llmErrorCode,
            )
        }

        // A recorded transcript: the streaming draft becomes the entry, with the
        // settings the form shows now (they can differ from the ones the recording started with).
        val sid = s.streamingSessionId
        if (sid != null && !config.isEdit) {
            val topLevelWithAI = config.parentId == null && s.aiUsage != AIUsage.OFF && !accountAIOff
            val key = sendKey()
            val body = buildJsonObject {
                put("content", s.content)
                put("privacy_level", privacyLevel.raw)
                put("ai_usage", s.aiUsage.raw)
                if (topLevelWithAI && s.useAgenticPrompt) put("agentic", true)
                if (topLevelWithAI && autoGenerateOn && config.allowAgenticPrompt) put("auto_generate", true)
                put("send_key", key)
                // Read together with the key only; the entry goes where the recording was made.
                config.parentId?.let { put("parent_id", it) }
            }
            val answer = api.post(ApiPath.streamingSaveAsNode(sid), body, SaveAsNodeResponse::from)
            clearAfterSend()
            streamingSessionId = null
            if (answer.spendCapped) {
                app.notifySpendBlocked(answer.spendCapLiftsWithPayment, answer.spendCapLiftsOn, answer.freePeriodCapMessage)
            }
            answer.subscriptionNotice?.let { app.notifySubscriptionRequired(it) }
            // Saved, but the reply was refused: say why, as the typed paths do (#747).
            // A thread too long for a reply shows the limit on the entry's page.
            val llmError = answer.llmError
            if (llmError != null && !ThreadLength.isRefusal(answer.llmErrorCode)) app.toasts.show(llmError, 10.0)
            return NodeFormResult(
                id = answer.id, awaitLLM = answer.llmNodeId, userNodeId = answer.userNodeId,
                llmNodeId = answer.llmNodeId, tipId = answer.tipId, spendCapped = answer.spendCapped,
                llmError = answer.llmError, llmErrorCode = answer.llmErrorCode,
                privacy = answer.privacyLevel ?: privacyLevel, sendKey = key,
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
                keptFromTrain = answer.keptFromTrain, keptFromTrainMessage = answer.keptFromTrainMessage,
                privacy = answer.node.privacyLevel,
            )
        }

        val key = sendKey()
        val body = buildJsonObject {
            put("content", s.content)
            put("privacy_level", privacyLevel.raw)
            put("ai_usage", s.aiUsage.raw)
            config.parentId?.let { put("parent_id", it) }
            put("send_key", key)
        }
        val created = api.post(ApiPath.NODES, body, NodeCreateResponse::from)
        clearAfterSend()
        app.signals.postNodeCreated(created.id)

        // Auto-generate without Agentic Reply (Write New Entry only). A long entry is a chain of parts: the
        // reply goes under the last one. The request says it is automatic: the server refuses it (409
        // `auto_generate_off`) under a shared entry, which just means no reply.
        val entryPrivacy = created.privacyLevel ?: privacyLevel
        if (autoGenerateOn && !entryPrivacy.isSharedWithOthers && config.allowAgenticPrompt && config.parentId == null &&
            s.aiUsage != AIUsage.OFF && !accountAIOff && !s.useAgenticPrompt
        ) {
            try {
                val tip = created.tipId ?: created.id
                val replyId = app.askOnce.ask(key, tip) {
                    val request = buildJsonObject {
                        put("source_mode", "textmode")
                        put("auto_generate", true)
                    }
                    api.post(ApiPath.nodeLLM(tip), request, LLMRequestResponse::from).nodeId
                }
                return NodeFormResult(id = replyId, awaitLLM = replyId, tipId = created.tipId, privacy = entryPrivacy)
            } catch (e: ApiError) {
                // No subscription (#438): the banner says it, with no toast beside it.
                if (e !is ApiError.SubscriptionRequired) LLMRequestError.toastMessage(e)?.let { app.toasts.show(it, 8.0) }
            }
        }
        return NodeFormResult(id = created.id, tipId = created.tipId, privacy = entryPrivacy, sendKey = key)
    }

    /** A successful send deletes the place's drafts, an older edit on offer included (#761). */
    private suspend fun clearAfterSend() {
        if (config.isEdit) {
            // Only the rows this form showed: another device's unsaved edit stays (#799 review).
            drafts.deleteShown(olderDraft?.id)
        } else {
            drafts.delete()
            // After the draft, never before it: ended in between, the app finds the draft with its key, or none and
            // then forgets the key ([start]).
            forgetSendKey()
        }
        draftText = null
        recordingSettings.leave()
        _state.update { it.copy(hasDraft = false, olderDraft = null) }
    }

    // Recovered audio (a draft with stored, untranscribed chunks)

    private suspend fun recoverAudio(sessionId: String) {
        _state.update { it.copy(isRecoveringAudio = true, streamingSessionId = sessionId) }
        try {
            try {
                app.api.send(ApiRequest.json("POST", ApiPath.streamingTranscribeRemaining(sessionId), null))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // 409: another device is recording it; 404: it is gone. What is chosen here from now on is not for it.
                if ((e as? ApiError)?.status in listOf(404, 409)) recordingSettings.leave() else recordingSettings.failed(effectivePrivacy, aiUsage)
                return
            }
            val outcome = Poller.run(
                recoveryPoll,
                fetch = { app.api.get(ApiPath.streamingStatus(sessionId), poll = true, read = StreamingSessionStatus::from) },
                isTerminal = { it.streamingStatus == StreamingStatus.COMPLETED || it.streamingStatus == StreamingStatus.FAILED },
                onUpdate = { status -> if (status.content.isNotEmpty()) _state.update { it.copy(content = status.content) } },
            )
            if (outcome !is Poller.Outcome.Finished || outcome.value.content.isEmpty()) {
                recordingSettings.failed(effectivePrivacy, aiUsage)
                return
            }
            recordingSettings.end()
            saveDraft(outcome.value.content)
            _state.update { it.copy(hasDraft = true) }
        } finally {
            _state.update { it.copy(isRecoveringAudio = false) }
        }
    }

    // Dictation (the iPhone's `StreamingMicButton` and the form's dictation hooks)

    /** The text before the recording started: the transcript goes after it, with a blank line. */
    private var preDictationContent = ""

    /**
     * The record button is greyed out: AI usage None, the entry's or the account's (transcription
     * needs AI access), or a send on its way.
     */
    val dictationDisabled: Boolean get() = loading || !aiOn

    /**
     * The record button: Record, Stop (or Resume after an interruption),
     * Retry after an error. The recording's draft starts with the settings the
     * form shows; Send saves the entry with the ones it shows then.
     */
    fun dictationPressed(permissions: DictationPermissions) {
        val d = dictation ?: return
        when (d.state) {
            DictationController.State.IDLE -> {
                // AI usage None (the entry's or the account's) never reaches transcription; offline, nothing could start.
                if (dictationDisabled || !isOnline) return
                d.start(config.parentId, effectivePrivacy.raw, aiUsage.raw, permissions)
            }
            DictationController.State.RECORDING -> if (d.isInterrupted) d.resume() else d.stop()
            DictationController.State.ERROR -> d.clearError()
            DictationController.State.INITIALIZING, DictationController.State.FINALIZING -> Unit
        }
    }

    fun dictationStarted() {
        preDictationContent = content
        recordingSettings.begin()
        _state.update { it.copy(isRecording = true) }
    }

    fun dictationTranscript(transcript: String) {
        val separator = if (preDictationContent.isNotEmpty() && transcript.isNotEmpty()) "\n\n" else ""
        content = preDictationContent + separator + transcript
    }

    fun dictationFinished(sessionId: String, transcript: String) {
        _state.update { it.copy(isRecording = false, loading = false) }
        dictationTranscript(transcript)
        streamingSessionId = sessionId
        recordingSettings.end()
        saveDraft()
        _state.update { it.copy(hasDraft = true) }
    }

    fun dictationFailed(message: String?, spendCapped: Boolean) {
        if (message == RecordingDevice.TAKEN_OVER_MESSAGE) recordingSettings.leave() else recordingSettings.failed(effectivePrivacy, aiUsage)
        _state.update {
            it.copy(isRecording = false, loading = false, error = if (spendCapped) it.error else message ?: "Streaming transcription failed")
        }
    }

    /**
     * The form went away for good (sent, its sheet closed, its page or Text
     * mode left the stacks): a dictation still recording is left for recovery
     * (#753); one finalizing finishes into the draft. The recording's live
     * text goes with it (the Voice page offers the recording), so a form kept
     * for its next visit (Text mode's) shows what was typed, as the iPhone's
     * form, made again from its draft, does.
     */
    fun leave() {
        defaultsWatch?.cancel()
        defaultsWatch = null
        val d = dictation ?: return
        val recording = d.state == DictationController.State.RECORDING
        d.leave()
        if (recording) content = preDictationContent
    }

    /** Sign-out: the dictation stops; a recording is left with its last segment kept (review 4, finding 4). */
    fun cancelDictation() {
        dictation?.signedOut()
    }

    companion object {
        /** 409 of `save-as-node`: the recording is no longer open and the press saved nothing (#1008). */
        const val RECORDING_CLOSED_CODE = "recording_closed"

        /** HEURISTIC (A.241): the web's `ASK_BEFORE_DISCARD_CHARS`. */
        const val ASK_BEFORE_DISCARD_CHARS = 200

        /**
         * The privacy levels every route a new top-level entry may go to takes:
         * `/api/textmode/start` takes private, anonymous and public, `POST /api/nodes/`
         * private, circles and public.
         */
        val NEW_ENTRY_PRIVACY: Set<PrivacyLevel> = setOf(PrivacyLevel.PRIVATE, PrivacyLevel.PUBLIC)

        /** The line near Send of a form without the privacy control when the entry will be public. */
        const val PUBLIC_ENTRY_NOTICE = "This entry will be public."

        const val AI_OFF_REASON = "Set AI Usage to Chat or Train to record or upload audio — transcription needs AI access."
        const val AI_OFF_REASON_ACCOUNT =
            "Set Default AI usage to Chat or Train in Account to record or upload audio — transcription needs AI access."
        const val AI_OFF_REASON_CRAFT =
            "This entry's AI usage is None. Turn on craft mode in More to choose Chat or Train and record or upload " +
                "audio — transcription needs AI access."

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
