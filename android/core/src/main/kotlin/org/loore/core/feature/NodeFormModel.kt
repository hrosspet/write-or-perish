package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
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
import org.loore.core.audio.LeftRecording
import org.loore.core.audio.RecordingOffer
import org.loore.core.model.AIUsage
import org.loore.core.model.AccountAI
import org.loore.core.model.ChosenSettings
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
import org.loore.core.state.AppState
import org.loore.core.state.DevicePrefs
import org.loore.core.state.PrefKey
import org.loore.core.state.SendKeys
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat
import org.loore.core.voice.InterruptedDraft
import java.time.Instant
import java.time.ZoneId
import java.util.UUID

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
    /** Which form this is, and which change of its text it sends (`docs/DRAFTS.md`): both go along with a recording. */
    val formKey: String? = null,
    val revision: Int = 0,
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
) {
    /** The entry that was saved. */
    val entryId: Int? get() = userNodeId ?: id
}

/**
 * One opening of a writing form: its state and its submit decision tree (port of
 * `NodeFormModel.swift`, the web's `NodeForm.handleSubmit`): typed text,
 * dictation ([dictation], saved with `save-as-node`) and a recording that
 * waits in this place ([offer]: the person is asked before its text comes into
 * the box, A.247). The text of a recording goes after what stands in the box
 * and never replaces what was typed or corrected meanwhile ([SpokenText]).
 * Audio files are not built on Android yet (the picker needs a device to
 * verify).
 *
 * What a person writes stays until they send or discard it (A.246, `docs/DRAFTS.md`). A draft of the place that comes
 * in after something was begun here is offered below ([arrived]). The answer to Send is for what was sent ([Sent]):
 * a form that holds something else by then stays open with it, this one or another at the place ([succeed]).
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
 * account's defaults, the thread's or the entry's settings, as they are then;
 * where the box has words of a recording, no more open than what they were
 * spoken under ([recorded], A.247), and for a text of another form no more open
 * than what it was written under ([writtenUnder]). Without craft mode the form
 * shows its selectors only for such a draft, such words and such a text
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
    private val leftRecording: LeftRecording = LeftRecording(app.api, app.recordingHooks),
    /** What closed forms could not save, kept for the session. */
    private val unsavedDrafts: UnsavedDrafts = UnsavedDrafts(app.api, scope, intervalMs, app.online),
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
        /** Words of a recording in the box, or what the text was written under, hold the settings stricter than the page's. */
        val stricterThanPage: Boolean = false,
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
        /** A draft of the place that isn't the form's text (#761, #1014), offered beside it. */
        val olderDraft: Draft.OlderEdit? = null,
        val entryChangedAt: Instant? = null,
        /** The edit's Save was refused: the entry changed since the form was opened (#799). */
        val newerVersion: Boolean = false,
        /** What was sent is saved, and the form stays open with what was changed since (#1014), until the next Send. */
        val savedMeanwhile: SavedMeanwhile? = null,
        /** The entry's text this edit form works on (sent as `base_content`). */
        val base: String,
        /** False while an edit form reads the entry and its draft: the editor waits. */
        val ready: Boolean,
        /** Set when a recording's transcript is in the form (Send saves it through `save-as-node`). */
        val streamingSessionId: String? = null,
        /** The dictation runs, from the record tap to its transcript: Send waits. */
        val isRecording: Boolean = false,
        /** The text of a recording on offer is on its way into the box: Send, Record and Discard draft wait. */
        val isRecoveringAudio: Boolean = false,
        /**
         * A recording that waits in this place (#389, A.247): left behind (the app was closed, the form went away),
         * or held by another tab or device that sends no audio. Shown as [offer].
         */
        val recordingOnOffer: InterruptedDraft? = null,
        val isDiscardingRecording: Boolean = false,
        /** What became of the last press at the offer, when it did not work. */
        val offerProblem: String? = null,
        /** What the server says about the recording whose text is in the box, or the form about a dictation's words. */
        val recordingNote: String? = null,
    ) {
        /** Not while another recording's text is in the box, or on its way: an entry has the audio of one. */
        val offer: RecordingOffer?
            get() = recordingOnOffer?.takeIf { !isRecording && !isRecoveringAudio && streamingSessionId == null }
                ?.let { RecordingOffer.of(it, inForm = true) }
    }

    /** What a Send saved while the form was changed: the entry, to look at it. */
    data class SavedMeanwhile(val entryId: Int?)

    val drafts = DraftAutosaver(
        app.api, config.edit?.nodeId, config.parentId, config.edit?.initialContent, scope, debounceMs, intervalMs, unsavedDrafts,
        app.recordingHooks, app.user.value?.id,
    )

    /** The dictation, or the recording taken at the offer, whose text is still to come. */
    private val recordingSettings = RecordingSettings(app.api, unsavedDrafts.choices, intervalMs)

    /** The recording whose text comes into the box, dictated here or on offer before. */
    private var spoken = SpokenText()

    /** What a press at the offer started; tests join it. */
    var offerJob: Job? = null
        private set

    /** Not offered again in this form ("Leave it there"). */
    private val leftThere = mutableSetOf<String>()

    /** A form kept for its next visit (Text mode's) left a recording behind: it is offered there then. */
    private var leftOneBehind = false

    private val _state: MutableStateFlow<State>
    val state: StateFlow<State>

    /** The entry is saved, and no form at the place holds anything else: the host goes on to it. */
    var onSuccess: (NodeFormResult) -> Unit = {}

    /** The entry is saved, and a form at the place stays open with another text: only what doesn't leave the page. */
    var onSavedMeanwhile: (NodeFormResult) -> Unit = {}

    /** The submit a dialog answer started; tests join it. */
    var dialogSubmit: Job? = null
        private set

    private var started = false

    /** When the person last changed something here ([UnsavedDrafts.moment]). */
    private var changedAt = 0L

    /** What was chosen by hand for the text: in this form, or brought by its draft. */
    private var chosen = ChosenSettings()

    /**
     * What the words of recordings in the box were spoken under; null while there are none. The form holds nothing
     * more open than that, also when what it starts with becomes more open meanwhile, unless the person chooses it.
     */
    private var recorded: ChosenSettings? = null

    /** A new entry's: the account's defaults as this form has last seen them. */
    private var seenDefaults: ChosenSettings? = null

    /** [chosen] and [recorded] as they were before words of the dictation that runs came into the box; null: none have. */
    private var withoutItsWords: Pair<ChosenSettings, ChosenSettings?>? = null
    private var splitAcknowledged = false
    private var pendingRegenerateTts: Boolean? = null
    /** The privacy and AI usage the edit form opened on; a Save that changes either asks whether replies follow. */
    var openedPrivacy: PrivacyLevel? = config.edit?.initialPrivacy
        private set
    var openedAIUsage: AIUsage? = config.edit?.initialAIUsage
        private set

    /** The AI usage is the account's default (not chosen, nor an edited entry's or a parent's). */
    private val aiUsageIsAccountDefault: Boolean get() = chosen.aiUsage == null && openedAIUsage == null && threadAIUsage == null

    /** What a reply starts with, from the thread: as the host has it, then as the form has read it. */
    private var threadAIUsage: AIUsage? = null

    /**
     * What the text was written under in another form ([Writing.under]): their pages can have different copies of the
     * entry. A new entry: also the account's defaults that were changed while the form held something
     * ([followAccountDefaults]). Where nothing was chosen by hand, it goes on with nothing more open.
     */
    private var writtenUnder: ChosenSettings? = null

    /** A reply or an edit: whether the form could read the entry itself; null: not known yet. */
    private var entryIsRead: Boolean? = null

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
        if (newEntry && user != null) seenDefaults = ChosenSettings(accountPrivacy(user), user.defaultAIUsage)
        val privacy = config.edit?.initialPrivacy ?: accountPrivacy(user)
        val aiUsage = config.edit?.initialAIUsage ?: user?.defaultAIUsage ?: AIUsage.OFF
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
            elsewhere = recordingSettings::leave,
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

    /** A recording's text is still coming into the box: nothing can be sent. */
    val isRecordingBusy: Boolean get() = isRecording || isRecoveringAudio
    val offer: RecordingOffer? get() = _state.value.offer

    /** Set when a recording's transcript is in the form: Send saves it through `save-as-node`. */
    var streamingSessionId: String?
        get() = _state.value.streamingSessionId
        internal set(value) = holdRecording(value)

    /** The form's text is this recording's; null: no recording's any more. */
    private fun holdRecording(sessionId: String?, note: String? = null) {
        _state.update { it.copy(streamingSessionId = sessionId, recordingNote = note) }
        drafts.holdRecording(sessionId, note)
    }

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
        unsavedDrafts.opened(atPlace)
        // Read before the draft: an earlier press still under way (its page left, its sheet closed) can take the
        // draft and the key away while this form loads.
        keyAtOpening = placeKey()
        coroutineScope {
            val entryRead = CompletableDeferred<Unit>()
            val opening = launch {
                drafts.open(entryRead) { hasBegun }?.let(::show)
                drafts.askUntilAnswered { found ->
                    entryRead.join()
                    // There was no connection when it opened: this page's copy of the entry can be an older one.
                    if (entryIsRead == false) entrysSettings()?.let(::startUnder)
                    arrived(found)
                }
            }
            config.edit?.let { readCurrentEntry(it) }
            entryRead.complete(Unit)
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
                entryIsRead = parent != null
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
            opening.join()
        }
        _state.update { it.copy(ready = true) }
    }

    /** What a reply or an edit starts with, as the server has it now; null: a new entry, or it doesn't say. */
    private suspend fun entrysSettings(): ChosenSettings? {
        val id = config.edit?.nodeId ?: config.parentId ?: return null
        return try {
            ThreadModel.fetch(app.api, id).let { ChosenSettings(it.privacyLevel, it.aiUsage.takeIf { config.isEdit } ?: it.replyAIUsage ?: it.aiUsage) }
        } catch (e: ApiError) {
            null
        }
    }

    /** Nothing more open than [now] any more, until this page's copy of the entry changes. */
    private fun startUnder(now: ChosenSettings) {
        entryIsRead = true
        val aiUsage = now.strictestWith(ChosenSettings(aiUsage = startAIUsage)).aiUsage
        if (config.isEdit) {
            openedPrivacy = now.strictestWith(ChosenSettings(openedPrivacy)).privacy
            openedAIUsage = aiUsage
        } else {
            _state.update { it.copy(parentPrivacy = now.strictestWith(ChosenSettings(it.parentPrivacy)).privacy) }
            threadAIUsage = aiUsage
        }
        showSettings()
    }

    /** Whether something was written here, or is on its way into the box or to the server: a draft doesn't take its place. */
    private val hasBegun: Boolean
        get() = isRecordingBusy || loading || streamingSessionId != null || (content.isNotBlank() && content != base)

    /**
     * What the server has at this place is in: it becomes the form's text. If something was begun here before that, or it
     * was written on an older version of the entry (#761), it is offered beside the form's text (#1014).
     */
    private fun arrived(found: DraftAutosaver.Found) {
        if (isClosed) return
        // The key of a text that is no longer there (the app was ended while a saved entry's draft was being
        // deleted) must not meet the same words written anew. After a press in this form the key is its own.
        if (found.none && ownSendKey == null) forgetSendKey()
        val recording = found.recording?.takeIf { it.sessionId !in leftThere && it.sessionId != streamingSessionId }
        _state.update { it.copy(recordingOnOffer = recording?.offeredHere()) }
        val draft = found.draft?.takeIf { it.content.isNotEmpty() } ?: return
        val isTyped = !isRecordingBusy && !loading && streamingSessionId == null && draft.content == content
        when {
            config.isEdit && draft.olderThanEntry -> offer(draft)
            hasBegun && !isTyped -> if (keepsOneDraft(draft)) showBefore(draft) else offer(draft)
            else -> {
                drafts.hold(draft)
                show(draft)
                draft.olderDraft?.let { offer(it.asDraft().copy(entryUpdatedAt = draft.entryUpdatedAt)) }
            }
        }
    }

    private fun offer(draft: Draft) {
        // An edit of the present text can have that text, with other settings.
        if (draft.content == content || (draft.olderThanEntry && draft.content == base)) return
        _state.update { it.copy(olderDraft = draft.asOlder(), entryChangedAt = draft.entryUpdatedAt) }
    }

    /** A server from before has one draft for a new entry or a reply: the next save goes over it, so it has to be in the box. */
    private fun keepsOneDraft(draft: Draft): Boolean = draft.version == null && !config.isEdit && !loading &&
        !isRecoveringAudio && streamingSessionId == null && (draft.sessionId == null || !isRecording)

    /** Both are in the box: the [draft], and after it what was begun here. */
    private fun showBefore(draft: Draft) {
        takeKey()
        val whole = if (isRecording) spoken.putBefore(draft.content, content) else SpokenText().putBefore(draft.content, content)
        val its = draft.newest(draft.chosen).allowedHere
        chosen = chosen.strictestWith(its)
        _state.update { it.copy(content = whole, hasDraft = true, draftHasSettings = !its.isEmpty) }
        if (draft.sessionId == null) {
            showSettings()
        } else {
            holdRecording(draft.sessionId, draft.note)
            takeRecorded(draft.itsRecording)
        }
        saveDraft(atOnce = true)
    }

    /**
     * As the form offers it. Where a server from before leaves its settings out, they are no stricter than what a new
     * text starts with: they are what is known of it here, else what the form starts with now.
     */
    private fun InterruptedDraft.offeredHere(): InterruptedDraft {
        val known = recordingSettings.knows(sessionId) ?: _state.value.recordingOnOffer?.takeIf { it.sessionId == sessionId }?.settings
        return copy(settings = unsavedDrafts.choices.newest(sessionId, settings).after(known ?: startsAt))
    }

    /** One whose text did not come waits on offer with what was chosen for it here. */
    private fun InterruptedDraft.asKnown(): InterruptedDraft = recordingSettings.knows(sessionId)?.let { copy(settings = it) } ?: this

    /**
     * A draft that the form has now ([DraftAutosaver.hold]) is its text, with what was chosen for it. That of a
     * finished recording keeps its session, so that Send makes the entry of it, with its audio (A.247).
     */
    private fun show(draft: Draft) {
        takeKey()
        _state.update {
            it.copy(content = draft.content, hasDraft = true, streamingSessionId = draft.sessionId, recordingNote = draft.note)
        }
        val chosenHere = chosen
        writtenUnder = drafts.writing.under
        takeSettings(draft)
        if (newEntry) drafts.holdUnder(startsAt)
        // Chosen here before the draft was in, or not at its recording yet: saved with its text now.
        if (chosenHere.strictestWith(draft.newest(draft.chosen)) != draft.chosen) saveChoice()
    }

    /** An edit form works on the entry as the server has it now (#799 review). Offline: the page's copy. */
    private suspend fun readCurrentEntry(edit: NodeFormConfig.Edit) {
        val fresh = try {
            ThreadModel.fetch(app.api, edit.nodeId)
        } catch (e: ApiError) {
            entryIsRead = false
            return
        }
        if (fresh.editText != base) {
            val untouched = content == base
            _state.update { it.copy(content = if (untouched) fresh.editText else it.content, base = fresh.editText) }
            drafts.base = fresh.editText
        }
        _state.update { it.copy(audience = fresh.audience, audienceRead = true) }
        // A setting the person already changed here stays theirs (#797, #799 second review).
        openedPrivacy = fresh.privacyLevel
        openedAIUsage = fresh.aiUsage
        entryIsRead = true
        showSettings()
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
        showSettings()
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
        showSettings()
    }

    /** The person picked a level in the selector. */
    fun choosePrivacy(level: PrivacyLevel) = choose(ChosenSettings(privacy = level))

    /** The person picked an AI usage in the selector. */
    fun chooseAIUsage(usage: AIUsage) = choose(ChosenSettings(aiUsage = usage))

    /** A choice counts for all of the text, and for the recording whose text is still to come (A.245). */
    private fun choose(setting: ChosenSettings) {
        changedAt = unsavedDrafts.moment()
        chosen = setting.after(chosen)
        showSettings()
        recordingSettings.choose(setting, held = streamingSessionId)
        _state.update { it.copy(recordingOnOffer = it.recordingOnOffer?.asKnown()) }
        saveChoice()
    }

    /** What the selectors show, and what Send takes. */
    private fun showSettings() {
        val atMost = startsAt.strictestWith(recorded)
        _state.update {
            it.copy(
                privacy = chosen.privacy ?: atMost.privacy?.let(::sendable) ?: it.privacy,
                aiUsage = chosen.aiUsage ?: atMost.aiUsage ?: it.aiUsage,
                stricterThanPage = atMost != thePages,
            )
        }
    }

    /**
     * What was chosen by hand for the draft whose text the form shows holds as if it had been chosen in this
     * form (the server answers what stands now). A choice already made here was made for something else: it stays
     * where it is stricter, or where the draft has none.
     */
    private fun takeSettings(draft: Draft) {
        val its = draft.newest(draft.chosen).allowedHere
        chosen = chosen.strictestWith(its)
        recorded = null
        _state.update { it.copy(draftHasSettings = !its.isEmpty) }
        if (draft.sessionId == null) showSettings() else takeRecorded(draft.itsRecording)
    }

    private val ChosenSettings.allowedHere: ChosenSettings get() = copy(privacy = privacy?.let(::sendable))

    /** The settings [its] of a draft, with what is still on its way to its recording. */
    private fun Draft.newest(its: ChosenSettings): ChosenSettings = sessionId?.let { unsavedDrafts.choices.newest(it, its) } ?: its

    /** What the recording has whose text it is. */
    private val Draft.itsRecording: ChosenSettings get() = newest(recorded ?: chosen).allowedHere.after(startsAt)

    /**
     * Words of a recording are in the box, or its sound goes with what is there. From now on the stricter one holds of
     * its settings ([has]) and the form's (A.247), except where the person chose one since the recording began, or since
     * they took it up ([since]): that counts as the recording has it now, also where it is more open than the form's. A
     * choice from before was made for something else.
     */
    private fun takeRecorded(has: ChosenSettings, since: ChosenSettings = ChosenSettings()) {
        val both = chosen.strictestWith(has)
        val its = has.whereIn(since).after(both.whereIn(chosen))
        chosen = its.copy(privacy = its.privacy?.let(::sendable))
        recorded = has.strictestWith(recorded)
        showSettings()
    }

    /** The same for the recording whose text is still to come, or was until now. */
    private fun takeRecorded() {
        takeRecorded(recordingSettings.has ?: return, recordingSettings.since)
    }

    /** What the form shows where nothing was chosen: the entry's, the thread's or the account's settings, as they are now. */
    private val startPrivacy: PrivacyLevel get() = openedPrivacy ?: parentPrivacy ?: accountPrivacy(app.user.value)
    private val startAIUsage: AIUsage get() = openedAIUsage ?: threadAIUsage ?: app.user.value?.defaultAIUsage ?: AIUsage.OFF
    private val thePages: ChosenSettings get() = ChosenSettings(startPrivacy, startAIUsage)
    private val startsAt: ChosenSettings get() = thePages.strictestWith(writtenUnder)

    /** Saves [text] with the settings chosen by hand for it, and with both while it has words of a recording. */
    private fun saveDraft(text: String = content, atOnce: Boolean = false) =
        ChosenSettings(privacy, aiUsage).let {
            drafts.save(text, if (recorded == null) chosen else it, atOnce, under = if (newEntry) startsAt else it)
        }

    /**
     * A choice counts at once: it is saved with the draft's text, also when no letter follows it. While there is none,
     * the first text saved takes it along.
     */
    private fun saveChoice() {
        drafts.text?.let { saveDraft(it, atOnce = true) }
    }

    /**
     * A new entry's form follows the account's defaults until the person picks a value by hand in it:
     * a form kept between visits (Text mode's, until it is sent) that the person did not change gets
     * the privacy and AI usage the account has now, so a default changed in Account in the meantime
     * reaches the entry, and Record opens once Default AI usage allows it. A value picked in the
     * selector stays, one that came with the draft too. A form that holds something takes only a
     * stricter default, and so does each one that takes its text on this phone (A.254). Replies and
     * edits are left alone.
     */
    fun followAccountDefaults(user: org.loore.core.model.CurrentUser? = app.user.value) {
        if (!newEntry || user == null) return
        val now = ChosenSettings(accountPrivacy(user), user.defaultAIUsage)
        val before = seenDefaults ?: now
        seenDefaults = now
        if (isHeld) {
            writtenUnder = before.strictestWith(writtenUnder)
            drafts.holdUnder(startsAt)
        }
        showSettings()
    }

    /**
     * The form holds something: text, or a recording that runs or whose text has come. An emptied box still has its
     * draft: Undo brings the text back, and so does opening it again.
     */
    private val isHeld: Boolean
        get() = content.isNotBlank() || isRecording || isRecoveringAudio || streamingSessionId != null || drafts.text != null

    /** The form left the screen: save the pending draft now; the account's defaults are read again when it returns. */
    fun formDisappeared() {
        defaultsWatch?.cancel()
        defaultsWatch = null
        drafts.saveSoon()
    }

    /** The form is on screen: the account's defaults now, and any change of them while it stays. */
    fun formAppeared() {
        followAccountDefaults()
        if (newEntry && defaultsWatch == null) {
            defaultsWatch = scope.launch { app.user.collect { followAccountDefaults(it) } }
        }
        if (leftOneBehind) {
            leftOneBehind = false
            offerJob = scope.launch {
                app.recordingHooks?.awaitReleases()
                lookAgain()
            }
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
     * by hand, and for words spoken or a text written under a stricter one than the page's, until Discard draft or
     * Send, so that the person sees what will be used and can change it.
     */
    val showsSelectors: Boolean
        get() = !config.hidePowerFeatures || _state.value.draftHasSettings || _state.value.stricterThanPage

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

    val canSubmit: Boolean get() = JsText.trim(content).isNotEmpty() && !loading && isOnline && !isRecordingBusy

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
            isRecoveringAudio -> RECOVERING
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
        // The box is closed while the text of a recording on offer comes into it: its words are the person's own only
        // with all of it, and with its settings.
        if (isRecoveringAudio && spoken.hasWords) return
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
        changedAt = unsavedDrafts.moment()
        _state.update { it.copy(content = new) }
        if (JsText.trim(new).isNotEmpty()) {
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

    /**
     * The text goes, and with it what was chosen for it. While a dictation runs only what was typed does. A draft on
     * offer below stays (#766).
     */
    fun discardDraft() {
        if (isRecoveringAudio) return
        forgetSendKey()
        unsavedDrafts.takeOver(drafts)
        unsavedDrafts.together(drafts.writing) { drafts.delete(recording = streamingSessionId) }
        holdRecording(null)
        _state.update {
            it.copy(
                hasDraft = false, content = if (it.isRecording) spoken.discardWritten() else if (config.isEdit) it.base else "",
                offerProblem = null, savedMeanwhile = null,
            )
        }
        recorded = null
        if (isRecording) {
            // What was chosen is for the recording's text.
            withoutItsWords = if (spoken.hasWords) chosen to null else null
            if (spoken.hasWords) takeRecorded() else showSettings()
            return
        }
        recordingSettings.leave()
        forgetSettings()
    }

    /** What was chosen by hand goes with the text it was for, and what its recording had. */
    private fun forgetSettings() {
        recorded = null
        writtenUnder = null
        chosen = ChosenSettings()
        _state.update { it.copy(draftHasSettings = false) }
        showSettings()
    }

    /**
     * "Use my edit" is offered for an edit on an older version of the entry while the form still shows the entry's
     * text: it never replaces text typed here. Any other draft on offer is there to copy from.
     */
    val canUseOlderDraft: Boolean
        get() = config.isEdit && olderDraft?.olderThanEntry == true && content == base

    /** "Use my edit": the older edit becomes the form's text; its older row goes once that save landed. */
    fun useOlderDraft() {
        val older = olderDraft
        if (!canUseOlderDraft || older == null) return
        changedAt = unsavedDrafts.moment()
        _state.update { it.copy(olderDraft = null, content = older.content, hasDraft = true) }
        takeSettings(older.asDraft())
        saveDraft()
        scope.launch {
            drafts.flush()
            if (!drafts.hasPendingChanges) drafts.discard(older)
        }
    }

    /** "Discard": only the draft on offer goes; the form's text stays. */
    fun discardOlderDraft() {
        val older = olderDraft ?: return
        _state.update { it.copy(olderDraft = null) }
        drafts.discard(older)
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
            changedAt = unsavedDrafts.moment()
            _state.update { it.copy(dialog = null, content = paste, hasDraft = true, pendingPaste = null) }
            saveDraft()
        } else {
            dialogSubmit = scope.launch { submit(splitConfirmed = true) }
        }
    }

    fun cancelSplit() = _state.update { it.copy(dialog = null, pendingPaste = null) }

    /** A quoted entry tapped in "Not public yet". */
    fun openQuoted(id: Int) {
        _state.update { it.copy(dialog = null) }
        open(id)
    }

    /** An entry's page opens from the form; a form in a sheet closes the sheet first. Its text stays in its draft. */
    fun open(id: Int) {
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

        _state.update { it.copy(dialog = null, loading = true, error = null, newerVersion = false, savedMeanwhile = null) }
        val writing = drafts.writing
        val sent = Sent(
            unsavedDrafts.moment(), s.content, ChosenSettings(s.privacy, s.aiUsage), s.streamingSessionId, writing.key,
            writing.revision, writing.version, s.olderDraft?.takeIf { config.isEdit && it.olderThanEntry },
        )
        unsavedDrafts.isSending(atPlace, true)
        try {
            val result = app.forThisSignIn({ send(sent, regenerateTts, applyToReplies) }) { if (!config.isEdit) app.markHasOwnEntries() }
            answered()
            succeed(sent, result)
        } catch (e: CancellationException) {
            answered()
            throw e
        } catch (e: Exception) {
            answered()
            failed(sent, e)
        }
    }

    private fun answered() {
        unsavedDrafts.isSending(atPlace, false)
        _state.update { it.copy(loading = false) }
    }

    /**
     * What was [sent] is saved as an entry. A form at the place that holds something else by now, this one or one
     * opened since, stays open with that. The others let go of the text, and the host goes on, unless one stays.
     */
    private fun succeed(sent: Sent, result: NodeFormResult) {
        val (staying, others) = unsavedDrafts.formsAt(drafts.place).partition { it.holdsAnother(sent) }
        (others - atPlace).forEach { it.letGo(sent) }
        // What was changed here since without being another text (a space) goes too, also when this form was closed by then.
        if (!atPlace.holdsAnother(sent)) drafts.delete()
        if (atPlace !in staying) clear()
        staying.forEach { it.stayOpen(sent, result) }
        if (staying.isNotEmpty()) return onSavedMeanwhile(result)
        sent.olderEdit?.let { older ->
            _state.update { it.copy(olderDraft = null) }
            drafts.discard(older)
        }
        onSuccess(result)
    }

    /** The text was sent, so it leaves the box. An edit keeps it: it is the entry's now. */
    private fun clear() {
        recordingSettings.leave()
        _state.update { it.copy(hasDraft = false, offerProblem = null) }
        if (config.isEdit) return
        holdRecording(null)
        _state.update { it.copy(content = "") }
        forgetSettings()
    }

    /** This form, as the others at its place ask it ([UnsavedDrafts]). */
    private val atPlace = object : OpenForm {
        override val drafts: DraftAutosaver get() = this@NodeFormModel.drafts

        override val isIdle: Boolean
            get() = !loading && !isRecordingBusy && content == (drafts.text ?: base) && (drafts.text != null || chosen.isEmpty)

        override fun follow() {
            val draft = drafts.writing.asDraft()
            chosen = ChosenSettings()
            if (draft != null) return show(draft)
            forgetSendKey()
            holdRecording(null)
            _state.update { it.copy(content = base, hasDraft = false, offerProblem = null) }
            forgetSettings()
        }

        override fun holdsAnother(sent: Sent): Boolean {
            if (isRecordingBusy) return true
            if (changedAt < sent.at) return false
            val isAnotherText = JsText.trim(content) != JsText.trim(sent.content)
            return content.isNotBlank() && (isAnotherText || chosen.after(sent.settings) != sent.settings)
        }

        override fun stayOpen(sent: Sent, result: NodeFormResult) {
            // Not the key of a Send of its own that is on the way.
            if (!loading) ownKeyIsSpent()
            // The sound belongs to the entry: what is in the box is a typed text from now on.
            if (streamingSessionId == sent.sessionId) holdRecording(null)
            if (config.isEdit) {
                // As the server has it: it doesn't store a change of the spaces around a text.
                val saved = result.editedNode?.content ?: sent.content
                drafts.base = saved
                openedPrivacy = sent.settings.privacy
                openedAIUsage = sent.settings.aiUsage
                writtenUnder = null
                chosen = ChosenSettings(
                    chosen.privacy.takeIf { it != openedPrivacy }, chosen.aiUsage.takeIf { it != openedAIUsage },
                )
                _state.update { it.copy(base = saved, newerVersion = false) }
                showSettings()
            }
            _state.update { it.copy(error = null, savedMeanwhile = SavedMeanwhile(result.entryId)) }
            if (loading || isRecordingBusy || content.isBlank()) return
            _state.update { it.copy(hasDraft = true) }
            saveDraft()
            // After the deletion: a server from before would take this one, too.
            scope.launch {
                unsavedDrafts.arrived(drafts.place)
                drafts.flush()
            }
        }

        override fun letGo(sent: Sent) {
            if (JsText.trim(content) != JsText.trim(sent.content)) return
            // The answer to a Send of its own takes the key away, on the phone too.
            if (!loading) ownKeyIsSpent()
            drafts.delete()
            clear()
        }
    }

    private fun failed(sent: Sent, e: Exception) {
        val refusal = QuotesNotPublic.from(e)
        val apiError = e as? ApiError
        // The recording of this text is no longer open (#1008), or no longer there, or an older server never ended it
        // (400). This press saved nothing, and the server's words say so: the next Send saves the text as a typed one.
        val isGone = apiError != null && (apiError.code == RECORDING_CLOSED_CODE || apiError.isNotFound ||
            (apiError.status == 400 && apiError.code == null))
        if (isGone && streamingSessionId == sent.sessionId) holdRecording(null)
        when {
            // Nothing was saved: the form keeps its text and settings.
            refusal != null -> _state.update { it.copy(dialog = Dialog.QuotesRefused(refusal)) }
            config.isEdit && apiError?.isContentChanged == true -> {
                // The entry changed since the form was opened (#799): the text stays here and in a draft.
                _state.update { it.copy(newerVersion = true, error = NEWER_ENTRY_EDIT_MESSAGE) }
                val typed = content.ifBlank { sent.content }
                if (typed != base) {
                    saveDraft(typed, atOnce = true)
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
    private fun sendKey(): String =
        SendKeys.of(config.parentId, ownSendKey ?: placeKey() ?: UUID.randomUUID().toString(), prefs).also { ownSendKey = it }

    /** The phone's copy, unless an entry was saved with it and only its draft is still to be deleted. */
    private fun placeKey(): String? =
        if (config.isEdit) null else SendKeys.copy(config.parentId, prefs)?.takeIf { it !in unsavedDrafts.spentKeys }

    /**
     * This form's key: since its first press, or since it took the draft as its text. Another form at the same place
     * (Write New Entry beside Text mode, a reply open in two tabs) that is sent or discarded takes only the phone's
     * copy away.
     */
    private var ownSendKey: String? = null

    /** The phone's copy when the form opened: the key of the text that lay there. */
    private var keyAtOpening: String? = null

    /** The text that lay in this place comes into the form: the two belong together (#1008). */
    private fun takeKey() {
        if (ownSendKey == null) ownSendKey = keyAtOpening
    }

    /** What this form sends next is another entry. */
    private fun ownKeyIsSpent() {
        ownSendKey = null
        keyAtOpening = null
    }

    /** The box was emptied or the draft discarded: what is written next is new. An edit has no key. */
    private fun forgetSendKey() {
        if (config.isEdit) return
        ownKeyIsSpent()
        // Another form's Send that is on its way may need the phone's copy.
        if (!unsavedDrafts.othersSend(drafts.place, atPlace)) SendKeys.forget(config.parentId, prefs)
    }

    /**
     * What was [sent] is an entry (a new one: [entryId]): its draft goes, and with it the key. After the draft, never
     * before it: ended in between, the app finds the draft with its key, or none and then forgets the key ([arrived]).
     */
    private fun entryIsSaved(sent: Sent, entryId: Int?) {
        // Also when it still asks for the entry's reply: this Send needs the key no more.
        unsavedDrafts.isSending(atPlace, false)
        val deletion = drafts.delete(sent, entryId = entryId)
        val key = ownSendKey ?: return
        ownKeyIsSpent()
        unsavedDrafts.spentKeys += key
        scope.launch {
            deletion?.join()
            val isTheirs = unsavedDrafts.othersSend(drafts.place, atPlace)
            if (!isTheirs && SendKeys.copy(config.parentId, prefs) == key) SendKeys.forget(config.parentId, prefs)
            unsavedDrafts.spentKeys -= key
        }
    }

    private suspend fun send(sent: Sent, regenerateTts: Boolean?, applyToReplies: Boolean?): NodeFormResult {
        val api = app.api
        val privacyLevel = effectivePrivacy
        val s = _state.value

        // Custom submit (Text mode, Glean replies).
        val override = config.submitOverride
        if (override != null && !config.isEdit) {
            val result = override(
                NodeFormSubmission(
                    s.content, config.parentId, privacyLevel, s.aiUsage, sendKey(), s.streamingSessionId, sent.formKey, sent.revision,
                ),
            )
            entryIsSaved(sent, result.entryId)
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
            entryIsSaved(sent, answer.userNodeId)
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
                put("form_key", sent.formKey)
                put("revision", sent.revision)
            }
            val answer = api.post(ApiPath.streamingSaveAsNode(sid), body, SaveAsNodeResponse::from)
            entryIsSaved(sent, answer.userNodeId ?: answer.id)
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
            entryIsSaved(sent, entryId = null)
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
        entryIsSaved(sent, created.id)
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
                return NodeFormResult(
                    id = replyId, awaitLLM = replyId, userNodeId = created.id, tipId = created.tipId, privacy = entryPrivacy,
                )
            } catch (e: ApiError) {
                // No subscription (#438): the banner says it, with no toast beside it.
                if (e !is ApiError.SubscriptionRequired) LLMRequestError.toastMessage(e)?.let { app.toasts.show(it, 8.0) }
            }
        }
        return NodeFormResult(id = created.id, tipId = created.tipId, privacy = entryPrivacy, sendKey = key)
    }

    // A recording on offer (#389, A.247)

    /**
     * "Recover" or "Continue here": this form takes the recording, and its text comes into the box after what stands
     * there; until all of it is here nothing can be written in the box. One that another device holds stops there. If
     * the form goes away ([leave]) the recording is offered again.
     */
    fun takeRecording() {
        val s = _state.value
        val recording = s.recordingOnOffer ?: return
        if (s.offer == null || s.isDiscardingRecording) return
        _state.update { it.copy(recordingOnOffer = null, offerProblem = null, isRecoveringAudio = true) }
        spoken = SpokenText(content)
        recordingSettings.recover(recording.sessionId, recording.settings)
        offerJob = scope.launch {
            val outcome = leftRecording.text(recording, accepted = { taken(recording) }, onText = ::put)
            _state.update { it.copy(isRecoveringAudio = false) }
            when (outcome) {
                is LeftRecording.Outcome.Text -> {
                    takeKey()
                    // Its settings come with it, as they are now. Not before: what is typed has its own until then.
                    outcome.settings?.let(recordingSettings::hasNow)
                    takeRecorded()
                    recordingSettings.leave()
                    changedAt = unsavedDrafts.moment()
                    holdRecording(recording.sessionId, recording.note)
                    if (outcome.text.isEmpty()) _state.update { it.copy(offerProblem = LeftRecording.NO_WORDS) } else put(outcome.text)
                    // Also without words: its sound can be discarded.
                    _state.update { it.copy(hasDraft = true) }
                    if (content.isNotBlank()) {
                        saveDraft()
                        drafts.flush()
                    }
                    // Another one is offered once this one is sent or discarded.
                    lookAgain()
                }
                is LeftRecording.Outcome.Stays -> {
                    recordingSettings.failed(chosen)
                    _state.update {
                        it.copy(content = spoken.without(it.content), offerProblem = outcome.problem, recordingOnOffer = recording.asKnown())
                    }
                }
                is LeftRecording.Outcome.NotHere -> {
                    recordingSettings.leave()
                    _state.update { it.copy(content = spoken.without(it.content), offerProblem = outcome.problem) }
                    lookAgain()
                }
            }
        }
    }

    /**
     * The recording is this form's now. What was chosen in the form before is for its text too (A.245), as far as it is
     * stricter; until that text is here the selectors belong to what is typed.
     */
    private suspend fun taken(recording: InterruptedDraft) {
        // Maybe chosen where it was held, since it was offered here.
        val now = drafts.ask()?.recording?.takeIf { it.sessionId == recording.sessionId }
        if (now != null) recordingSettings.hasNow(now.settings)
        recordingSettings.beside(chosen)
    }

    /** "Discard", or "Leave it there" at one that another device holds, which deletes nothing. */
    fun dismissRecording() {
        val s = _state.value
        val recording = s.recordingOnOffer ?: return
        if (s.offer == null || s.isDiscardingRecording) return
        if (recording.liveElsewhere) {
            leftThere += recording.sessionId
            _state.update { it.copy(recordingOnOffer = null, offerProblem = null) }
            return
        }
        _state.update { it.copy(isDiscardingRecording = true, offerProblem = null) }
        offerJob = scope.launch {
            val problem = leftRecording.discard(recording.sessionId)
            _state.update {
                it.copy(
                    isDiscardingRecording = false, offerProblem = problem,
                    recordingOnOffer = if (problem == null) null else it.recordingOnOffer,
                )
            }
            if (problem == null) lookAgain()
        }
    }

    /**
     * The recording is not on offer here any more: what else waits in this place, another recording, or the draft of a
     * typed text.
     */
    private suspend fun lookAgain() = drafts.askUntilAnswered(::arrived)

    // Dictation (the iPhone's `StreamingMicButton` and the form's dictation hooks)

    /**
     * The record button is greyed out: AI usage None, the entry's or the account's (transcription
     * needs AI access), a send on its way, or another recording's text on its way into the box.
     */
    val dictationDisabled: Boolean get() = loading || !aiOn || isRecoveringAudio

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
        spoken = SpokenText(content)
        withoutItsWords = null
        recordingSettings.begin(ChosenSettings(effectivePrivacy, aiUsage))
        _state.update { it.copy(isRecording = true, offerProblem = null, recordingNote = it.noteOnRecording) }
    }

    /**
     * The recording's text so far comes into the box, each part at its place; what the person wrote, before it or
     * meanwhile, stays (A.247). A part whose place is gone goes to the end, and the form says so.
     */
    private fun put(text: String) = _state.update {
        val whole = spoken.put(text, it.content)
        it.copy(content = whole, recordingNote = if (spoken.moved) SpokenText.WORDS_AT_THE_END else it.recordingNote)
    }

    /** What the server said about the recording whose text is in the box: not what the form says about a dictation's words. */
    private val State.noteOnRecording: String? get() = recordingNote.takeIf { it != SpokenText.WORDS_AT_THE_END }

    fun dictationTranscript(transcript: String) {
        // With its first words, because the box can be changed while they come.
        if (transcript.isNotEmpty() && !spoken.hasWords) {
            withoutItsWords = chosen to recorded
            takeRecorded()
        }
        put(transcript)
    }

    fun dictationFinished(sessionId: String, transcript: String) {
        // What the server said is about another recording, whose text goes on as this one's.
        _state.update { it.copy(isRecording = false, loading = false, recordingNote = null) }
        // Also without words: its sound goes with the entry.
        takeRecorded()
        withoutItsWords = null
        put(transcript)
        holdRecording(sessionId, _state.value.recordingNote)
        changedAt = unsavedDrafts.moment()
        recordingSettings.leave()
        saveDraft()
        _state.update { it.copy(hasDraft = true) }
    }

    fun dictationFailed(message: String?, spendCapped: Boolean) {
        recordingSettings.failed(chosen)
        _state.update {
            it.copy(isRecording = false, loading = false, error = if (spendCapped) it.error else message ?: "Streaming transcription failed")
        }
    }

    /**
     * The form went away for good (sent, its sheet closed, its page or Text
     * mode left the stacks): a dictation still recording is left for recovery
     * (#753); one finalizing finishes into the draft. The recording's live
     * text goes with it (it is offered again, here and in Voice), so a form
     * kept for its next visit (Text mode's) shows what was typed, as the
     * iPhone's form, made again from its draft, does. The same for a recording
     * taken at the offer whose text is still to come.
     */
    fun leave() {
        defaultsWatch?.cancel()
        defaultsWatch = null
        if (isRecoveringAudio) {
            offerJob?.cancel()
            recordingSettings.leave()
            leftOneBehind = true
            _state.update { it.copy(isRecoveringAudio = false, content = spoken.without(it.content)) }
            holdsNothing()
        }
        val d = dictation ?: return
        val recording = d.state == DictationController.State.RECORDING
        val since = recordingSettings.since
        d.leave()
        if (recording) {
            leftOneBehind = true
            if (!spoken.leavesWords(content)) withoutItsWords?.let { (own, before) ->
                chosen = since.after(own)
                recorded = before
                showSettings()
            }
            withoutItsWords = null
            _state.update { it.copy(content = spoken.without(it.content), recordingNote = it.noteOnRecording) }
            holdsNothing()
        }
    }

    /** A recording has left the form. With nothing else in it, a new entry's starts again with what the account has now. */
    private fun holdsNothing() {
        if (!newEntry || isHeld) return
        writtenUnder = null
        showSettings()
    }

    /** This opening of the form is over: another one at the place is another form. What isn't saved stays ([UnsavedDrafts]). */
    fun close() {
        isClosed = true
        leave()
        unsavedDrafts.closed(atPlace)
        drafts.close()
    }

    private var isClosed = false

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

        const val RECOVERING = "Transcribing recovered audio..."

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

        /** The form stays open after a Send because its text was changed since (#1014); the first two are around the entry's link. */
        const val SAVED_AS = "What you sent is saved as "
        const val AN_ENTRY = "an entry"
        const val SENDS_A_NEW_ONE = ". Send saves this text as a new one."
        const val EDIT_SAVED = "What you sent is saved. Send saves this change too."

        const val DRAFT_NOT_CHECKED =
            "Loore couldn't check for an earlier draft here. It tries again by itself, and you can write meanwhile."

        /**
         * The words above the text of a draft on offer. An edit written on an older version of the entry is told apart.
         * [shown]: the form's settings, which a copied text gets.
         */
        fun olderDraftNotice(
            older: Draft.OlderEdit,
            entryChangedAt: Instant?,
            isEdit: Boolean,
            formShowsNewerText: Boolean,
            shown: ChosenSettings,
            zone: ZoneId = ZoneId.systemDefault(),
        ): String {
            val saved = LooreDateFormat.dateTime(older.updatedAt, zone = zone)
            val from = if (saved.isEmpty()) "" else " from $saved"
            val changed = entryChangedAt?.let { " (${LooreDateFormat.dateTime(it, zone = zone)})" } ?: ""
            val what = when {
                !isEdit -> "An older draft$from, not sent. Copy what you need into the form."
                !older.olderThanEntry -> "Another unsaved edit$from. Copy what you need into the form."
                else -> "Your unsaved edit$from. The entry changed after it$changed, so the form shows " +
                    (if (formShowsNewerText) "what you typed since." else "the entry as it is now.")
            }
            return what + chosenFor(older, shown)
        }

        /** The settings chosen for it, or that its recording has, where they are stricter than the form's. */
        private fun chosenFor(older: Draft.OlderEdit, shown: ChosenSettings): String {
            val stricter = (older.recorded ?: older.chosen).stricterThan(shown)
            val names = listOfNotNull(
                stricter.privacy?.let { if (it == PrivacyLevel.CIRCLES) "Circles" else "Private" },
                stricter.aiUsage?.let { if (it == AIUsage.CHAT) "AI usage Chat" else "AI usage None" },
            )
            return if (names.isEmpty()) "" else " It was set to ${names.joinToString(" and ")}."
        }
    }
}
