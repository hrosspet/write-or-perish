package org.loore.core.voice

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import org.loore.core.audio.PcmSource
import org.loore.core.audio.RecordingDevice
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.ToneSynth
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.audio.UploadOutcome
import org.loore.core.audio.VoiceRecorder
import org.loore.core.call.CallAlone
import org.loore.core.call.CallAlong
import org.loore.core.call.CallClosing
import org.loore.core.call.CallEndReason
import org.loore.core.call.CallOutcome
import org.loore.core.call.CallOver
import org.loore.core.feature.ToolApproval
import org.loore.core.json.LooreJson
import org.loore.core.json.boolValue
import org.loore.core.json.intValue
import org.loore.core.json.string
import org.loore.core.model.GleanSources
import org.loore.core.model.LLMStatus
import org.loore.core.model.TaskStatus
import org.loore.core.model.ThreadLength
import org.loore.core.model.ToolCallMeta
import org.loore.core.model.isSpendCap
import org.loore.core.net.ApiError
import org.loore.core.net.SseMessage
import org.loore.core.text.SpendCap
import kotlin.math.max
import kotlin.math.roundToLong

/** The lock screen's Glean button: pressable, dimmed while the reply comes. */
enum class LockScreenGlean { READY, WAITING }

/**
 * One voice conversation (port of `VoiceTurnController.swift`, the native
 * `useVoiceSession`): recording → upload → finalize → transcript → reply node
 * → TTS chunks → queue, turn after turn.
 *
 * States follow map C §8.5; the Voice screen reads [phase] (the web's four).
 * Audio never stops between the record tap and the end of the reply: the
 * thinking cue starts before the microphone stops and whenever the queue
 * drains while TTS is still generating (design §3.16).
 *
 * With [live] a recording is a live conversation (docs/LIVE-CALL.md): Loore
 * answers in the pauses, and Stop is answered as it always was ([liveOver]).
 *
 * Every asynchronous continuation checks `generation`: cancel and continue
 * bump it, so late answers from an abandoned turn change nothing.
 *
 * Threading: every method is called on one thread, and [scope] must run on it
 * (the app's main dispatcher, not `Main.immediate`, so a launched job starts
 * after the call that launched it, as a Swift `Task` does). The controller
 * keeps a child supervisor of [scope]; cancelling [scope] stops every timer.
 * Time: [now] gives seconds and every wait is a coroutine `delay`, so a test
 * scheduler drives the timers in virtual time.
 *
 * Observable state: [snapshot] (one [StateFlow] for the screen); the getters
 * below read the same values.
 */
class VoiceTurnController(
    val backend: VoiceBackend,
    val recorder: VoiceRecording,
    val audio: VoiceAudio,
    val notices: VoiceNotices,
    scope: CoroutineScope,
    parentId: Int? = null,
    /** Seconds (wall clock in the app; the test scheduler's time in tests). */
    private val now: () -> Double = { System.currentTimeMillis() / 1000.0 },
    /** Diagnostics without content (live: the app's log). */
    private val log: (String) -> Unit = {},
) {
    enum class State {
        IDLE,
        STARTING,
        RECORDING,
        STOPPING,
        TRANSCRIBING,
        AWAITING_AUDIO,
        PLAYING,

        /** The queue ran out while more audio is being generated. */
        DRAINING,
        DONE,
    }

    /** Loore's last turn after a live conversation ([beginClosing]). */
    enum class Closing {
        NONE,

        /** It is being made; its words may be there already ([Snapshot.replyContent]). */
        NOTING,

        /** It is done, and has left words. */
        SAID,
    }

    /** The web Voice page's phases. */
    enum class Phase { READY, RECORDING, PROCESSING, PLAYBACK }

    /** What a glean is doing: its request, or the wait for the gleaning. */
    sealed interface GleanPhase {
        data object Idle : GleanPhase
        data object Starting : GleanPhase
        data class Waiting(val nodeId: Int) : GleanPhase
    }

    /** Why a new turn may not start in this conversation ([newTurnRefusalReason]). */
    sealed interface NewTurnRefusal {
        /** Changes in the thread wait for approval (Peter, 2026-11-12). */
        data class ApprovalWaiting(val count: Int) : NewTurnRefusal

        /**
         * The thread is too long for another reply (#648), as last known: a
         * refused start, a skipped reply, or the last reply's `thread_length`.
         */
        data class ThreadTooLong(val block: VoiceAIBlock) : NewTurnRefusal

        val message: String
            get() = when (this) {
                is ApprovalWaiting -> VoiceApproval.recordRefusal(count)
                is ThreadTooLong -> block.body
            }
    }

    /** Everything the Voice screen observes, as one value. */
    data class Snapshot(
        val state: State = State.IDLE,
        val isPaused: Boolean = false,
        val isInterrupted: Boolean = false,
        /** Red dot on the ready screen, cleared after 3 s (web `hasError`). */
        val hasError: Boolean = false,
        val elapsed: Double = 0.0,
        /** Final reply of the last turn (for the proposal card and "Text Mode"). */
        val lastReplyNodeId: Int? = null,
        val replyContent: String? = null,
        val toolCallsMeta: List<ToolCallMeta>? = null,
        val threadParentId: Int? = null,
        /**
         * The server refused to start because AI usage is `none`
         * (`ai_usage_none`), or a turn met a thread too long for another reply
         * (`thread_too_long`, #648): the Voice screen shows why instead of the
         * record button.
         */
        val aiBlock: VoiceAIBlock? = null,
        /** The thread is getting long (#648): a calm line above the record button. */
        val lengthNotice: Boolean = false,
        /** Between an interim node's audio and its continuation's first chunk. */
        val awaitingNextNode: Boolean = false,
        /**
         * The conversation was opened from the Glean card, or continues a thread
         * started there: it offers Glean once the thread has a recorded message.
         */
        val gleanSession: Boolean = false,
        /** The thread has a recorded message (a continued thread has its messages). */
        val hasRecordedMessage: Boolean = false,
        /**
         * The node a glean starts under: the last finished reply, else the node
         * the session opened on, or the turn's failed reply. Null while a turn's
         * reply is still coming, so the glean reads that reply too (web `gleanAnchor`).
         */
        val gleanAnchor: Int? = null,
        /** The last saved entry had no transcribed text (#513): no reply, so Glean says why instead of waiting. */
        val lastEntryHasNoText: Boolean = false,
        val gleanPhase: GleanPhase = GleanPhase.Idle,
        /** The last glean finished: the lock screen says so until the next recording. */
        val gleaningDone: Boolean = false,
        /**
         * Every write tool call of the conversation's thread that waits for the
         * person's approval, as the server listed them (oldest first). While any
         * waits, no new turn starts ([newTurnRefusalReason]).
         */
        val waitingApprovals: List<ToolApproval> = emptyList(),
        /** The recording is a live conversation (docs/LIVE-CALL.md); [CallController] knows how it goes. */
        val isLive: Boolean = false,
        /** Why the recording goes on without the live conversation it was to be; null for any other. */
        val alone: CallAlone? = null,
        /**
         * Stop has ended a live conversation in which Loore has answered. For the person the
         * reflection is done: the screen is the ready one, whose Record opens as soon as the
         * server has the last words ([Closing] follows).
         */
        val closes: Boolean = false,
        /** Stop was pressed while the server still opens the live recording: it follows as soon as that is open. */
        val isStopWaiting: Boolean = false,
        val closing: Closing = Closing.NONE,
        /**
         * The Voice screen opens the approval dialog now; it calls
         * [approvalDialogOpened] when it does. Set once the reply's audio has
         * ended, or at once when nothing plays.
         */
        val approvalDialogDue: Boolean = false,
    ) {
        val phase: Phase
            get() = when (state) {
                State.IDLE -> Phase.READY
                State.STARTING, State.RECORDING, State.STOPPING -> Phase.RECORDING
                State.TRANSCRIBING -> Phase.PROCESSING
                State.AWAITING_AUDIO -> if (closing == Closing.NONE) Phase.PROCESSING else Phase.READY
                State.DRAINING -> if (awaitingNextNode) Phase.PROCESSING else Phase.PLAYBACK
                State.PLAYING, State.DONE -> Phase.PLAYBACK
            }

        val isStopping: Boolean get() = state == State.STOPPING || (state == State.STARTING && isStopWaiting)
        val isActive: Boolean get() = state != State.IDLE && state != State.DONE
        val approvalWaiting: Boolean get() = waitingApprovals.isNotEmpty()
        val isGleaning: Boolean get() = gleanPhase != GleanPhase.Idle

        /** The server accepted the glean; the gleaning is being written. */
        val gleanAccepted: Boolean get() = gleanPhase is GleanPhase.Waiting

        /**
         * Why a new turn may not start in this conversation, or null. When both
         * apply, the waiting change comes first: it needs a decision before
         * anything else, and the thread's length is said once it is decided (the
         * server answers `approval_pending` before `thread_too_long` the same way).
         */
        val newTurnRefusalReason: NewTurnRefusal?
            get() {
                if (approvalWaiting) return NewTurnRefusal.ApprovalWaiting(waitingApprovals.size)
                val block = aiBlock
                if (block != null && block.isThreadTooLong) return NewTurnRefusal.ThreadTooLong(block)
                return null
            }

        /** The refusal's text (a lock-screen notification), or null. */
        val newTurnRefusal: String? get() = newTurnRefusalReason?.message

        /**
         * The labeled Glean button under the record button (and on the lock
         * screen), while the person gleans ([userGleans], read live). A glean
         * already running keeps its "Gleaning" until the gleaning is in.
         */
        fun showsGleanButton(userGleans: Boolean): Boolean = gleanSession && hasRecordedMessage && (userGleans || isGleaning)

        /**
         * Glean may be pressed: its node is known, no glean runs, and no
         * recording or reply wait is on (the button sits under Record or Continue).
         */
        fun canGlean(userGleans: Boolean): Boolean =
            showsGleanButton(userGleans) && gleanAnchor != null && !isGleaning && (phase == Phase.READY || phase == Phase.PLAYBACK)
    }

    private val scope = CoroutineScope(scope.coroutineContext + SupervisorJob(scope.coroutineContext[Job]))
    private val _snapshot = MutableStateFlow(Snapshot(threadParentId = parentId))

    /** The observable state, one value per change. */
    val snapshot: StateFlow<Snapshot> = _snapshot.asStateFlow()

    private inline fun mutate(change: (Snapshot) -> Snapshot) {
        _snapshot.value = change(_snapshot.value)
    }

    // MARK: Observable state

    var state: State
        get() = _snapshot.value.state
        private set(value) {
            val old = _snapshot.value.state
            mutate {
                it.copy(
                    state = value, isStopWaiting = it.isStopWaiting && value == State.STARTING,
                    closes = it.closes && (value == State.STOPPING || value == State.TRANSCRIBING),
                )
            }
            // Nothing records any more.
            if (phase != Phase.RECORDING) endLive()
            // The approval dialog waits for the reply's audio to end (or for any
            // turn in progress to settle) before it opens by itself.
            if (value != old) openApprovalDialogIfDue()
        }
    var isPaused: Boolean
        get() = _snapshot.value.isPaused
        private set(value) = mutate { it.copy(isPaused = value) }
    var isInterrupted: Boolean
        get() = _snapshot.value.isInterrupted
        private set(value) = mutate { it.copy(isInterrupted = value) }
    var hasError: Boolean
        get() = _snapshot.value.hasError
        private set(value) = mutate { it.copy(hasError = value) }
    var elapsed: Double
        get() = _snapshot.value.elapsed
        private set(value) = mutate { it.copy(elapsed = value) }
    var lastReplyNodeId: Int?
        get() = _snapshot.value.lastReplyNodeId
        private set(value) = mutate { it.copy(lastReplyNodeId = value) }
    var replyContent: String?
        get() = _snapshot.value.replyContent
        @JvmName("assignReplyContent")
        private set(value) = mutate { it.copy(replyContent = value) }
    var toolCallsMeta: List<ToolCallMeta>?
        get() = _snapshot.value.toolCallsMeta
        private set(value) = mutate { it.copy(toolCallsMeta = value) }
    var threadParentId: Int?
        get() = _snapshot.value.threadParentId
        private set(value) = mutate { it.copy(threadParentId = value) }
    var aiBlock: VoiceAIBlock?
        get() = _snapshot.value.aiBlock
        private set(value) = mutate { it.copy(aiBlock = value) }
    var lengthNotice: Boolean
        get() = _snapshot.value.lengthNotice
        private set(value) = mutate { it.copy(lengthNotice = value) }
    var awaitingNextNode: Boolean
        get() = _snapshot.value.awaitingNextNode
        private set(value) = mutate { it.copy(awaitingNextNode = value) }
    var gleanSession: Boolean
        get() = _snapshot.value.gleanSession
        private set(value) = mutate { it.copy(gleanSession = value) }
    var hasRecordedMessage: Boolean
        get() = _snapshot.value.hasRecordedMessage
        private set(value) = mutate { it.copy(hasRecordedMessage = value) }
    var gleanAnchor: Int?
        get() = _snapshot.value.gleanAnchor
        private set(value) = mutate { it.copy(gleanAnchor = value) }
    var lastEntryHasNoText: Boolean
        get() = _snapshot.value.lastEntryHasNoText
        private set(value) = mutate { it.copy(lastEntryHasNoText = value) }
    var gleanPhase: GleanPhase
        get() = _snapshot.value.gleanPhase
        private set(value) = mutate { it.copy(gleanPhase = value) }
    var gleaningDone: Boolean
        get() = _snapshot.value.gleaningDone
        private set(value) = mutate { it.copy(gleaningDone = value) }
    var waitingApprovals: List<ToolApproval>
        get() = _snapshot.value.waitingApprovals
        private set(value) = mutate { it.copy(waitingApprovals = value) }
    var approvalDialogDue: Boolean
        get() = _snapshot.value.approvalDialogDue
        private set(value) = mutate { it.copy(approvalDialogDue = value) }

    var isLive: Boolean
        get() = _snapshot.value.isLive
        private set(value) = mutate { it.copy(isLive = value) }
    var alone: CallAlone?
        get() = _snapshot.value.alone
        private set(value) = mutate { it.copy(alone = value) }
    private var closes: Boolean
        get() = _snapshot.value.closes
        set(value) = mutate { it.copy(closes = value) }
    var closing: Closing
        get() = _snapshot.value.closing
        private set(value) = mutate { it.copy(closing = value) }

    val phase: Phase get() = _snapshot.value.phase
    val isStopping: Boolean get() = _snapshot.value.isStopping
    val isActive: Boolean get() = _snapshot.value.isActive
    val approvalWaiting: Boolean get() = _snapshot.value.approvalWaiting
    val isGleaning: Boolean get() = _snapshot.value.isGleaning
    val gleanAccepted: Boolean get() = _snapshot.value.gleanAccepted

    /**
     * Why a new turn may not start in this conversation, or null. Checked by
     * every way of starting one: the Voice screen's Record and Continue and the
     * lock screen's Record all end in [start] or [continueConversation].
     */
    val newTurnRefusalReason: NewTurnRefusal? get() = _snapshot.value.newTurnRefusalReason

    /** The refusal's text (a lock-screen notification), or null. */
    val newTurnRefusal: String? get() = _snapshot.value.newTurnRefusal

    /** A node of the conversation's thread, to ask the server with. */
    val approvalsNodeId: Int? get() = threadParentId ?: lastReplyNodeId ?: approvalsListedNode

    /**
     * Where the Voice screen's "Text Mode" continues this conversation, on its
     * thread page (web VoicePage): the turn's reply from the moment the server
     * names it, also while it is still written and already spoken (#367: its
     * audio starts before its text is done, and [lastReplyNodeId] waits for the
     * text; the page shows it as it is written); else the last finished reply;
     * else the thread the screen opened on. Null only while nothing of the
     * conversation is saved: Text mode starts afresh then. (2026-12-15: Text
     * Mode right after a reply was heard opened a fresh Text mode.)
     */
    val textModeNodeId: Int?
        get() {
            // A closing turn without a word yet may go away.
            val place = closingPlace.takeIf { closing == Closing.NOTING && replyContent == null }
            return place ?: textModeReplyId ?: lastReplyNodeId ?: threadParentId
        }

    /** What Loore's closing turn stands under, and when the server last answered about it. */
    private var closingPlace: Int? = null
    private var closingAnsweredAt = 0.0

    /**
     * The turn's reply for Text Mode: named with [currentNodeId], but dropped when
     * the reply fails or is refused and when the next recording starts, so a
     * failed reply is never what Text Mode opens (review of PR 931).
     */
    private var textModeReplyId: Int? = null

    /** The Glean button shows ([userGleans] read live: Glean turned off in Account takes it away at once). */
    val showsGleanButton: Boolean get() = _snapshot.value.showsGleanButton(userGleans())

    val canGlean: Boolean get() = _snapshot.value.canGlean(userGleans())

    /** The lock screen's Glean button: pressable, dimmed while the reply comes, or none. */
    val lockScreenGlean: LockScreenGlean?
        get() = if (!showsGleanButton) null else if (canGlean) LockScreenGlean.READY else LockScreenGlean.WAITING

    // MARK: Configuration

    var model: () -> String? = { null }
    var aiUsage: () -> String = { "none" }

    /**
     * The source a glean reads (NEWS_GLEAN_V1): the person's chosen one, as the
     * web's Voice page gleans it; null is People, the only source outside the
     * experiment.
     */
    var gleanSource: () -> String? = { null }

    /**
     * Whether the person gleans now (the rollout gate and Account's Glean
     * switch). A session that started as a Glean session offers Glean only
     * while this is true.
     */
    var userGleans: () -> Boolean = { true }

    /** The live conversation of an account that has it. */
    var live: VoiceLive? = null
        set(value) {
            field = value
            value?.onNode = ::liveNode
            value?.onOver = ::liveOver
            value?.onTaken = { began -> if (began) systemInterruptionBegan() else systemInterruptionEnded() }
            value?.onHeadsetLost = { headsetMicLost() }
            value?.onSaidLast = { if (isLive && state == State.STOPPING) waitForStop() }
        }

    /** Something that was said is only in an interrupted recording: the owner looks for it, to offer it. */
    var onInterruptedLeft: (() -> Unit)? = null

    /** Left before the server had opened the recording, or it could not be reached: what was heard, the node it goes under, and the AI usage. Whether it is kept. */
    var onLeftUnopened: ((PcmSource, Int?, String) -> Boolean)? = null

    /** The account's AI usage at the press on Record: at the end of the sign-in there is none to ask. */
    private var usageAtStart = "none"

    /** Whether the app is in the foreground; the glean wait counts its limits only then. */
    var appIsActive: () -> Boolean = { true }

    /**
     * The gleaning finished, failed, or its wait gave up: the owner opens it in
     * text mode (the thread page shows either and keeps watching). Never played.
     */
    var onGleaningReady: ((Int) -> Unit)? = null

    /** A list arrived from the server for a node of the thread (the owner keeps the dialog's model in step). */
    var onApprovalsListed: ((Int, List<ToolApproval>) -> Unit)? = null

    /** Intervals, in seconds (tests shorten them). */
    var timings = Timings()

    data class Timings(
        var statusPoll: Double = 1.0,
        var statusGiveUp: Double = 15.0 * 60,
        var llmPoll: Double = 1.5,
        var llmGiveUp: Double = 30.0 * 60,
        var reconcile: Double = 7.0,
        var triggerWatchdog: Double = 20.0,
        var catchUpGrace: Double = 3.0,
        var errorDot: Double = 3.0,
        var tick: Double = 0.25,
        var longRecording: Double = 59.0 * 60,
        /** Recorded audio past which the rest is not turned into text (#736). */
        var untranscribed: Double = RecordingLimits.TRANSCRIBED_SECONDS,
        /** No llm-status answer for this long ends the turn (M12; heuristic). */
        var llmErrorGiveUp: Double = 2.0 * 60,
        /**
         * Most thinking-cue time in one wait (Stop → first chunk, or a drain);
         * after it that wait is silent (M12; heuristic). Per wait, not per turn.
         * Runaway turns end through the give-up timers above.
         */
        var cueCap: Double = 10.0 * 60,
        /** llm-status while a glean runs (the web Voice screen's 2 s). */
        var gleanPoll: Double = 2.0,
        /** The audio stays active this long after an error sound starts (the error sound's length). */
        var errorSound: Double = ERROR_SOUND_LENGTH,
        /** The end of the reply's queue waits at most this long for the approval announcement's answer. */
        var announcementWait: Double = VoiceApproval.ANNOUNCEMENT_WAIT,
    )

    // MARK: Per-turn bookkeeping

    private class NodeTrack {
        var completed = false
        var content: String? = null
        var continuation: Int? = null
        var attached = false
        var allComplete = false
        var sseDelivered = false
        var restDelivered = false
        var hadAudio = false
        var highestChunk: Int? = null
        var provisionalChunk: Int? = null
        var ttsAttemptAt: Double? = null
        var ttsCompletedSeenAt: Double? = null

        /** This node's failure was handled (and sounded). */
        var failureHandled = false
    }

    /** Ends a stream's collection from inside it (the Swift loop's `return`). */
    private class StopStream : RuntimeException(null, null, false, false)

    private var generation = 0

    /** The recorder's end, once for each recording. */
    private var recorderStop: Deferred<UploadOutcome>? = null

    /**
     * This recording was a live conversation: its Stop may have been answered though that
     * answer never came here. The server has ended the recording then, and its status
     * names the reply.
     */
    private var wasLive = false

    /** When Stop was pressed in a live conversation: Record is there again soon, and a double tap must not press it. */
    private var liveStoppedAt = Double.NEGATIVE_INFINITY
    val hasJustStopped: Boolean get() = now() - liveStoppedAt in 0.0..RECORD_AFTER_STOP

    /** This recording was gone on with: a live conversation that it may have been is over, and Stop brings the usual reply. */
    private var isContinued = false

    /** The recorder was left, not stopped: the live conversation ends with the screen. */
    private var isLeaving = false

    /** Seconds of the recording that Loore has answered already. */
    private var answeredSeconds = 0.0
    private var sessionId: String? = null
    private var currentNodeId: Int? = null
    private var nodes = mutableMapOf<Int, NodeTrack>()
    private var receivedChunks = mutableSetOf<String>()
    private var turnHasAudio = false

    /**
     * The generation whose reply failed after part of its audio was queued: the
     * error sound waits until that audio has played ([queueFinished]). Any
     * newer generation (cancel, new turn, leaving Voice) drops it.
     */
    private var errorSoundAfterQueue: Int? = null
    private var initialResume = false

    /**
     * The approval announcement of the turn's final reply: the node asked for,
     * and its answer once it came (`announcementAnswered`; null answer = no clip).
     */
    private var announcementNode: Int? = null
    private var announcementAnswered = false
    private var announcementAnswer: ApprovalAnnouncement? = null
    private var announcementWaitJob: Job? = null
    private val toastedWarnings = mutableSetOf<String>()
    private val failureToasted = mutableSetOf<Int>()
    private var interruptionToast: Int? = null

    /** The current hold left the microphone running (a lost headset mic, #423). */
    private var holdKeepsCapture = false
    private var longRecordingWarned = false

    /** This recording's two-hour message was shown (#736). */
    private var untranscribedSaid = false
    private var flowJob: Job? = null
    private var tickJob: Job? = null
    private var llmJob: Job? = null
    private var sseJob: Job? = null
    private var reconcileJob: Job? = null
    private var errorDotJob: Job? = null
    private var cueCapJob: Job? = null

    /** When the cue started (null while off) and the cue time this wait used up. */
    private var cueSince: Double? = null
    private var cueUsed = 0.0

    /** The refusal's sentence being said (#648, #651), and which one is the latest. */
    private var speechJob: Job? = null
    private var speechToken = 0

    /** The current turn's message node, once the server has named it (#514). */
    private var turnUserNodeId: Int? = null
    private var gleanJob: Job? = null

    /**
     * The glean wait's limits, counted only while the app is active: a locked
     * phone may keep the app from running after a lock-screen Glean, and that
     * time must not end the wait without asking the server again (review of #493).
     */
    private var gleanDeadline = Double.MAX_VALUE
    private var gleanLastAnswer = 0.0
    private var gleanInactiveSince: Double? = null

    /** The list was asked for with the dialog to open: it opens when nothing plays. */
    private var approvalDialogWanted = false

    /** Bumped when the conversation changes: a list asked for an earlier one is dropped. */
    private var approvalsEpoch = 0

    /** The node the last list was asked with. */
    private var approvalsListedNode: Int? = null

    val timing = VoiceTiming(backend, this.scope)

    init {
        recorder.onSourceEnded = { stop() }
        recorder.onFatal = { uploadFailedFatally(it) }
        recorder.onLimit = { reachedLimit(it) }
        recorder.onSourceFailed = { microphoneFailed() }
    }

    private fun launch(block: suspend CoroutineScope.() -> Unit): Job = scope.launch(block = block)

    // MARK: Record

    /** The Voice screen opened with `?parent=`: the next recording replies there. */
    fun setThreadParent(id: Int?) {
        if (state != State.IDLE && state != State.DONE) return
        threadParentId = id
    }

    /**
     * A new Voice screen: whatever the last turn was doing (thinking, playing,
     * done) is set aside, as when the web's Voice page unmounts; the server
     * still finishes a reply it is writing. Not while recording.
     */
    fun startNewConversation(parentId: Int?, glean: Boolean = false) {
        if (phase == Phase.RECORDING) return
        if (state != State.IDLE) {
            timing.endTurn()
            resetTurn(keepQueue = false)
            state = State.IDLE
            audio.deactivate()
        }
        leaveClosing()
        threadParentId = parentId
        lastReplyNodeId = null
        // A turn that ended in an error leaves its reply named: it belongs to
        // the last conversation, not to this one's Text Mode.
        textModeReplyId = null
        // The screen's availability says how long the thread is (#648).
        lengthNotice = false
        resetGlean(session = glean)
        // A continued thread has its messages already; a glean starts under the
        // node the screen opened on (web VoicePage).
        hasRecordedMessage = parentId != null
        gleanAnchor = parentId
        clearApprovals()
        audio.refreshNowPlaying()
        // A thread may hold changes waiting for approval from before: the record
        // control waits for them, and the dialog opens once nothing plays.
        if (parentId != null) launch { refreshApprovals(parentId, openDialog = true) }
    }

    /**
     * A Voice screen checks AI usage afresh (a new screen, or a return after the
     * setting may have changed): a refusal from an earlier start no longer applies.
     */
    fun clearAIBlock() {
        if (state != State.IDLE && state != State.DONE) return
        aiBlock = null
    }

    /** The proposal card changed the reply's text (it saves the node itself). */
    fun setReplyContent(content: String) {
        replyContent = content
    }

    /** Keeps `tool_calls_meta` in step after an accept on the proposal card. */
    fun updateToolMeta(name: String, updates: Map<String, JsonElement>) {
        val meta = toolCallsMeta ?: return
        toolCallsMeta = meta.map { if (it.name == name) ToolCallMeta(it.name, JsonObject(it.raw + updates)) else it }
    }

    /**
     * Record tap (web `handleStart`). The caller checks the spend cap first.
     * Refused while a change in the thread waits for approval, or once the
     * thread is known to be too long for another reply ([newTurnRefusal]).
     */
    fun start() {
        if (hasJustStopped || isGleaning || newTurnRefusal != null || !isFree()) return
        beginRecording(null)
    }

    /**
     * Record button in playback (web `handleContinue`): new turn, same thread.
     * Refused, with the reply left playing, while a change waits for approval or
     * when the reply took the thread to its limit ([newTurnRefusal]).
     */
    fun continueConversation() {
        if (phase != Phase.PLAYBACK || isGleaning || newTurnRefusal != null) return
        timing.endTurn()
        resetTurn(keepQueue = false)
        beginRecording(null)
    }

    /** Recovery banner "Continue recording" (web `handleResumeSession`). */
    fun resumeInterrupted(draft: InterruptedDraft) {
        if (!isFree()) return
        val mime = draft.streamingMimeType
        if (mime != null && mime != "audio/mp4") {
            notices.toast(OTHER_FORMAT_MESSAGE, 8.0)
            return
        }
        draft.parentId?.let { threadParentId = it }
        beginRecording(draft)
    }

    private fun beginRecording(draft: InterruptedDraft?) {
        // A refusal's sentence still being said stops first: the new recording
        // must not hear it (#648).
        stopSpeech()
        // The last turn's reply (a failed one too) is not this turn's.
        textModeReplyId = null
        generation += 1
        val gen = generation
        leaveClosing()
        state = State.STARTING
        hasError = false
        isPaused = false
        isInterrupted = false
        longRecordingWarned = false
        untranscribedSaid = false
        gleaningDone = false
        turnUserNodeId = null
        recorderStop = null
        isLeaving = false
        answeredSeconds = 0.0
        elapsed = draft?.let { it.chunkCount * 15.0 } ?: 0.0
        audio.refreshNowPlaying()
        // A recording that is gone on with is today's: there is no conversation it belongs to.
        val live = live?.takeIf { draft == null && it.isOffered }
        usageAtStart = aiUsage()
        try {
            if (live != null) {
                audio.activateForLive()
                isLive = live.press(threadParentId)
                if (!isLive) alone = CallAlone.REFUSED
            }
            if (!isLive) audio.activateForRecording()
        } catch (e: Exception) {
            failStart(START_FAILED_MESSAGE)
            return
        }
        wasLive = isLive
        isContinued = draft != null && this@VoiceTurnController.live?.isOffered == true
        recorder.storeOnly = isLive
        flowJob = launch {
            val sid: String
            if (draft != null) {
                sid = draft.sessionId
            } else {
                val parentId = threadParentId
                val usage = usageAtStart
                // Its own job: leaving the screen cancels this flow, and a
                // cancelled request could leave a session on the server whose id
                // never arrives here, so it would never be discarded.
                val start = scope.async { attempt { backend.startSession(parentId, usage) } }
                val result = try {
                    start.await()
                } catch (e: CancellationException) {
                    // Torn down while the session was being created: nothing
                    // records into it once it arrives.
                    scope.launch { start.await().getOrNull()?.let { backend.discard(it.sessionId) } }
                    throw e
                }
                val error = result.exceptionOrNull()
                if (error != null) {
                    if (gen != generation) return@launch
                    startRefused(error, parentId, usage, gen)
                    return@launch
                }
                sid = result.getOrThrow().sessionId
            }
            if (gen != generation) {
                // Torn down while the session was being created: nothing records
                // into it. Its own job: this one was cancelled with the turn.
                if (draft == null) scope.launch { backend.discard(sid) }
                return@launch
            }
            sessionId = sid
            try {
                val path = backend.uploadUrl(sid)
                if (draft != null) {
                    // A continued session: its chunks wait for the claim below.
                    recorder.startHoldingChunks(sid, path, draft.chunkCount, draft.chunkCount * 15.0)
                } else {
                    recorder.start(sid, path, 0, 0.0)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (draft == null) backend.discard(sid)
                if (gen != generation) return@launch
                failStart(MICROPHONE_FAILED_MESSAGE)
                return@launch
            }
            if (draft != null) {
                // #388: the recorder runs, so this phone now claims the session:
                // the device that recorded it before is refused from then on. A
                // continue whose microphone could not start never got here and
                // left the session to that device. The claim names the index the
                // held chunks are numbered from.
                val claim = attempt { backend.claimSession(sid) }
                if (gen != generation) return@launch
                val claimed = claim.getOrNull()
                if (claimed == null) {
                    recorder.cancel()
                    failStart((claim.exceptionOrNull() as? ApiError)?.userMessage(CLAIM_FAILED_MESSAGE) ?: CLAIM_FAILED_MESSAGE)
                    return@launch
                }
                recorder.releaseHeldChunks(claimed.nextChunkIndex ?: draft.chunkCount)
            }
            val stops = snapshot.value.isStopWaiting
            state = State.RECORDING
            startTicker(gen)
            audio.refreshNowPlaying()
            if (isLive) this@VoiceTurnController.live?.open(Along(gen, sid), threadParentId, entry)
            if (stops) stop()
        }
    }

    // MARK: The live conversation of the recording (docs/LIVE-CALL.md)

    /** The recording [sessionId] as the conversation sees it. */
    private inner class Along(private val gen: Int, override val sessionId: String) : CallAlong {
        /** How long the recording was at each cut. */
        private val cuts = HashMap<Int, Double>()

        override fun next(): Int {
            if (gen != generation) return 0
            return recorder.cut().also { cuts[it] = recorder.elapsed }
        }

        override fun answered(before: Int) {
            if (gen == generation) answeredSeconds = max(answeredSeconds, cuts[before] ?: 0.0)
        }

        /** Whether the server has all of it. */
        private var isStored: Deferred<Boolean>? = null

        override fun stop(saved: () -> Unit) {
            if (gen != generation) return saved()
            // What the server keeps of it is offered when the conversation's end says so.
            val left = if (isLeaving) recorder.leave(release = {}, discard = { backend.discard(it) }) else null
            val end = if (left == null) stopRecorder() else null
            val stored = scope.async { left?.let { it.await() is RecordingLeft.Stored } ?: end!!.await().failed.isEmpty() }
            isStored = stored
            launch {
                stored.join()
                saved()
            }
        }

        override fun left() {
            launch {
                // While this phone still holds a part, the recording is offered when that has arrived.
                if (isStored?.await() == true) backend.release(sessionId)
                onInterruptedLeft?.invoke()
            }
        }

        override fun discard() {
            launch { backend.discard(sessionId) }
        }
    }

    /** The recorder stops and its uploads finish, whatever comes next. */
    private fun stopRecorder(): Deferred<UploadOutcome> = recorderStop
        ?: scope.async(start = CoroutineStart.ATOMIC) { withContext(NonCancellable) { recorder.stop() } }.also { recorderStop = it }

    /** The conversation ended in the thread: this phone holds nothing of its recording any more. */
    private fun forgetRecording() {
        val sid = sessionId ?: return
        val stop = stopRecorder()
        launch {
            // What has not reached the server stays on the phone, and is sent on, unless
            // the server has ended the recording: it takes no more of it then.
            val outcome = stop.await()
            if (outcome.failed.isEmpty() || outcome.isOver) recorder.forget(sid)
        }
    }

    private fun endLive() {
        if (!isLive && alone == null) return
        isLive = false
        alone = null
        live?.reset()
    }

    /** The thread has a newer node: the next turn goes on there, and Text Mode opens it. */
    private fun liveNode(node: Int) {
        if (!isLive) return
        threadParentId = node
        lastReplyNodeId = null
        hasRecordedMessage = true
    }

    /** How the turn goes on after its live conversation (the web's `useVoiceSession`, `onOver`). */
    private fun liveOver(outcome: CallOutcome) {
        if (!isLive || phase != Phase.RECORDING) return
        isLive = false
        val how = outcome.how
        if (how is CallOver.Recording) {
            threadParentId = outcome.parentId
            recorder.storeOnly = false
            alone = how.why
            if (how.why == CallAlone.FINALIZE) {
                // Also when nobody pressed Stop: three minutes without a word.
                beginStopping()
                waitForStop()
                finalizeRecording(generation)
            } else {
                audio.refreshNowPlaying()
            }
            return
        }
        beginStopping()
        forgetRecording()
        audio.switchToPlayback()
        outcome.node?.let { threadParentId = it }
        when (how) {
            is CallOver.Answered -> {
                replyKnown(how.replyId, how.entryId ?: outcome.node)
                // As after a recording: the usual reply is on its way.
                closes = false
                cueOn()
                beginReply(how.replyId, generation)
            }
            is CallOver.Closing -> {
                if (how.why == CallEndReason.QUIET) notices.toast(NOBODY_SPOKE_MESSAGE, 8.0)
                replyKnown(how.replyId, how.entryId ?: outcome.node)
                beginClosing(how.replyId, how.aloud)
            }
            is CallOver.Done -> {
                if (how.why == CallEndReason.QUIET) notices.toast(NOBODY_SPOKE_MESSAGE, 8.0)
                if (how.entryId != null) entrySaved()
                liveEnded()
                // It may have been left out because a change waits for the person.
                if (how.code != null) launch { refreshApprovals(openDialog = true) }
            }
            is CallOver.Refused -> {
                if (how.entryId != null) entrySaved()
                liveRefused(how.code, how.message)
            }
            is CallOver.Ended -> when (how.reason) {
                CallEndReason.REFUSED -> liveRefused(how.code, how.message)
                CallEndReason.QUIET -> {
                    notices.toast(NOBODY_SPOKE_MESSAGE, 8.0)
                    liveEnded()
                }
                else -> liveEnded()
            }
            is CallOver.Recording, CallOver.Left -> liveEnded()
        }
    }

    private fun replyKnown(replyId: Int, entryId: Int?) {
        turnUserNodeId = entryId
        entrySaved()
        timing.setTurnNode(replyId)
        timing.mark("llm_node_known")
    }

    /** Nothing is unanswered: ready again, under what was said last. */
    private fun liveEnded() {
        timing.endTurn()
        gleanAnchor = threadParentId
        finishQuietly()
    }

    /** There is no answer to what was said last: said and shown as after a recording. */
    private fun liveRefused(code: String?, message: String?) {
        timing.endTurn()
        gleanAnchor = threadParentId
        if (ThreadLength.isRefusal(code)) return threadTooLong(VoiceAIBlock.threadTooLong(message))
        val refusal = SpokenRefusal.fromCode(code)
        if (refusal == SpokenRefusal.AI_USAGE) {
            aiBlock = VoiceAIBlock(VoiceAIBlock.Scope.THREAD)
        } else {
            (message ?: refusal?.text)?.let { notices.toast(it, 8.0) }
        }
        if (refusal == SpokenRefusal.USAGE_LIMIT) notices.spendCapped()
        if (refusal == SpokenRefusal.APPROVAL_WAITING) launch { refreshApprovals(openDialog = true) }
        if (refusal != null) refused(refusal) else finishQuietly()
    }

    /** "Mute" beside Stop: a live conversation's, or the pause of a recording that is on its own. */
    fun mute(on: Boolean) {
        if (phase != Phase.RECORDING || isStopping) return
        val live = live
        if (live != null && live.hasMicrophone) {
            live.mute(on)
            // What was said before it is sent now, as at the pause of an ordinary recording.
            if (on) recorder.cut()
            audio.refreshNowPlaying()
        } else if (on) {
            pauseRecording()
        } else {
            resumeRecording()
        }
    }

    /** `streaming/init` refused (no session exists and the microphone never opened). */
    private suspend fun startRefused(error: Throwable, parentId: Int?, usage: String, gen: Int) {
        val block = VoiceAIBlock.from(error, if (threadParentId == null) VoiceAIBlock.Scope.ACCOUNT else VoiceAIBlock.Scope.THREAD)
        when {
            (error as? ApiError)?.isSpendCap == true -> {
                notices.spendCapped()
                notices.toast(SpendCap.toastMessage(SpendCap.Action.RECORD), 8.0)
                state = State.IDLE
                audio.refreshNowPlaying()
                // ...and said aloud (#651): the person may not be looking.
                speakThenDeactivate(SpokenRefusal.USAGE_LIMIT)
            }
            block != null -> {
                // AI usage is `none`, or the thread is too long for another reply
                // (#648): no draft exists and the mic never opens. The screen
                // explains instead of a toast and the red dot, and the refusal is
                // said aloud (#651). (Where a change also waits, the server answers
                // `approval_pending` first: the branch below.)
                if (block.isThreadTooLong) {
                    threadTooLong(block)
                } else {
                    aiBlock = block
                    state = State.IDLE
                    audio.refreshNowPlaying()
                    speakThenDeactivate(SpokenRefusal.AI_USAGE)
                }
            }
            VoiceApproval.isRefusal(error) -> {
                // A change in this thread waits for approval that this phone did
                // not know of (made on another device): no session exists and the
                // mic never opened. The list comes, and the dialog with it once the
                // turn is back to ready. Not a failure: no sound and no red dot,
                // but said aloud (#651). Unlisted (offline), the server's words say why.
                refreshApprovals(parentId, openDialog = true)
                if (gen != generation) return
                if (!approvalWaiting) {
                    val fallback = VoiceApproval.waitingLine(1) + "."
                    notices.toast((error as? ApiError)?.userMessage(fallback) ?: fallback, 8.0)
                }
                state = State.IDLE
                audio.refreshNowPlaying()
                speakThenDeactivate(SpokenRefusal.APPROVAL_WAITING)
            }
            else -> {
                // The microphone was on already: what was said is not lost with a server that can't be reached.
                val said = if (UnopenedRecordings.isRefusal(error)) null else live?.takeKept()
                val isKept = said != null && onLeftUnopened?.invoke(said, parentId, usage) == true
                failStart(
                    when {
                        !isKept -> (error as? ApiError)?.userMessage(START_FAILED_MESSAGE) ?: START_FAILED_MESSAGE
                        (error as? ApiError)?.status == 401 -> SAID_WHILE_SIGNED_OUT_MESSAGE
                        else -> SAID_IS_KEPT_MESSAGE
                    },
                )
            }
        }
    }

    private fun failStart(message: String) {
        notices.toast(message, 8.0)
        audio.deactivate()
        state = State.IDLE
        flagError()
        audio.refreshNowPlaying()
    }

    /** Pause (lock screen or on-screen): the segment so far is flushed and uploaded. */
    fun pauseRecording() {
        if (state != State.RECORDING || isPaused) return
        recorder.pause()
        isPaused = true
        audio.refreshNowPlaying()
    }

    /**
     * Resume after a pause or an interruption (web `handleResumeRecording`).
     * From the lock screen a toast is not seen, so a failure also notifies.
     */
    fun resumeRecording() {
        if (state != State.RECORDING || !isPaused) return
        try {
            if (isInterrupted) audio.reactivate()
            recorder.resume()
        } catch (e: Exception) {
            log("resume failed: ${e.javaClass.simpleName}")
            notices.toast("The microphone could not restart. Open Loore and press Resume.", 8.0)
            notices.notify(LocalNotice.RESUME_FAILED)
            return
        }
        isPaused = false
        endInterruption()
        notices.withdraw(LocalNotice.RESUME_FAILED)
        audio.refreshNowPlaying()
    }

    /** The system took the microphone (a call, another app): flush, hold, tell the person (#245). */
    fun systemInterruptionBegan() {
        if (state == State.RECORDING || state == State.STARTING) {
            holdForInterruption(
                "Recording paused — another app took the microphone (phone call?). Everything up to the interruption is saved. Press Resume to continue.",
            )
        }
    }

    /**
     * The microphone could not restart after a route change (Bluetooth, a car):
     * said like an interruption, so nobody keeps talking into a dead mic (M15).
     */
    private fun microphoneFailed() {
        if (state != State.RECORDING) return
        holdForInterruption(
            "Recording paused — the microphone stopped after an audio device change. Everything up to here is saved. Press Resume to continue.",
        )
    }

    /**
     * The headphones' mic went away mid-recording (#423). The phone would carry
     * on with its own mic, which in a pocket records almost nothing of the
     * voice: hold instead, and wait for Resume (web parity: no automatic resume,
     * also when the headphones come back). The microphone keeps running and
     * only its samples are dropped, as in a person's pause, so Resume works from
     * the lock screen. Returns whether the recording was paused now.
     */
    fun headsetMicLost(): Boolean {
        if (state != State.RECORDING) return false
        return holdForInterruption(
            "Recording paused — the headphones’ microphone disconnected. Everything up to here is saved. Press Resume to continue.",
            keepCapture = true,
        )
    }

    /**
     * [keepCapture]: drop samples but keep the microphone running (the session
     * is still ours), rather than stopping capture as for a call. Returns
     * whether this began a hold (false when already held).
     */
    private fun holdForInterruption(message: String, keepCapture: Boolean = false): Boolean {
        if (isInterrupted) {
            // A call or a dead microphone during a lost-headset hold: capture
            // stops now (no second alert), or the watchdog would fight the call.
            if (holdKeepsCapture && !keepCapture) {
                recorder.interrupt()
                holdKeepsCapture = false
            }
            return false
        }
        holdKeepsCapture = keepCapture
        if (keepCapture) recorder.pause() else recorder.interrupt()
        isPaused = true
        isInterrupted = true
        audio.playInterruptionAlert()
        interruptionToast?.let { notices.dismissToast(it) }
        interruptionToast = notices.toast(message, 24.0 * 60 * 60)
        notices.notify(LocalNotice.RECORDING_PAUSED)
        audio.refreshNowPlaying()
        return true
    }

    /**
     * The interruption is over. No automatic resume (web parity); the chime
     * again, since app audio is often not routed during a call.
     */
    fun systemInterruptionEnded() {
        if (state == State.RECORDING && isInterrupted) {
            audio.playInterruptionAlert()
        } else if (state == State.AWAITING_AUDIO || state == State.TRANSCRIBING || state == State.STOPPING) {
            cueOn()
        } else if (state == State.DRAINING && audio.queue.isPlaying) {
            // Not when the reply is paused (M12); a resumed player restarts it.
            cueOn()
        }
    }

    private fun endInterruption() {
        isInterrupted = false
        holdKeepsCapture = false
        interruptionToast?.let { notices.dismissToast(it) }
        interruptionToast = null
        notices.withdraw(LocalNotice.RECORDING_PAUSED)
    }

    private fun startTicker(gen: Int) {
        tickJob?.cancel()
        tickJob = launch {
            var lastWhole = -1
            while (isActive && gen == generation && (state == State.RECORDING || state == State.STARTING)) {
                // What Loore has answered is no part of this recording any more.
                elapsed = max(0.0, recorder.elapsed - answeredSeconds)
                if (!isLive && !longRecordingWarned && elapsed >= timings.longRecording) {
                    longRecordingWarned = true
                    audio.playLongRecordingWarning()
                    notices.toast(RecordingLimits.LONG_RECORDING_WARNING, 10.0)
                    notices.notify(LocalNotice.LONG_RECORDING)
                }
                if (!isLive && !untranscribedSaid && elapsed >= timings.untranscribed) {
                    // Past two hours of audio the server keeps the rest without its
                    // text (#736). Voice does not read the transcription stream that
                    // says so in dictation and on the web, so it counts the audio
                    // itself, as the server does. Not a failure: no sound and no
                    // notification; the message stays until dismissed. A continued
                    // recording past two hours says it at once.
                    untranscribedSaid = true
                    notices.lastingToast(RecordingLimits.TOO_LONG_MESSAGE)
                }
                val whole = elapsed.toInt()
                if (whole != lastWhole) {
                    lastWhole = whole
                    audio.refreshNowPlaying()
                }
                delay(millis(timings.tick))
            }
        }
    }

    // MARK: Stop → finalize → transcript

    /** Stop tap, lock-screen "next" while recording, or the debug file's end (web `handleStop`). */
    fun stop() {
        if (state == State.STARTING && isLive) {
            // The microphone has heard everything since the press on Record.
            if (isStopping) return
            mutate { it.copy(isStopWaiting = true) }
            live?.stopEarly()
            audio.refreshNowPlaying()
            return
        }
        if (state == State.STOPPING && isLive && live?.isSayingLast == true) {
            // Once more: Loore is to be silent.
            liveStoppedAt = now()
            live?.stop()
            return
        }
        if (state != State.RECORDING || sessionId == null) return
        beginStopping()
        // A live conversation sends what has no answer yet, and says how it goes on ([liveOver]).
        if (isLive && live?.stop() == true) {
            liveStoppedAt = now()
            // Not over Loore's voice, when it had just begun and says its answer to the end.
            if (state == State.STOPPING && live?.isSayingLast != true) waitForStop()
            return
        }
        // The cue first, so audio never stops between the mic and the reply.
        cueOn()
        finalizeRecording(generation)
    }

    /** Stop of a live conversation: Loore thinks, or for the person it is done when it has answered before. */
    private fun waitForStop() {
        closes = live?.hasAnswered == true
        cueOn()
    }

    private fun beginStopping() {
        if (state != State.RECORDING) return
        timing.startTurn()
        state = State.STOPPING
        endInterruption()
        cueUsed = 0.0
        audio.refreshNowPlaying()
        tickJob?.cancel()
    }

    private fun finalizeRecording(gen: Int) {
        val sid = sessionId ?: return
        val gaveWay = isContinued || (alone != null && alone != CallAlone.FINALIZE)
        // Its last chunks are transcribed with the rest.
        recorder.storeOnly = false
        // Started even when the turn is left before it runs (as a Swift task
        // runs): the recorder must stop, and its uploads finish, whatever comes
        // next. A turn torn down meanwhile must not reactivate the audio (M11):
        // the return from a cancelled flow ends it there.
        val stop = stopRecorder()
        // The microphone that the conversation had left to the recording closes with the
        // press on Stop, not once everything is sent.
        if (alone != null) live?.reset()
        flowJob = launch {
            val outcome = stop.await()
            if (gen != generation) return@launch
            audio.switchToPlayback()
            elapsed = max(0.0, recorder.elapsed - answeredSeconds)
            val fatal = outcome.fatalMessage
            // A live conversation's Stop that was answered after all has ended it too.
            if (fatal != null && !(wasLive && fatal != RecordingDevice.TAKEN_OVER_MESSAGE)) {
                // #388: see uploadFailedFatally.
                if (fatal == RecordingDevice.TAKEN_OVER_MESSAGE) recorder.forget(sid)
                endTurnWithError(fatal, sound = true)
                return@launch
            }
            if (outcome.produced == 0 && outcome.prior == 0) {
                backend.discard(sid)
                recorder.forget(sid)
                if (gen != generation) return@launch
                finishQuietly()
                return@launch
            }
            // Stop of a live conversation was answered, and that answer never came here: the
            // server refuses the last pieces, but the entry has their words. Its status, asked
            // for below, names the reply.
            val isAnswered = wasLive && outcome.isOver
            if (outcome.failed.isNotEmpty() && fatal == null && !isAnswered) {
                // Finalizing now would leave those chunks out of the transcript
                // (B1). They stay queued on the phone; the draft stays on the server.
                endTurnWithError(MISSING_CHUNKS_MESSAGE, sound = true)
                return@launch
            }
            val finalized = attempt {
                backend.finalize(sid, outcome.totalForFinalize, threadParentId, model(), entry, gaveWay)
            }
            val error = finalized.exceptionOrNull()
            when {
                error == null -> {}
                // A retried finalize whose first answer was lost (C §8.1).
                error is ApiError && isAlreadyFinalizing(error) -> {}
                wasLive && error is ApiError && (error.status == 400 || error.status == 404) -> {}
                error is ApiError && error.code == RecordingDevice.TAKEN_OVER_CODE -> {
                    // #388: another device continued the session while this phone held it.
                    if (gen != generation) return@launch
                    endTurnWithError(RecordingDevice.TAKEN_OVER_MESSAGE, sound = true)
                    return@launch
                }
                else -> {
                    if (gen != generation) return@launch
                    endTurnWithError(NOT_SENT_MESSAGE, sound = true)
                    return@launch
                }
            }
            if (gen != generation) return@launch
            timing.mark("finalize_acked")
            state = State.TRANSCRIBING
            audio.refreshNowPlaying()
            waitForTranscript(sid, gen)
        }
    }

    /**
     * The server took no more of this recording (past what one recording may
     * hold, about four hours; the uploader's limit): said in its words, then
     * the turn goes on as after Stop, finalized with the chunks the server
     * holds. Found at Stop, it is only said. Voice is used hands-free, often
     * with the screen off (#736, Peter 2026-11-21): the message stays until
     * dismissed, through the reply and the app's time in the background; the
     * error sound plays, as in dictation and on the web; and a notification
     * with the same words is posted, as at 59 minutes.
     */
    private fun reachedLimit(message: String) {
        if (state != State.RECORDING && state != State.STOPPING) return
        notices.lastingToast(message)
        audio.playErrorSound()
        notices.notify(LocalNotice.RECORDING_STOPPED, message)
        if (state == State.RECORDING) stop()
    }

    private fun uploadFailedFatally(message: String) {
        if (state != State.RECORDING && state != State.STARTING) return
        generation += 1
        recorder.cancel()
        // #388: the session is another device's now. Its upload state here (a
        // fatal chunk) would drop every chunk if this phone continues it later.
        val sid = sessionId
        if (message == RecordingDevice.TAKEN_OVER_MESSAGE && sid != null) recorder.forget(sid)
        endTurnWithError(message, sound = true)
    }

    /**
     * Polls `/status` (~1 s) after finalize; never the draft's stream in voice
     * mode (it deletes the draft at `all_complete`, C §10.3).
     */
    private suspend fun waitForTranscript(sid: String, gen: Int) {
        val deadline = now() + timings.statusGiveUp
        var notFound = 0
        while (currentCoroutineContext().isActive && gen == generation && now() < deadline) {
            val result = attempt { backend.sessionStatus(sid) }
            val status = result.getOrNull()
            if (status != null) {
                if (gen != generation) return
                when (status.streamingStatus) {
                    StreamingStatus.COMPLETED -> {
                        recorder.forget(sid)
                        transcriptReady(status, sid, gen)
                        return
                    }
                    StreamingStatus.FAILED -> {
                        recorder.forget(sid)
                        endTurnWithError(TRANSCRIPTION_FAILED_MESSAGE, sound = true)
                        return
                    }
                    else -> {}
                }
            } else {
                val error = result.exceptionOrNull()
                if (error is ApiError && error.status == 404) {
                    if (wasLive && liveAnswerFound(error, sid, gen)) return
                    notFound += 1
                    if (notFound >= 3) {
                        if (gen != generation) return
                        endTurnWithError(TRANSCRIPTION_FAILED_MESSAGE, sound = true)
                        return
                    }
                }
                // Otherwise transient: poll again.
            }
            delay(millis(timings.statusPoll))
        }
        if (gen == generation && currentCoroutineContext().isActive) {
            endTurnWithError("Transcription is taking too long. Your recording is saved; try again in a moment.", sound = true)
        }
    }

    /** The recording is gone from the server because Stop was answered there: it names the entry and the reply. */
    private fun liveAnswerFound(error: ApiError, sid: String, gen: Int): Boolean {
        if (gen != generation) return false
        val extra = error.body?.extra ?: return false
        return liveAnswer(
            extra["llm_node_id"]?.intValue, extra["user_node_id"]?.intValue,
            extra["closing"]?.boolValue == true, extra["aloud"]?.boolValue == true, sid,
        )
    }

    private fun liveAnswer(replyId: Int?, entryId: Int?, closing: Boolean, aloud: Boolean, sid: String): Boolean {
        if (replyId == null && entryId == null) {
            if (closing) liveEnded()
            return closing
        }
        recorder.forget(sid)
        turnUserNodeId = entryId
        entrySaved()
        if (closing) entryId?.let { threadParentId = it }
        if (replyId != null) {
            timing.setTurnNode(replyId)
            timing.mark("llm_node_known")
            if (closing) beginClosing(replyId, aloud) else beginReply(replyId, generation)
        } else {
            if (!closing) notices.toast(SAVED_WITHOUT_REPLY_MESSAGE, 8.0)
            threadParentId = entryId
            liveEnded()
        }
        return true
    }

    private suspend fun transcriptReady(status: StreamingSessionStatus, sid: String, gen: Int) {
        val text = status.content.trim()
        if (status.closing) {
            // The recording may have had no words, which is said, and Loore closes all the same.
            status.warning?.let { notices.toast(it, 8.0) }
            liveAnswer(status.llmNodeId, status.userNodeId, closing = true, aloud = status.aloud, sid = sid)
            return
        }
        // After a live conversation there may be an answer without new words, or an entry that got none.
        val isAnswered = wasLive && (status.llmNodeId != null || status.userNodeId != null)
        if (text.isEmpty() && isAnswered && status.warning == null) {
            liveAnswer(status.llmNodeId, status.userNodeId, closing = false, aloud = false, sid = sid)
            return
        }
        // Nor may there be any entry then: a promised change is refused, or no sound came.
        val isUnsaved = text.isEmpty() && !isAnswered
        if (isUnsaved && (status.warning == null || !(wasLive || isContinued))) {
            finishQuietly()
            return
        }
        val warning = status.warning
        if (warning != null) {
            // Only the reply was skipped: the recording is saved as an entry. A
            // failure note alone is the server's "no text" entry (#513).
            if (!isUnsaved) entrySaved(noText = text.startsWith("*Note:"))
            notices.toast(warning, 8.0)
            val refusal = SpokenRefusal.fromCode(status.warningCode)
            if (ThreadLength.isRefusal(status.warningCode)) {
                // This recording took the thread past its limit (#648): said
                // aloud, then the screen offers a new thread.
                threadTooLong(VoiceAIBlock.threadTooLong())
            } else if (refusal != null) {
                // Any other refusal (the usage limit, AI usage, a waiting change)
                // is said too (#651); a waiting change also brings its dialog.
                if (refusal == SpokenRefusal.APPROVAL_WAITING) launch { refreshApprovals(openDialog = true) }
                refused(refusal)
            } else {
                finishQuietly()
            }
            return
        }
        val nodeId = status.llmNodeId
        if (nodeId != null) {
            turnUserNodeId = status.userNodeId
            entrySaved()
            timing.setTurnNode(nodeId)
            timing.mark("llm_node_known")
            beginReply(nodeId, gen)
            return
        }
        // Legacy path: the server chain created no reply node.
        val result = attempt {
            backend.legacyVoice(status.content, model(), aiUsage(), threadParentId, sid, entry)
        }
        val answer = result.getOrNull()
        if (answer != null) {
            if (gen != generation) return
            turnUserNodeId = answer.userNodeId
            entrySaved()
            timing.setTurnNode(answer.llmNodeId)
            timing.mark("llm_node_known")
            beginReply(answer.llmNodeId, gen)
            return
        }
        val error = result.exceptionOrNull() ?: return
        if (gen != generation) return
        val block = VoiceAIBlock.from(error, if (threadParentId == null) VoiceAIBlock.Scope.ACCOUNT else VoiceAIBlock.Scope.THREAD)
        when {
            block != null -> if (block.isThreadTooLong) {
                // The thread is too long for another reply (#648): the entry may
                // be saved (the answer names it), the refusal is said aloud.
                if ((error as? ApiError)?.body?.extra?.get("user_node_id")?.intValue != null) entrySaved()
                threadTooLong(block)
            } else {
                // A blocked state with its own screen, not a failure: no error
                // sound, but said aloud (#651).
                aiBlock = block
                refused(SpokenRefusal.AI_USAGE)
            }
            (error as? ApiError)?.isSpendCap == true -> {
                // The monthly usage limit (the banner says when it resets): said.
                notices.spendCapped()
                refused(SpokenRefusal.USAGE_LIMIT)
            }
            VoiceApproval.isRefusal(error) -> {
                // A change waits for approval in this thread: its dialog, and said.
                launch { refreshApprovals(openDialog = true) }
                refused(SpokenRefusal.APPROVAL_WAITING)
            }
            error is ApiError.SubscriptionRequired -> {
                // Payments on, no AI replies (#438; the banner says why). When the
                // access ended while this turn was recorded, the server kept the
                // turn and its message is the sentence said here. Not a failure.
                val refusal = SpokenRefusal.fromKeptRecordingMessage(error.text)
                if (refusal != null) {
                    entrySaved()
                    refused(refusal)
                } else {
                    finishQuietly()
                }
            }
            error is ApiError && error.status == 400 -> endTurnWithError(error.userMessage("Could not start the reply."), sound = true)
            else -> endTurnWithError(null, sound = true)
        }
    }

    // MARK: The end of a live conversation

    /**
     * Loore's closing turn after a conversation it took part in: a few words, then it notes
     * things down in silence. For the person the reflection is done, so Record is back at
     * once. With [aloud] the words are played as a reply is when they come ([CallClosing]).
     */
    private fun beginClosing(replyId: Int, aloud: Boolean) {
        val turn = CallClosing(replyId, placeId = threadParentId, aloud = aloud)
        closingPlace = threadParentId
        cueOff()
        gleanAnchor = null
        initialResume = false
        currentNodeId = replyId
        textModeReplyId = replyId
        nodes[replyId] = NodeTrack()
        showClosing(turn.view, replyId)
        if (aloud) {
            state = State.AWAITING_AUDIO
            cueOn()
            startReconcile(generation)
            audio.refreshNowPlaying()
        } else {
            timing.endTurn()
            finishQuietly()
        }
        followClosing(turn, generation)
    }

    private fun showClosing(view: CallClosing.View, replyId: Int) {
        if (view.text != null) lastReplyNodeId = replyId
        threadParentId = view.parent
        replyContent = view.text
        toolCallsMeta = view.meta
        // Nothing (more) is said: its speech is not listened for any longer, and what is
        // playing is heard to its end.
        val isSilent = !view.plays || (view.isOver && view.text == null)
        if (isSilent && (state == State.AWAITING_AUDIO || state == State.PLAYING || state == State.DRAINING)) finishGenerating()
        closing = if (view.line) Closing.NOTING else if (view.text != null) Closing.SAID else Closing.NONE
    }

    private fun followClosing(turn: CallClosing, gen: Int) {
        val replyId = turn.replyId
        llmJob?.cancel()
        llmJob = launch {
            // Counted in questions, not on the clock, which goes on while the phone sleeps.
            var left = (timings.llmGiveUp / timings.llmPoll).toInt()
            closingAnsweredAt = now()
            while (!turn.view.isOver) {
                val result = attempt { backend.llmStatus(replyId) }
                if (gen != generation || !isActive) return@launch
                val status = result.getOrNull()
                val error = (result.exceptionOrNull() as? ApiError)?.status
                left -= 1
                val isLate = isClosingLate
                if (status != null) closingAnsweredAt = now()
                when {
                    status != null ->
                        turn.status(status.status?.raw, status.content, if (isLate) false else status.aloud, status.toolCallsMeta)
                    error == 404 || error == 410 -> turn.gone()
                    isLate -> turn.lost()
                }
                if (left <= 0) turn.lost()
                val view = turn.view
                showClosing(view, replyId)
                if (view.isOver) {
                    closingOver(status, view, replyId)
                } else {
                    if (status != null && view.plays) attachWhenSpoken(status, replyId, gen)
                    delay(millis(timings.llmPoll))
                }
            }
        }
    }

    /** All of it is done: what it proposes waits for the person, as any reply's does. */
    private suspend fun closingOver(status: LLMStatus?, view: CallClosing.View, replyId: Int) {
        gleanAnchor = threadParentId
        if (view.text == null) textModeReplyId = null
        audio.refreshNowPlaying()
        // No more answers: only what is here already is heard to its end.
        if (status == null && (state == State.AWAITING_AUDIO || state == State.PLAYING || state == State.DRAINING)) finishGenerating()
        if (status?.status != TaskStatus.COMPLETED) return
        toastWarnings(status.warnings)
        noteThreadLength(status.threadLength, status.threadLengthMessage)
        launch { refreshApprovals(replyId, openDialog = true) }
        val track = nodes[replyId] ?: return
        track.completed = view.plays
        track.content = view.text
        if (view.plays && needsTTS(track, status)) triggerTTS(replyId, generation)
    }

    /** The server was silent for long (no connection, the phone asleep): nothing begins to sound so long after Stop. */
    private val isClosingLate: Boolean get() = now() - closingAnsweredAt > timings.llmErrorGiveUp

    private fun isTooLateToSpeak(): Boolean {
        if (closing == Closing.NONE || turnHasAudio || !isClosingLate) return false
        finishGenerating()
        return true
    }

    /** Its words stand in the thread; what they said on the screen goes. */
    private fun leaveClosing() {
        if (closing == Closing.NONE) return
        llmJob?.cancel()
        closing = Closing.NONE
        replyContent = null
        toolCallsMeta = null
    }

    /**
     * Whether a recording may begin: between two turns, and during Loore's closing words.
     * Those still to come are never spoken then; and they may have begun after the tap on
     * Record, while the phone asked for the microphone.
     */
    private fun isFree(): Boolean {
        if (closing != Closing.NONE && (state == State.AWAITING_AUDIO || state == State.PLAYING || state == State.DRAINING)) {
            timing.endTurn()
            resetTurn(keepQueue = false)
            state = State.IDLE
        }
        return state == State.IDLE || state == State.DONE
    }

    // MARK: Reply

    /**
     * Link `/voice?resume=<llm id>&parent=<id>`: start in the thinking phase
     * for an existing reply node (its TTS stream replays a completed node).
     */
    fun resumeReply(nodeId: Int, parentId: Int?) {
        if (state != State.IDLE && state != State.DONE) return
        generation += 1
        leaveClosing()
        initialResume = true
        threadParentId = parentId
        // A resumed reply belongs to a thread with messages; Glean waits for it.
        hasRecordedMessage = true
        gleanAnchor = null
        audio.activateForReply()
        cueUsed = 0.0
        cueOn()
        beginReply(nodeId, generation)
    }

    private fun beginReply(nodeId: Int, gen: Int) {
        val wasToClose = closes
        state = State.AWAITING_AUDIO
        // Loore was to close, but an answer that was never heard comes first: they do wait for it.
        if (wasToClose) cueOn()
        currentNodeId = nodeId
        textModeReplyId = nodeId
        nodes[nodeId] = NodeTrack()
        audio.refreshNowPlaying()
        pollReply(nodeId, gen)
        startReconcile(gen)
    }

    /** llm-status every 1.5 s (the source of truth), with the TTS attach rule (C §8.1). */
    private fun pollReply(nodeId: Int, gen: Int) {
        llmJob?.cancel()
        llmJob = launch {
            val deadline = now() + timings.llmGiveUp
            var lastAnswer = now()
            while (isActive && gen == generation && currentNodeId == nodeId && now() < deadline) {
                val result = attempt { backend.llmStatus(nodeId) }
                if (gen != generation || currentNodeId != nodeId || !isActive) return@launch
                val status = result.getOrNull()
                if (status != null) {
                    lastAnswer = now()
                    if (handleLLMStatus(status, nodeId, gen)) return@launch
                } else if (now() - lastAnswer > timings.llmErrorGiveUp) {
                    giveUpOnReply("Can't reach Loore to get the reply. It will be in the thread once it's ready.", nodeId, gen)
                    return@launch
                }
                delay(millis(timings.llmPoll))
            }
            if (!isActive || gen != generation || currentNodeId != nodeId) return@launch
            giveUpOnReply("The reply is taking too long. It will be in the thread once it's ready.", nodeId, gen)
        }
    }

    /**
     * llm-status kept failing or the reply never finished: end the turn instead
     * of thinking (and cueing) forever (M12). Audio already queued stays playable.
     */
    private fun giveUpOnReply(message: String, nodeId: Int, gen: Int) {
        log("giving up on the reply")
        replyFailed(nodeId, gen, message)
    }

    /** Returns true when polling for this node can stop. */
    private suspend fun handleLLMStatus(status: LLMStatus, nodeId: Int, gen: Int): Boolean {
        val track = nodes[nodeId] ?: return true
        if (status.closing && !turnHasAudio) {
            // Known only now: the recording was finalized, or the screen was opened under it.
            beginClosing(nodeId, status.aloud == true)
            return true
        }
        attachWhenSpoken(status, nodeId, gen)
        when (status.status) {
            TaskStatus.COMPLETED -> {
                track.completed = true
                track.content = status.content ?: ""
                track.continuation = status.continuationNodeId
                toastWarnings(status.warnings)
                if (status.continuationNodeId == null) {
                    lastReplyNodeId = nodeId
                    replyContent = status.content ?: ""
                    toolCallsMeta = status.toolCallsMeta
                    if (initialResume) initialResume = false else threadParentId = nodeId
                    // Glean starts under the last finished reply (web `onLLMComplete`).
                    gleanAnchor = threadParentId ?: nodeId
                    // On the turn it is reached (#648): the notice, or the limit's block.
                    noteThreadLength(status.threadLength, status.threadLengthMessage)
                    audio.refreshNowPlaying()
                    // The reply's calls that change the person's data may wait for
                    // their approval: asked once it is written. The dialog opens
                    // when its audio, with the spoken announcement last, is over.
                    launch { refreshApprovals(nodeId, openDialog = true) }
                    askAnnouncement(nodeId, gen)
                }
                val content = (status.content ?: "").trim()
                if (content.isEmpty()) {
                    // Nothing to speak (e.g. only a proposal card): end any chain.
                    val next = status.continuationNodeId
                    if (next == null) {
                        closeStream()
                        finishReply(nodeId, gen)
                    } else {
                        advanceChain(next, gen)
                    }
                    return true
                }
                // A reply spoken while written already streams its audio: no POST
                // /tts (web useVoiceSession skips it for streamed nodes, M9).
                if (needsTTS(track, status)) triggerTTS(nodeId, gen)
                return true
            }
            TaskStatus.FAILED -> {
                if (failureToasted.add(nodeId)) notices.toast(status.error ?: "Response generation failed", 8.0)
                // No reply is coming: Glean stops waiting. It starts under the
                // failed reply, which the server turns into its parent (web `onLLMFailed`).
                gleanAnchor = nodeId
                if (ThreadLength.isRefusal(status.errorCode) && !track.failureHandled) {
                    // Refused before any model call: the thread is too long for
                    // another reply (#648). Said aloud instead of the error sound.
                    track.failureHandled = true
                    closeStream()
                    threadTooLong(VoiceAIBlock.threadTooLong(status.error))
                    return true
                }
                val refusal = SpokenRefusal.fromCode(status.errorCode)
                if (refusal != null && refusal.isAccessEnded && !track.failureHandled) {
                    // Refused before any model call: the account's access ended
                    // after this turn's recording was saved (#438). The toast above
                    // says so; the sentence is said instead of the error sound.
                    track.failureHandled = true
                    closeStream()
                    refused(refusal)
                    return true
                }
                replyFailed(nodeId, gen)
                return true
            }
            TaskStatus.CANCELLED -> {
                // Terminal (the web ignores it and stays on "Thinking…", C §10.13).
                // No error sound: nobody on this phone is waiting for a cancelled reply.
                closeStream()
                textModeReplyId = null
                if (turnHasAudio) finishGenerating() else endTurnWithError(null, sound = false)
                return true
            }
            else -> return false
        }
    }

    /**
     * Attach as soon as TTS is pending/processing (the server chain sets
     * pending at node creation) or the reply is spoken while written.
     */
    private fun attachWhenSpoken(status: LLMStatus, nodeId: Int, gen: Int) {
        val isWritten = (status.status ?: TaskStatus.PENDING).isTerminal
        val tts = status.ttsTaskStatus
        if (nodes[nodeId]?.attached != false || isWritten) return
        if (status.ttsStreaming || tts == TaskStatus.PENDING || tts == TaskStatus.PROCESSING) attachTTS(nodeId, gen)
    }

    /** A written reply whose speech has neither come nor is on its way. */
    private fun needsTTS(track: NodeTrack, status: LLMStatus): Boolean =
        !track.allComplete && !track.restDelivered && !(track.attached && status.ttsStreaming)

    /** `POST /tts` once when the node completes without `all_complete` (idempotent). */
    private suspend fun triggerTTS(nodeId: Int, gen: Int) {
        nodes[nodeId]?.ttsAttemptAt = now()
        val result = attempt { backend.requestTTS(nodeId) }
        val outcome = result.getOrNull()
        if (outcome != null) {
            if (gen != generation || currentNodeId != nodeId) return
            when (outcome) {
                is TTSTriggerOutcome.Ready -> {
                    val track = nodes[nodeId] ?: return
                    if (track.restDelivered || track.allComplete) return
                    if (track.sseDelivered) {
                        // Part of the audio already came as chunks: the whole file
                        // would repeat it. Reconnect; the stream replays the rest and
                        // all_complete (M9).
                        track.attached = false
                        attachTTS(nodeId, gen)
                    } else {
                        deliverFull(nodeId, outcome.url, gen)
                    }
                }
                TTSTriggerOutcome.Started -> if (nodes[nodeId]?.attached != true) attachTTS(nodeId, gen)
            }
            return
        }
        val error = result.exceptionOrNull()
        if (error is ApiError && error.status == null) {
            // Lost without an answer: the reconcile watchdog re-fires it.
            nodes[nodeId]?.ttsAttemptAt = now()
            return
        }
        if (gen != generation || currentNodeId != nodeId) return
        if (nodes[nodeId]?.attached == true) {
            // The stream is delivering this reply (e.g. a 402 after the cap was
            // crossed mid-turn): keep it; reconcile handles a dead stream (M9).
            log("POST /tts failed while the stream is attached; keeping the stream")
            return
        }
        handleTTSFailure(nodeId, gen)
    }

    private fun attachTTS(nodeId: Int, gen: Int) {
        val track = nodes[nodeId] ?: return
        track.attached = true
        if (track.ttsAttemptAt == null) track.ttsAttemptAt = now()
        timing.mark("tts_attach")
        sseJob?.cancel()
        val stream = backend.ttsStream(nodeId, track.highestChunk)
        sseJob = launch {
            try {
                stream.collect { message ->
                    if (gen != generation || currentNodeId != nodeId || !currentCoroutineContext().isActive) throw StopStream()
                    when (message) {
                        is SseMessage.Response -> {
                            handleStreamJSON(nodeId, message.status, message.body, gen)
                            throw StopStream()
                        }
                        is SseMessage.Event -> when (val event = TTSStreamEvent.from(message.event)) {
                            is TTSStreamEvent.ChunkReady -> handleChunk(nodeId, event.chunk)
                            is TTSStreamEvent.AllComplete -> {
                                handleAllComplete(nodeId, event.complete, gen)
                                throw StopStream()
                            }
                            is TTSStreamEvent.Error -> {
                                handleTTSFailure(nodeId, gen)
                                throw StopStream()
                            }
                            TTSStreamEvent.Close -> {
                                // 30-minute server limit: attach again after the last chunk.
                                nodes[nodeId]?.attached = false
                                attachTTS(nodeId, gen)
                                throw StopStream()
                            }
                            TTSStreamEvent.Heartbeat, is TTSStreamEvent.Other -> {}
                        }
                        is SseMessage.Reconnecting -> {}
                    }
                }
            } catch (e: StopStream) {
                // Ended from inside.
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (gen != generation || currentNodeId != nodeId) return@launch
                // HTTP error or too many drops: the reconcile loop takes over.
                nodes[nodeId]?.attached = false
            }
        }
    }

    /**
     * The stream answered JSON (C §5.4): 200 with a URL = the whole file; 400 =
     * TTS status still null (legacy path): attach again later.
     */
    private fun handleStreamJSON(nodeId: Int, status: Int, body: String, gen: Int) {
        val url = runCatching { LooreJson.parseObject(body) }.getOrNull()?.string("tts_url")
        if (status == 200 && url != null) deliverFull(nodeId, url, gen) else nodes[nodeId]?.attached = false
    }

    private fun handleChunk(nodeId: Int, chunk: TTSStreamEvent.Chunk) {
        val track = nodes[nodeId] ?: return
        if (track.restDelivered || isTooLateToSpeak()) return
        if (!receivedChunks.add("$nodeId:${chunk.chunkIndex}")) return
        track.sseDelivered = true
        track.highestChunk = max(track.highestChunk ?: chunk.chunkIndex, chunk.chunkIndex)
        var chapterTitle: String? = null
        if (!track.hadAudio) {
            track.hadAudio = true
            val title = if (track.completed) ChapterTitle.from(track.content) else null
            if (title != null) {
                chapterTitle = title
            } else {
                chapterTitle = ChapterTitle.PLACEHOLDER
                track.provisionalChunk = audio.queue.entryCount
            }
        }
        awaitingNextNode = false
        if (!turnHasAudio) {
            turnHasAudio = true
            timing.mark("chunk_ready", nodeId)
            audio.queue.generatingTTS = true
            audio.queue.loadFirst(chunk.audioUrl, chunk.duration, chapterTitle) { timing.markPlaying() }
        } else {
            audio.queue.append(chunk.audioUrl, chunk.duration, chapterTitle)
        }
        state = State.PLAYING
        audio.refreshNowPlaying()
    }

    private fun handleAllComplete(nodeId: Int, complete: TTSStreamEvent.Complete, gen: Int) {
        val track = nodes[nodeId]
        track?.allComplete = true
        val index = track?.provisionalChunk
        val title = ChapterTitle.from(complete.preview)
        if (index != null && title != null) {
            audio.queue.renameChapter(index, title)
            track?.provisionalChunk = null
        }
        speechOver(nodeId, complete.continuationNodeId ?: track?.continuation, gen)
    }

    /** All of this node's speech is in the queue. After Loore's closing words nothing more is said ([followClosing]). */
    private fun speechOver(nodeId: Int, next: Int?, gen: Int) {
        when {
            closing != Closing.NONE -> finishGenerating()
            next != null -> advanceChain(next, gen)
            else -> finishReply(nodeId, gen)
        }
    }

    /**
     * The turn's final node has all its audio in the queue. While one of the
     * reply's changes waits for approval, the spoken announcement joins the end
     * of the same queue as one more chunk (no chapter: chapters and their starts
     * stay the reply's); then nothing more is coming. The queue keeps waiting
     * for the answer at most `timings.announcementWait`.
     */
    private fun finishReply(nodeId: Int, gen: Int) {
        sseJob?.cancel()
        reconcileJob?.cancel()
        askAnnouncement(nodeId, gen)
        if (announcementAnswered) {
            appendAnnouncement(nodeId)
            finishGenerating()
            return
        }
        val deadline = now() + timings.announcementWait
        announcementWaitJob?.cancel()
        announcementWaitJob = launch {
            while (isActive && gen == generation && !announcementAnswered && now() < deadline) delay(ANNOUNCEMENT_POLL_MS)
            if (!isActive || gen != generation) return@launch
            if (!announcementAnswered) log("approval announcement not in time; the reply ends without it")
            appendAnnouncement(nodeId)
            finishGenerating()
        }
    }

    /** Asks once per reply, as soon as its final node is written, so the answer is usually in before its audio ends. */
    private fun askAnnouncement(nodeId: Int, gen: Int) {
        if (announcementNode == nodeId) return
        announcementNode = nodeId
        announcementAnswered = false
        announcementAnswer = null
        launch {
            val answer = attempt { backend.approvalAnnouncement(nodeId) }.getOrNull()
            if (gen != generation || announcementNode != nodeId) return@launch
            announcementAnswer = answer
            announcementAnswered = true
        }
    }

    private fun appendAnnouncement(nodeId: Int) {
        if (announcementNode != nodeId) return
        val answer = announcementAnswer ?: return
        val url = answer.clip ?: return
        if (turnHasAudio) {
            if (!audio.queue.append(url, answer.duration, null)) return
        } else {
            // The reply had nothing to speak (only a proposal card): the
            // announcement alone, so a listener still hears that a change waits.
            turnHasAudio = true
            audio.queue.generatingTTS = true
            audio.queue.loadFirst(url, answer.duration, null) {}
        }
        awaitingNextNode = false
        state = State.PLAYING
        audio.announcementQueued(nodeId, url)
    }

    /** Nothing more will be appended for this turn. */
    private fun finishGenerating() {
        sseJob?.cancel()
        reconcileJob?.cancel()
        audio.queue.generatingTTS = false
        // Closing words that could not be spoken stand on the ready screen.
        if (closing != Closing.NONE && !turnHasAudio) return finishQuietly()
        if (!turnHasAudio || awaitingNextNode || !audio.queue.hasAudio || state == State.AWAITING_AUDIO) {
            // Nothing (more) to play: leave "Thinking…".
            awaitingNextNode = false
            cueOff()
            if (state != State.PLAYING) state = State.DONE
            if (!turnHasAudio) audio.deactivate()
        }
        audio.refreshNowPlaying()
    }

    /** Within-turn chain (#158): the continuation's audio joins the same queue. */
    private fun advanceChain(next: Int, gen: Int) {
        sseJob?.cancel()
        llmJob?.cancel()
        awaitingNextNode = true
        audio.queue.generatingTTS = true
        currentNodeId = next
        textModeReplyId = next
        nodes[next] = NodeTrack()
        pollReply(next, gen)
        if (state == State.AWAITING_AUDIO || state == State.DRAINING) cueOn()
        audio.refreshNowPlaying()
    }

    /** The node's whole TTS file (POST /tts 200, a JSON stream answer, or REST recovery). */
    private fun deliverFull(nodeId: Int, url: String, gen: Int) {
        if (isTooLateToSpeak()) return
        nodes[nodeId]?.restDelivered = true
        val title = ChapterTitle.from(nodes[nodeId]?.content)
        if (turnHasAudio) {
            audio.queue.append(url, null, title)
        } else {
            turnHasAudio = true
            audio.queue.generatingTTS = true
            audio.queue.loadFirst(url, null, title) { timing.markPlaying() }
        }
        awaitingNextNode = false
        state = State.PLAYING
        speechOver(nodeId, nodes[nodeId]?.continuation, gen)
        audio.refreshNowPlaying()
    }

    /** The reply's audio failed: the server marked its TTS failed, or refused to start it. */
    private fun handleTTSFailure(nodeId: Int, gen: Int) {
        log("TTS failed for the reply")
        replyFailed(nodeId, gen)
    }

    /**
     * The reply will not come, or not all of it: its audio or its text failed,
     * or the turn gave up waiting for it. The error sound says so to someone not
     * looking at the screen (Peter, 2026-10-13); with part of the reply queued,
     * it plays after that audio, not over it. Once per node: the stream and the
     * reconcile checks can both see the same failure.
     */
    private fun replyFailed(nodeId: Int, gen: Int, message: String? = null) {
        if (gen != generation) return
        val track = nodes[nodeId] ?: return
        if (track.failureHandled) {
            // Already handled (sound, red dot): a further message still shows.
            if (message != null) notices.toast(message, 8.0)
            return
        }
        track.failureHandled = true
        if (closing != Closing.NONE) {
            // They are on the screen and in the thread: no alarm after a reflection that is done.
            finishGenerating()
            return
        }
        textModeReplyId = null
        closeStream()
        if (turnHasAudio) {
            if (message != null) notices.toast(message, 8.0)
            errorSoundAfterQueue = generation
            flagError()
            finishGenerating()
            // The queue had already run out (and `queueFinished` did not take the
            // sound): nothing is left to wait for.
            if (errorSoundAfterQueue == generation && state != State.PLAYING && state != State.DRAINING) {
                errorSoundAfterQueue = null
                playErrorSoundThenDeactivate()
            }
        } else {
            endTurnWithError(message, sound = true)
        }
    }

    private fun closeStream() {
        sseJob?.cancel()
        sseJob = null
    }

    // MARK: Recovery (#242)

    /**
     * Reconciles against REST every 7 s while the turn is undelivered, and on
     * foreground: lost /tts trigger, dead or lagging stream. No 60 s safety net:
     * the web's only switches screens for its autoplay block, and ending the
     * turn there dropped a late first chunk (M13).
     */
    private fun startReconcile(gen: Int) {
        reconcileJob?.cancel()
        reconcileJob = launch {
            while (isActive && gen == generation) {
                delay(millis(timings.reconcile))
                if (!isActive || gen != generation) return@launch
                reconcile(foreground = false, gen)
            }
        }
    }

    /** Called when the app returns to the foreground. */
    fun appDidBecomeActive() {
        val gen = generation
        gleanResumed()
        // A change may have been decided on another device meanwhile.
        if (approvalWaiting) launch { refreshApprovalsIfWaiting() }
        if (state == State.RECORDING && isInterrupted) audio.playInterruptionAlert()
        if (!(state == State.AWAITING_AUDIO || state == State.DRAINING || (state == State.PLAYING && audio.queue.generatingTTS))) return
        launch { reconcile(foreground = true, gen) }
    }

    private suspend fun reconcile(foreground: Boolean, gen: Int) {
        val nodeId = currentNodeId ?: return
        val track = nodes[nodeId] ?: return
        val undelivered = state == State.AWAITING_AUDIO || state == State.DRAINING || audio.queue.generatingTTS
        if (!undelivered) return
        // Lost trigger: completed, stream off, last attempt long ago.
        val pending = track.completed && !track.attached && !track.restDelivered && !track.allComplete
        val attemptAt = track.ttsAttemptAt
        if (pending && attemptAt != null && now() - attemptAt > timings.triggerWatchdog) {
            log("TTS watchdog: re-firing the trigger")
            triggerTTS(nodeId, gen)
            return
        }
        if (pending && attemptAt == null) {
            triggerTTS(nodeId, gen)
            return
        }
        if (!track.attached) return
        val status = attempt { backend.ttsStatus(nodeId) }.getOrNull() ?: return
        if (gen != generation || currentNodeId != nodeId) return
        val url = status.audioTtsUrl
        if (status.status == TaskStatus.COMPLETED && url != null) {
            val seen = nodes[nodeId] ?: return
            if (seen.ttsCompletedSeenAt == null) seen.ttsCompletedSeenAt = now()
            val waited = now() - (seen.ttsCompletedSeenAt ?: now())
            if (!foreground && waited < timings.catchUpGrace) {
                delay(millis(timings.catchUpGrace - waited))
                if (gen != generation || currentNodeId != nodeId || nodes[nodeId]?.allComplete != false) return
            }
            val fresh = nodes[nodeId] ?: return
            if (fresh.allComplete || fresh.restDelivered) return
            if (fresh.sseDelivered) {
                log("TTS stream behind a completed node: reconnecting")
                fresh.attached = false
                attachTTS(nodeId, gen)
            } else {
                log("TTS stream silent but complete: delivering the file")
                sseJob?.cancel()
                deliverFull(nodeId, url, gen)
            }
        } else if (status.status == TaskStatus.FAILED) {
            handleTTSFailure(nodeId, gen)
        }
    }

    // MARK: Queue events (wired by the owner)

    /** The queue ran out while TTS is still generating. */
    fun queueDrained() {
        if (state != State.PLAYING) return
        state = State.DRAINING
        cueOn()
        audio.refreshNowPlaying()
    }

    /** Audio is playing again (first chunk, or after a drain). */
    fun queueStartedPlaying() {
        cueOff()
        cueUsed = 0.0 // the wait is over; the next wait gets the whole cue budget
        if (state == State.DRAINING) state = State.PLAYING
        audio.refreshNowPlaying()
    }

    /** The last chunk ended and nothing more is coming. */
    fun queueFinished() {
        if (state != State.PLAYING && state != State.DRAINING) return
        state = State.DONE
        cueOff()
        if (errorSoundAfterQueue == generation) {
            // The rest of the reply's audio failed: say so now that the part that
            // came has played.
            errorSoundAfterQueue = null
            playErrorSoundThenDeactivate()
        } else {
            audio.deactivate()
        }
        audio.refreshNowPlaying()
    }

    /** The person paused the reply (screen, lock screen, headphones out): no cue while the paused queue waits for chunks (M12). */
    fun playbackPaused() {
        if (state == State.DRAINING) cueOff()
    }

    /** Play again while the queue still waits for chunks: the cue resumes. */
    fun playbackResumed() {
        if (state == State.DRAINING && audio.queue.waitingForChunks) cueOn()
    }

    // MARK: Thinking cue

    /**
     * Starts (or re-asserts, after an interruption) the cue, within the current
     * wait's cue budget (`timings.cueCap`, M12).
     */
    private fun cueOn() {
        // After a conversation nobody is told to wait; the phone only stays awake for the closing words.
        if (closes || closing != Closing.NONE) return audio.keepAwake()
        if (cueSince != null) {
            audio.startCue()
            return
        }
        val left = timings.cueCap - cueUsed
        // Under a millisecond left is none (the clock's rounding, not cue time).
        if (left < 0.001) return
        cueSince = now()
        audio.startCue()
        cueCapJob?.cancel()
        cueCapJob = launch {
            delay(millis(left))
            log("thinking cue reached its cap for this wait")
            cueOff()
        }
    }

    private fun cueOff() {
        cueCapJob?.cancel()
        cueCapJob = null
        cueSince?.let {
            cueUsed += now() - it
            cueSince = null
        }
        audio.stopCue()
    }

    // MARK: Glean (#435, #475)

    /**
     * `entry` for the request that starts a fresh thread from the Glean card
     * (not once Glean is off: the server would not mark it either).
     */
    private val entry: String? get() = if (gleanSession && threadParentId == null && userGleans()) "glean" else null

    /**
     * Glean was turned on or off: the lock screen's Glean button follows now.
     * The Voice screen follows by itself ([showsGleanButton] reads [userGleans]).
     */
    fun gleanSettingChanged() {
        if (!gleanSession) return
        audio.refreshNowPlaying()
    }

    /** The server saved the recording as an entry (web `onEntrySaved`): the thread has a message, and Glean waits for this turn's reply. */
    private fun entrySaved(noText: Boolean = false) {
        lastEntryHasNoText = noText
        hasRecordedMessage = true
        gleanAnchor = null
        audio.refreshNowPlaying()
    }

    private fun resetGlean(session: Boolean) {
        gleanJob?.cancel()
        gleanJob = null
        gleanPhase = GleanPhase.Idle
        gleaningDone = false
        gleanSession = session
        hasRecordedMessage = false
        gleanAnchor = null
    }

    /**
     * The Glean button (Voice screen or lock screen). The voice reply stops with
     * its queue, the server starts a glean under [gleanAnchor] (a live call on
     * its default model: no picker in voice, as on the web), and the wait
     * begins; [onGleaningReady] then opens the gleaning in text. The gleaning
     * never goes to TTS. Returns once the request is answered (a lock-screen
     * action waits that long): false when it failed, with a toast saying why
     * (none for the spend cap, whose banner says it).
     */
    suspend fun glean(): Boolean {
        val anchor = gleanAnchor
        if (!canGlean || anchor == null) return false
        gleanPhase = GleanPhase.Starting
        gleaningDone = false
        stopReplyForGlean()
        audio.refreshNowPlaying()
        val result = try {
            attempt { backend.startGlean(anchor, gleanSource()) }
        } catch (e: CancellationException) {
            // The caller went away mid-request: no glean is left half-started.
            if (gleanPhase == GleanPhase.Starting) {
                gleanPhase = GleanPhase.Idle
                audio.refreshNowPlaying()
            }
            throw e
        }
        val answer = result.getOrNull()
        if (answer != null) {
            if (gleanPhase != GleanPhase.Starting) return true // a new conversation meanwhile
            val id = answer.llmNodeId
            if (id == null) {
                gleanPhase = GleanPhase.Idle
                audio.refreshNowPlaying()
                answer.promptNodeId?.let { onGleaningReady?.invoke(it) }
                return true
            }
            gleanPhase = GleanPhase.Waiting(id)
            audio.refreshNowPlaying()
            waitForGleaning(id)
            return true
        }
        val error = result.exceptionOrNull()
        if (gleanPhase != GleanPhase.Starting) return false
        gleanPhase = GleanPhase.Idle
        audio.refreshNowPlaying()
        if ((error as? ApiError)?.isSpendCap == true) {
            notices.spendCapped()
        } else {
            notices.toast((error as? ApiError)?.userMessage(GLEAN_FAILED_MESSAGE) ?: GLEAN_FAILED_MESSAGE, 6.0)
        }
        return false
    }

    /** The voice reply and its queue stop (web: `audio.stop()` before the glean); the server still finishes writing the reply's audio. */
    private fun stopReplyForGlean() {
        if (state == State.IDLE) return
        timing.endTurn()
        resetTurn(keepQueue = false)
        state = State.IDLE
        audio.deactivate()
    }

    /**
     * llm-status every `gleanPoll` until the gleaning finishes or fails, with
     * the reply's limits: no answer for `llmErrorGiveUp`, or `llmGiveUp` in
     * all, ends the wait (the thread page keeps watching).
     */
    private fun waitForGleaning(id: Int) {
        gleanJob?.cancel()
        gleanDeadline = now() + timings.llmGiveUp
        gleanLastAnswer = now()
        // A lock-screen Glean starts with the app in the background.
        gleanInactiveSince = if (appIsActive()) null else now()
        val waiting = GleanPhase.Waiting(id)
        gleanJob = launch {
            var outcome: TaskStatus? = null
            var answer: LLMStatus? = null
            while (isActive && gleanPhase == waiting) {
                val status = attempt { backend.llmStatus(id) }.getOrNull()
                if (status != null) {
                    gleanLastAnswer = now()
                    val s = status.status
                    if (s != null && s.isTerminal) {
                        outcome = s
                        answer = status
                        break
                    }
                }
                // Otherwise transient: asked again below.
                if (!isActive || gleanPhase != waiting) return@launch
                if (gleanLimitReached()) break
                delay(millis(timings.gleanPoll))
            }
            if (!isActive || gleanPhase != waiting) return@launch
            if (outcome == null) {
                // One more question before giving up: the gleaning may be in.
                val last = attempt { backend.llmStatus(id) }.getOrNull()
                val s = last?.status
                if (s != null && s.isTerminal) {
                    outcome = s
                    answer = last
                }
            }
            if (!isActive || gleanPhase != waiting) return@launch
            if (outcome == TaskStatus.FAILED && SpokenRefusal.fromCode(answer?.errorCode) == SpokenRefusal.GLEANED_THROUGH) {
                gleanRefused(SpokenRefusal.GLEANED_THROUGH, answer?.error)
                return@launch
            }
            if (outcome == TaskStatus.FAILED && (answer?.errorCode ?: "") in GleanSources.otherSourceRefusals) {
                gleanFoundNothingNew(answer?.error)
                return@launch
            }
            gleaningLanded(id, outcome)
        }
    }

    /**
     * A news or World risks glean with nothing (more) to read (NEWS_GLEAN_V1):
     * refused before any model call. Shown, and the Voice screen stays, as the
     * web's Voice page does; nothing is said aloud (the web says nothing either).
     * With the app in the background (a lock-screen Glean) the toast is not
     * seen, so the same sentence also comes as a notification.
     */
    private fun gleanFoundNothingNew(message: String?) {
        gleanPhase = GleanPhase.Idle
        gleanJob = null
        gleanInactiveSince = null
        gleaningDone = false
        audio.refreshNowPlaying()
        val trimmed = message?.trim() ?: ""
        val text = trimmed.ifEmpty { GleanSources.NOTHING_NEW_TEXT }
        notices.toast(text, 8.0)
        if (!appIsActive()) notices.notify(LocalNotice.GLEAN_NOTHING_NEW, text)
    }

    /**
     * The thread has gleaned all of today's tweets (#717): the server refused
     * the Glean before any model call. Said aloud and shown, as the other
     * refusals are (web: VoicePage); the Voice screen stays, as there is no
     * gleaning to open, and the conversation stays where it was, Glean under
     * the same message.
     */
    private fun gleanRefused(refusal: SpokenRefusal, message: String?) {
        gleanPhase = GleanPhase.Idle
        gleanJob = null
        gleanInactiveSince = null
        gleaningDone = false
        audio.refreshNowPlaying()
        notices.toast(message ?: refusal.text, 8.0)
        speakThenDeactivate(refusal)
    }

    /** The wait's limits (`llmGiveUp` in all, `llmErrorGiveUp` without an answer), only while the app is active. */
    private fun gleanLimitReached(): Boolean {
        if (!appIsActive()) return false
        val t = now()
        return t >= gleanDeadline || t - gleanLastAnswer > timings.llmErrorGiveUp
    }

    /** The app went to the background: the glean wait's limits pause. */
    fun appDidEnterBackground() {
        if (gleanAccepted && gleanInactiveSince == null) gleanInactiveSince = now()
    }

    /**
     * Back in the foreground: the time away does not count against the wait,
     * and the no-answer limit starts again (the first poll after waking may fail).
     */
    private fun gleanResumed() {
        if (!gleanAccepted) return
        gleanInactiveSince?.let { gleanDeadline += now() - it }
        gleanInactiveSince = null
        gleanLastAnswer = now()
    }

    /**
     * The gleaning finished, failed, or the wait gave up: it opens in text, and
     * in every case the conversation moves to it, a step in the conversation
     * (web: Voice from a gleaning records under it, and Glean again starts there).
     */
    private fun gleaningLanded(id: Int, outcome: TaskStatus?) {
        gleanPhase = GleanPhase.Idle
        gleanJob = null
        gleanInactiveSince = null
        if (state == State.IDLE || state == State.DONE) threadParentId = id
        gleanAnchor = id
        gleaningDone = outcome == TaskStatus.COMPLETED
        audio.refreshNowPlaying()
        onGleaningReady?.invoke(id)
    }

    // MARK: Changes waiting for approval

    /**
     * Asks the server for the thread's waiting calls ([nodeId], else the
     * conversation's node). [openDialog]: the dialog opens by itself once nothing
     * plays (a reply just written, a thread just opened). A failed request keeps
     * what was known.
     */
    suspend fun refreshApprovals(nodeId: Int? = null, openDialog: Boolean) {
        val node = nodeId ?: approvalsNodeId ?: return
        val epoch = approvalsEpoch
        val items = attempt { backend.pendingApprovals(node) }.getOrNull() ?: return
        if (epoch != approvalsEpoch) return
        approvalsListedNode = node
        setApprovals(items, node)
        if (openDialog && items.isNotEmpty()) {
            approvalDialogWanted = true
            openApprovalDialogIfDue()
        }
    }

    /**
     * Asks again only while something waits: the app came back, the Voice
     * screen returned, or a call was decided on the thread screen. A thread
     * with nothing waiting costs no request.
     */
    suspend fun refreshApprovalsIfWaiting(openDialog: Boolean = false) {
        if (!approvalWaiting) return
        refreshApprovals(openDialog = openDialog)
    }

    /** The dialog decided calls: what still waits. With nothing left, Record (the lock screen's too) is offered again at once. */
    fun approvalsChanged(items: List<ToolApproval>) {
        setApprovals(items, null)
    }

    /** The Voice screen showed the dialog. */
    fun approvalDialogOpened() {
        approvalDialogDue = false
    }

    private fun setApprovals(items: List<ToolApproval>, listedFor: Int?) {
        waitingApprovals = items
        if (items.isEmpty()) {
            approvalDialogWanted = false
            approvalDialogDue = false
        }
        if (listedFor != null) onApprovalsListed?.invoke(listedFor, items)
        audio.refreshNowPlaying()
    }

    /**
     * Opens the dialog when it is wanted and nothing plays: after the reply's
     * audio ended (`done`), or between turns. A reply the person paused keeps
     * the dialog closed (the screen's Review opens it).
     */
    private fun openApprovalDialogIfDue() {
        if (!approvalDialogWanted || !approvalWaiting || !(state == State.IDLE || state == State.DONE)) return
        approvalDialogWanted = false
        approvalDialogDue = true
    }

    private fun clearApprovals() {
        approvalsEpoch += 1
        approvalsListedNode = null
        waitingApprovals = emptyList()
        approvalDialogWanted = false
        approvalDialogDue = false
    }

    // MARK: Cancel and reset

    /**
     * The ✕ under "Thinking…", or lock-screen "next" while thinking (web
     * `handleCancelProcessing`). The server keeps generating.
     */
    fun cancelProcessing() {
        // Not while Stop is still uploading: that would drop the recording before
        // finalize (a second "next" press, M11). The web cancels only once thinking.
        if (state == State.STOPPING) return
        timing.endTurn()
        // No reply is coming for this turn, so Glean stops waiting for it and
        // starts under the person's message (web `onCancelled`, #514).
        val userNodeId = turnUserNodeId
        if (userNodeId != null && gleanAnchor == null && hasRecordedMessage) gleanAnchor = userNodeId
        resetTurn(keepQueue = false)
        state = State.IDLE
        audio.deactivate()
        audio.refreshNowPlaying()
    }

    /**
     * The server has not opened the recording: what was said waits on the phone for one. The
     * start flow discards the session that may still come. Whether anything is kept.
     */
    private fun keepUnopened(): Boolean {
        if (!isLive || state != State.STARTING) return false
        val said = live?.takeKept() ?: return false
        return onLeftUnopened?.invoke(said, threadParentId, usageAtStart) == true
    }

    /**
     * The sign-in is over, by the person or by the server (401; also as the answer to the
     * start, before that has failed here). First what the server has no recording for: the
     * conversation lets go of it. Whether it is kept, for the account that said it.
     */
    fun signedOut(): Boolean {
        val isKept = keepUnopened()
        live?.signedOut()
        tearDown()
        return isKept
    }

    /** Leaving the Voice screen (the web's unmount cleanup). */
    fun tearDown() {
        timing.endTurn()
        // Left mid-recording (#753): the recorder queues the unfinished segment
        // with the others, so the recovery banner has everything said, and is
        // free at once (`resetTurn`'s cancel finds nothing running). Then a
        // recording with no earlier piece and under the shortest kept recording
        // (a Record tapped by accident) is discarded; one whose chunks are all on
        // the server is released, so the next Voice screen offers it at once;
        // one with chunks still on the phone is left as it is, and so is one this
        // phone continued meanwhile. In `STARTING` the recorder runs only for a
        // continued session waiting for its claim, which sends nothing (#388);
        // `sessionId` may still name the last turn's session, and a new session
        // created meanwhile is discarded by the start flow.
        keepUnopened()
        if (isLive) {
            // It ends the recording, and the server says whether something of it is left to offer.
            isLeaving = true
            endLive()
        }
        if (state == State.RECORDING || state == State.STARTING) {
            recorder.leave(release = { backend.release(it) }, discard = { backend.discard(it) })
        }
        resetTurn(keepQueue = false)
        state = State.IDLE
        aiBlock = null
        lengthNotice = false
        // A refusal's sentence goes with the screen (#648).
        stopSpeech()
        // The next Voice screen is a new conversation, not a reply to this one.
        threadParentId = null
        lastReplyNodeId = null
        resetGlean(session = false)
        clearApprovals()
        audio.deactivate()
        audio.voiceConversationEnded()
        audio.refreshNowPlaying()
    }

    private fun resetTurn(keepQueue: Boolean) {
        generation += 1
        listOf(flowJob, tickJob, llmJob, sseJob, reconcileJob, announcementWaitJob).forEach { it?.cancel() }
        flowJob = null
        tickJob = null
        llmJob = null
        sseJob = null
        reconcileJob = null
        announcementWaitJob = null
        announcementNode = null
        announcementAnswered = false
        announcementAnswer = null
        if (state == State.RECORDING || state == State.STARTING) recorder.cancel()
        cueOff()
        if (!keepQueue) {
            // Unloaded, not only stopped: a cancelled turn must not leave the last
            // reply on the lock screen, where play (or the next press) replays it.
            audio.queue.stop()
            audio.queue.close()
            audio.queue.generatingTTS = false
        }
        endInterruption()
        sessionId = null
        currentNodeId = null
        textModeReplyId = null
        nodes = mutableMapOf()
        receivedChunks = mutableSetOf()
        turnHasAudio = false
        awaitingNextNode = false
        isPaused = false
        closing = Closing.NONE
        replyContent = null
        toolCallsMeta = null
    }

    private fun finishQuietly() {
        cueOff()
        state = State.IDLE
        audio.deactivate()
        audio.refreshNowPlaying()
    }

    // MARK: Refusals said aloud (#648, #651)

    /**
     * The thread is too long for another AI reply (a refused start, a recording
     * whose reply was skipped, a reply the server refused): the turn ends, the
     * sentence is said aloud, and the screen shows the block with a way to start
     * a new thread. Not a failure: no error sound and no red dot.
     */
    private fun threadTooLong(block: VoiceAIBlock) {
        listOf(llmJob, sseJob, reconcileJob, tickJob).forEach { it?.cancel() }
        textModeReplyId = null
        cueOff()
        audio.queue.generatingTTS = false
        aiBlock = block
        state = State.IDLE
        audio.refreshNowPlaying()
        speakThenDeactivate(SpokenRefusal.THREAD_TOO_LONG)
    }

    /**
     * A turn the server refused after the recording (a recording saved without
     * a reply, the legacy reply request): the turn ends quietly, as before, and
     * the refusal's sentence says why (#651). Not a failure: no error sound.
     */
    private fun refused(refusal: SpokenRefusal) {
        listOf(llmJob, sseJob, reconcileJob, tickJob).forEach { it?.cancel() }
        textModeReplyId = null
        cueOff()
        audio.queue.generatingTTS = false
        state = State.IDLE
        audio.refreshNowPlaying()
        speakThenDeactivate(refusal)
    }

    /**
     * A record press where Voice mode is already known to be closed for a
     * thread too long (the lock screen's Record, also on Continue while the
     * reply plays): the reply stops, as Continue stops it, and the sentence says
     * why, as a refused start does. Returns once it has been said.
     */
    suspend fun announceBlock() {
        val block = aiBlock ?: return
        if (!block.isThreadTooLong || !(phase == Phase.READY || phase == Phase.PLAYBACK)) return
        announce(SpokenRefusal.THREAD_TOO_LONG)
    }

    /**
     * A record press refused for the monthly usage limit already known on this
     * phone (#651): the Voice screen's Record and Continue, the lock screen's
     * Record. Said aloud as [announceBlock] says the thread's length, the reply
     * stopped first as Continue stops it; returns once it has been said.
     */
    suspend fun announceUsageLimit() {
        if (!(phase == Phase.READY || phase == Phase.PLAYBACK) || isGleaning) return
        announce(SpokenRefusal.USAGE_LIMIT)
    }

    /**
     * The lock screen's Record while a change waits for approval (a card not yet
     * updated, #651): said aloud when nothing plays. A reply that plays goes on
     * (replaying it stays possible, Peter, 2026-11-12), and its own announcement
     * says it at its end. Returns once it has been said.
     */
    suspend fun announceApprovalWaiting() {
        if (!approvalWaiting || !(state == State.IDLE || state == State.DONE)) return
        if (audio.queue.hasAudio && audio.queue.isPlaying) return
        speakThenDeactivate(SpokenRefusal.APPROVAL_WAITING)
        untilSpoken()
    }

    /**
     * The refusal's sentence for a press refused on the phone. Never over a
     * reply (review of #675): a turn in progress ends, as Continue ends it, and
     * a finished reply being replayed (the turn stays `DONE` then) stops, still
     * loaded and replayable.
     */
    private suspend fun announce(refusal: SpokenRefusal) {
        if (state != State.IDLE && state != State.DONE) {
            timing.endTurn()
            resetTurn(keepQueue = false)
            state = State.IDLE
            audio.refreshNowPlaying()
        } else if (audio.queue.hasAudio && audio.queue.isPlaying) {
            audio.queue.stop()
            audio.refreshNowPlaying()
        }
        speakThenDeactivate(refusal)
        untilSpoken()
    }

    /** Returns once the sentence being said (if any) has been said, or stopped. */
    suspend fun untilSpoken() {
        while (true) {
            val job = speechJob ?: return
            job.join()
            if (speechJob === job) speechJob = null
        }
    }

    /**
     * The sentence, then the audio's end (as the error sound: releasing the
     * audio while it is said would cut it off). Only the latest sentence ends
     * it: a second refusal's sentence starts while the first is said, and the
     * first one's end must not cut it off. A new turn meanwhile keeps the audio.
     */
    private fun speakThenDeactivate(refusal: SpokenRefusal) {
        speechToken += 1
        val token = speechToken
        val gen = generation
        speechJob = launch {
            audio.speak(refusal)
            if (token != speechToken) return@launch
            speechJob = null
            if (gen != generation || !(state == State.IDLE || state == State.DONE)) return@launch
            audio.deactivate()
        }
    }

    /**
     * A new recording starts (or Voice closes): the sentence stops at once, so
     * the microphone never hears it, and its end leaves the audio alone.
     */
    private fun stopSpeech() {
        if (speechJob == null) return
        speechToken += 1
        speechJob = null
        audio.stopSpeaking()
    }

    /**
     * How close the thread the last reply reached is to its limit (#648; the
     * reply's llm-status `thread_length`, or the screen's availability): the
     * notice line under the record button, or at the limit the block, shown
     * without being said (nothing was refused yet; the next record press says
     * it). Not while a recording runs.
     */
    fun noteThreadLength(length: ThreadLength?, message: String? = null) {
        if (phase == Phase.RECORDING) return
        when (length) {
            ThreadLength.LIMIT -> {
                aiBlock = VoiceAIBlock.threadTooLong(message)
                lengthNotice = false
            }
            ThreadLength.NOTICE -> lengthNotice = true
            null -> lengthNotice = false
        }
    }

    private fun endTurnWithError(message: String?, sound: Boolean) {
        if (message != null) notices.toast(message, 8.0)
        listOf(llmJob, sseJob, reconcileJob, tickJob).forEach { it?.cancel() }
        textModeReplyId = null
        cueOff()
        audio.queue.generatingTTS = false
        state = State.IDLE
        flagError()
        if (sound) playErrorSoundThenDeactivate() else audio.deactivate()
        audio.refreshNowPlaying()
    }

    /**
     * The error sound, then the audio's end. Releasing the audio while the sound
     * plays would cut it off. A new turn meanwhile keeps the audio.
     */
    private fun playErrorSoundThenDeactivate() {
        audio.playErrorSound()
        val gen = generation
        launch {
            delay(millis(timings.errorSound))
            if (gen == generation) audio.deactivate()
        }
    }

    private fun flagError() {
        hasError = true
        errorDotJob?.cancel()
        errorDotJob = launch {
            delay(millis(timings.errorDot))
            hasError = false
        }
    }

    private fun toastWarnings(warnings: List<String>) {
        for (warning in warnings) {
            if (toastedWarnings.add(warning)) notices.toast(warning, 8.0)
        }
    }

    /** Runs [block]; a failure is returned, a cancellation goes on up. */
    private inline fun <T> attempt(block: () -> T): Result<T> = try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Result.failure(e)
    }

    companion object {
        /** The error sound's length in seconds (design §3.16). */
        const val ERROR_SOUND_LENGTH = ToneSynth.ERROR_SOUND_LENGTH

        private const val ANNOUNCEMENT_POLL_MS = 50L

        const val START_FAILED_MESSAGE = "Could not start recording. Please try again."

        /** INTRODUCED CONSTANT (the web's): the second tap of a double tap on Stop comes within this many seconds, and is no Record. */
        const val RECORD_AFTER_STOP = 0.6

        /** In its place when the microphone had heard something before the start failed. */
        const val SAID_IS_KEPT_MESSAGE = "Loore can't be reached right now. What you said is kept and will be sent later."
        const val SAID_WHILE_SIGNED_OUT_MESSAGE = "You're signed out. What you said is kept and is offered when you sign in again."
        const val MICROPHONE_FAILED_MESSAGE =
            "The microphone could not start. Close other apps using it (calls, voice memos) and try again."
        const val OTHER_FORMAT_MESSAGE = "This recording was started in a browser that records in another format, " +
            "so it can only be continued there."
        const val NOT_SENT_MESSAGE =
            "Your recording could not be sent. It is kept on the server: open Voice again to continue or discard it."
        const val TRANSCRIPTION_FAILED_MESSAGE = "Transcription failed. Please try again."
        const val GLEAN_FAILED_MESSAGE = "Could not start the glean."

        /** A live conversation ended by itself (the web's words). */
        const val NOBODY_SPOKE_MESSAGE = "Loore stopped listening because nobody had spoken for three minutes."

        /** Stop of a live conversation was refused, and that answer never came here (the web's words). */
        const val SAVED_WITHOUT_REPLY_MESSAGE = "What you said is saved, but Loore didn't answer it."

        /** "Continue recording" could not claim the session (#388) and the server gave no reason (no connection). */
        const val CLAIM_FAILED_MESSAGE = VoiceRecorder.CLAIM_FAILED_MESSAGE

        /** Stop found chunks the server does not have (no connection): nothing is finalized. */
        const val MISSING_CHUNKS_MESSAGE = "Part of your recording hasn't reached Loore yet (no connection?). It is kept " +
            "on this phone and uploads when you're back online: then open Voice to continue or discard it."

        fun isAlreadyFinalizing(error: ApiError): Boolean =
            error.status == 400 && error.userMessage("").contains("not in recording state")

        /** Seconds to a coroutine delay; a positive time waits at least 1 ms. */
        private fun millis(seconds: Double): Long = if (seconds <= 0) 0 else max(1L, (seconds * 1000).roundToLong())
    }
}

/**
 * Where a voice turn's wait goes (#371; port of `VoiceTiming`, web
 * `utils/voiceTiming.js`). Marks `rec_stop`, `finalize_acked`,
 * `llm_node_known`, `tts_attach`, `chunk_ready`, `playing` (never
 * `autoplay_blocked`: the app starts the reply itself). Failures are
 * ignored; timing never affects the turn.
 */
class VoiceTiming(private val backend: VoiceBackend, private val scope: CoroutineScope) {
    private class Turn(var nodeId: Int?, val marks: MutableMap<String, Double>, var sent: Boolean = false)

    private var turn: Turn? = null

    /** Milliseconds on the wall clock (the server's clock is compared with it). */
    var now: () -> Double = { System.currentTimeMillis().toDouble() }

    val marks: Map<String, Double> get() = turn?.marks?.toMap() ?: emptyMap()

    fun startTurn() {
        turn = Turn(null, mutableMapOf("rec_stop" to now()))
    }

    fun endTurn() {
        turn = null
    }

    fun setTurnNode(nodeId: Int) {
        val current = turn ?: return
        if (current.nodeId == null) current.nodeId = nodeId
    }

    fun mark(stage: String, nodeId: Int? = null) {
        val current = turn ?: return
        if (current.marks.containsKey(stage)) return
        if (nodeId != null && current.nodeId != nodeId) return
        current.marks[stage] = now()
    }

    /** First audio is playing: send the marks once, with the clock offset. */
    fun markPlaying() {
        val current = turn ?: return
        if (current.sent || current.marks["chunk_ready"] == null) return
        current.marks["playing"] = now()
        current.sent = true
        val nodeId = current.nodeId ?: return
        val marks = current.marks.toMap()
        scope.launch {
            var bestRtt = Double.MAX_VALUE
            var bestOffset = 0.0
            repeat(3) {
                val t0 = now()
                val server = try {
                    backend.timingClock()
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    return@launch
                }
                val t1 = now()
                val rtt = t1 - t0
                if (rtt < bestRtt) {
                    bestRtt = rtt
                    bestOffset = server * 1000 - (t0 + t1) / 2
                }
            }
            backend.postTiming(nodeId, marks, bestOffset, bestRtt)
        }
    }
}

/**
 * The route's `parent` / `resume`, applied once per Voice screen (the web reads
 * them from the URL at mount, M10). The screen appears again after a tab
 * switch or after Text Mode is closed; re-applying would fork the conversation
 * back to the route's parent, or replay the resumed reply.
 */
class VoiceRouteParameters(
    val parentId: Int?,
    val resumeLLMId: Int?,
    /** `?glean=1`: a Glean session (#435). Only for a person who gleans (a copied link does nothing without Glean). */
    val glean: Boolean = false,
) {
    var applied = false
        private set

    /**
     * A new Voice screen is a new conversation, as a new page is on the web: the
     * controller outlives screens, so a finished or still-playing turn is set
     * aside first. Otherwise "Voice Mode" on an earlier node showed the old
     * session instead of branching there, and a Voice screen without `parent`
     * replied to the last thread. A recording in progress is kept: it is the
     * person's live audio.
     */
    fun applyOnce(voice: VoiceTurnController, gleanEnabled: Boolean = false) {
        if (applied) return
        applied = true
        if (voice.phase == VoiceTurnController.Phase.RECORDING) return
        voice.startNewConversation(parentId, glean && gleanEnabled)
        if (resumeLLMId != null) voice.resumeReply(resumeLLMId, parentId)
    }
}
