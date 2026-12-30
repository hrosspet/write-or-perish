package org.loore.core.voice

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import org.junit.Assert.assertTrue
import org.loore.core.audio.PcmSource
import org.loore.core.audio.RecordingDevice
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.UploadOutcome
import org.loore.core.call.CallAlone
import org.loore.core.call.CallAlong
import org.loore.core.call.CallOutcome
import org.loore.core.call.CallOver
import org.loore.core.feature.ToolApproval
import org.loore.core.json.LooreJson
import org.loore.core.model.DeletedAccount
import org.loore.core.model.GleanSources
import org.loore.core.model.LLMStatus
import org.loore.core.net.ApiError
import org.loore.core.net.SseEvent
import org.loore.core.net.SseMessage
import org.loore.core.state.RecordingHooks
import org.loore.core.text.SpendCap

// The voice turn state machine against fakes (port of the fakes of
// `VoiceTurnTests.swift`): no network, no microphone, no audio output. Time is
// the test scheduler's: every wait below is virtual.

private fun millis(seconds: Double) = (seconds * 1000).toLong()

class FakeVoiceBackend(private val now: () -> Double) : VoiceBackend {
    val log = mutableListOf<String>()
    var startResult: Result<StreamingInitResponse> = Result.success(StreamingInitResponse("sid-1", 7, null))
    var finalizeError: Throwable? = null
    var statuses = mutableListOf<StreamingSessionStatus>()
    val llmStatuses = mutableMapOf<Int, List<LLMStatus>>()
    val ttsTrigger = mutableMapOf<Int, TTSTriggerOutcome>()
    val ttsTriggerError = mutableMapOf<Int, Throwable>()
    val ttsStatuses = mutableMapOf<Int, TTSStatus>()
    val streams = mutableMapOf<Int, Channel<SseMessage>>()
    val streamRequests = mutableListOf<Pair<Int, Int?>>()
    val timingPosts = mutableListOf<Pair<Int, Map<String, Double>>>()
    var legacyResult: VoiceSessionResponse? = null
    var legacyError: Throwable? = null

    /** Seconds `startSession` takes (cancellable, as a request is). */
    var startDelay = 0.0

    /** What the app does before the caller has the answer to its start (a 401 ends the sign-in first). */
    var beforeStartAnswers: () -> Unit = {}

    override suspend fun startSession(parentId: Int?, aiUsage: String): StreamingInitResponse {
        log += "init parent=${parentId ?: "nil"} ai=$aiUsage"
        if (startDelay > 0) delay(millis(startDelay))
        beforeStartAnswers()
        return startResult.getOrThrow()
    }

    /** `next_chunk_index` null: the turn continues from the listed chunk count. */
    var claimResult: Result<StreamingClaimResponse> = Result.success(StreamingClaimResponse(null))
    val claimed = mutableListOf<String>()

    /** The sessions claimed although another device still holds them ("Continue here"). */
    val takenOver = mutableListOf<String>()

    /** Seconds the claim takes. */
    var claimDelay = 0.0

    override suspend fun claimSession(sessionId: String, takeOver: Boolean): StreamingClaimResponse {
        claimed += sessionId
        if (takeOver) takenOver += sessionId
        if (claimDelay > 0) delay(millis(claimDelay))
        return claimResult.getOrThrow()
    }

    override fun uploadUrl(sessionId: String): String = "/api/drafts/streaming/$sessionId/audio-chunk"

    override suspend fun finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?) {
        log += "finalize total=$totalChunks parent=${parentId ?: "nil"} model=${model ?: "nil"}" + (entry?.let { " entry=$it" } ?: "")
        finalizeError?.let { throw it }
    }

    var statusError: Throwable? = null

    override suspend fun sessionStatus(sessionId: String): StreamingSessionStatus {
        log += "status"
        statusError?.let { throw it }
        return if (statuses.size > 1) statuses.removeAt(0) else statuses[0]
    }

    override suspend fun legacyVoice(
        content: String,
        model: String?,
        aiUsage: String?,
        parentId: Int?,
        sessionId: String?,
        entry: String?,
    ): VoiceSessionResponse {
        log += "legacy" + (entry?.let { " entry=$it" } ?: "")
        legacyError?.let { throw it }
        return legacyResult ?: throw ApiError.Server(500, null)
    }

    /** Answers that fail before `llmStatuses` is used again (a dropped connection). */
    val llmStatusFailures = mutableMapOf<Int, Int>()

    override suspend fun llmStatus(nodeId: Int): LLMStatus {
        val failures = llmStatusFailures[nodeId]
        if (failures != null && failures > 0) {
            llmStatusFailures[nodeId] = failures - 1
            throw ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline")
        }
        val list = llmStatuses[nodeId]
        if (list.isNullOrEmpty()) throw ApiError.Transport(ApiError.TransportKind.OTHER, "none")
        if (list.size > 1) llmStatuses[nodeId] = list.drop(1)
        return list[0]
    }

    var gleanResult: Result<GleanStartResponse> = Result.success(GleanStartResponse(900))

    override suspend fun startGlean(nodeId: Int, source: String?): GleanStartResponse {
        // "glean <node>" for the tweets (People, or no source); the source after it otherwise.
        log += if (source == null || source == GleanSources.PEOPLE) "glean $nodeId" else "glean $nodeId $source"
        return gleanResult.getOrThrow()
    }

    override suspend fun requestTTS(nodeId: Int): TTSTriggerOutcome {
        log += "tts $nodeId"
        ttsTriggerError[nodeId]?.let { throw it }
        return ttsTrigger[nodeId] ?: TTSTriggerOutcome.Started
    }

    /**
     * Seconds `ttsStatus` takes. The answer still comes when the asking job is
     * cancelled meanwhile (as for the untracked foreground check).
     */
    var ttsStatusDelay = 0.0
    var ttsStatusCalls = 0
    var ttsStatusAnswers = 0

    override suspend fun ttsStatus(nodeId: Int): TTSStatus {
        ttsStatusCalls += 1
        if (ttsStatusDelay > 0) withContext(NonCancellable) { delay(millis(ttsStatusDelay)) }
        val status = ttsStatuses[nodeId] ?: throw ApiError.Transport(ApiError.TransportKind.OTHER, "none")
        ttsStatusAnswers += 1
        return status
    }

    override fun ttsStream(nodeId: Int, lastChunk: Int?): Flow<SseMessage> {
        streamRequests += nodeId to lastChunk
        log += "attach $nodeId"
        val channel = Channel<SseMessage>(Channel.UNLIMITED)
        streams[nodeId] = channel
        return channel.receiveAsFlow()
    }

    val discarded = mutableListOf<String>()

    override suspend fun discard(sessionId: String) {
        log += "discard"
        discarded += sessionId
    }

    /**
     * `GET /api/tool-approvals?node=`: the waiting calls per node asked (none
     * listed: nothing waits). Not in [log], so the turn sequences stay as they were.
     */
    val approvalLists = mutableMapOf<Int, List<ToolApproval>>()
    val approvalRequests = mutableListOf<Int>()
    var approvalError: Throwable? = null

    override suspend fun pendingApprovals(nodeId: Int): List<ToolApproval> {
        approvalRequests += nodeId
        approvalError?.let { throw it }
        return approvalLists[nodeId] ?: emptyList()
    }

    /** Per node (none: nothing waits, no clip). [announcementDelay]: seconds the answer takes. */
    val announcements = mutableMapOf<Int, ApprovalAnnouncement>()
    val announcementRequests = mutableListOf<Int>()
    var announcementDelay = 0.0

    override suspend fun approvalAnnouncement(nodeId: Int): ApprovalAnnouncement {
        announcementRequests += nodeId
        if (announcementDelay > 0) withContext(NonCancellable) { delay(millis(announcementDelay)) }
        return announcements[nodeId] ?: ApprovalAnnouncement(0)
    }

    override suspend fun timingClock(): Double = now()

    override suspend fun postTiming(nodeId: Int, marks: Map<String, Double>, offsetMs: Double, rttMs: Double) {
        timingPosts += nodeId to marks
    }

    // Helpers

    fun push(nodeId: Int, event: String, json: String) {
        streams[nodeId]?.trySend(SseMessage.Event(SseEvent(event, json)))
    }
}

class FakeRecorder(private val scope: CoroutineScope) : VoiceRecording {
    override var elapsed = 0.0
    override var onSourceEnded: (() -> Unit)? = null
    override var onFatal: ((String) -> Unit)? = null
    override var onElsewhere: ((String) -> Unit)? = null
    override var onLimit: ((String) -> Unit)? = null
    override var onRefused: (() -> Unit)? = null
    override var onSourceFailed: (() -> Unit)? = null
    var outcome = UploadOutcome(produced = 2, stored = 2, failed = emptyList())
    var startError: Exception? = null
    var audio: FakeAudio? = null
    val calls = mutableListOf<String>()

    /** The session recording now (null: nothing runs), and whether its chunks wait for the claim. */
    private var running: String? = null
    private var holding = false

    override fun start(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) {
        calls += "start $sessionId from $firstChunkIndex"
        startError?.let { throw it }
        elapsed = elapsedOffset + 3
        running = sessionId
        holding = false
    }

    override fun startHoldingChunks(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) {
        calls += "start $sessionId holding from $firstChunkIndex"
        startError?.let { throw it }
        elapsed = elapsedOffset + 3
        running = sessionId
        holding = true
    }

    override fun releaseHeldChunks(firstChunkIndex: Int) {
        calls += "release from $firstChunkIndex"
        holding = false
    }

    // Not in [calls]: a recording without a live conversation has neither.
    override var storeOnly = false
    var cuts = 0
        private set
    override fun cut(): Int {
        cuts += 1
        return cuts
    }

    var resumeError: Exception? = null

    override fun pause() {
        calls += "pause"
    }

    override fun resume() {
        calls += "resume"
        resumeError?.let { throw it }
    }

    override fun interrupt() {
        calls += "interrupt"
    }

    /** Seconds `stop()` takes (the last uploads). */
    var stopDelay = 0.0

    override suspend fun stop(): UploadOutcome {
        calls += "stop"
        running = null
        audio?.events?.add("recorder.stop")
        if (stopDelay > 0) delay(millis(stopDelay))
        return outcome
    }

    override fun cancel() {
        calls += "cancel"
        running = null
    }

    /** Whether the recording so far is worth keeping (an earlier piece, or the shortest kept recording of audio). */
    var hasProducedChunks = true

    /** What a leave of a recording worth keeping reports (default: all stored). */
    var leaveResult: RecordingLeft? = null

    /** Like the real recorder: one with nothing worth keeping is forgotten and discarded, any other let go. */
    override fun leave(offered: Boolean, discard: suspend (String) -> Unit): Deferred<RecordingLeft> {
        calls += "leave"
        val sid = running
        val result: RecordingLeft = if (sid != null && !holding) {
            if (hasProducedChunks) leaveResult ?: RecordingLeft.Stored(sid) else RecordingLeft.Empty(sid)
        } else {
            RecordingLeft.Nothing
        }
        running = null
        return scope.async {
            when (result) {
                is RecordingLeft.Empty -> {
                    forget(result.sessionId)
                    discard(result.sessionId)
                }
                is RecordingLeft.Stored -> if (offered) letGo(result.sessionId)
                is RecordingLeft.Pending -> if (offered) letGo(result.sessionId)
                else -> {}
            }
            result
        }
    }

    /** The sessions that are sent and then released: nobody here records or finalizes them. */
    val letGone = mutableListOf<String>()

    override fun letGo(sessionId: String) {
        calls += "let go"
        letGone += sessionId
    }

    override suspend fun offer(sessionId: String) {
        calls += "offer"
        letGone += sessionId
    }

    /** The sessions about to be claimed, asked for before each claim. */
    val claiming = mutableListOf<String>()

    override suspend fun beforeClaim(sessionId: String) {
        claiming += sessionId
    }

    /** As the uploader's word comes back to the recorder that records it. */
    override fun continuedElsewhere() {
        onElsewhere?.invoke(RecordingDevice.TAKEN_OVER_MESSAGE)
    }

    val forgotten = mutableListOf<String>()

    override fun forget(sessionId: String) {
        calls += "forget"
        forgotten += sessionId
    }
}

class FakeQueue : VoiceQueue {
    var urls = mutableListOf<String>()
    var chapters = mutableListOf<Pair<Int, String>>()

    /** Set: like the real queue, a queue that ran out finishes once nothing more is coming. */
    var onFinished: (() -> Unit)? = null
    override var generatingTTS = false
        set(value) {
            val old = field
            field = value
            val finished = onFinished
            if (old && !value && waitingForChunks && finished != null) {
                waitingForChunks = false
                finished()
            }
        }
    override var isPlaying = true
    override var waitingForChunks = false
    var stopped = 0
    var onPlaying: (() -> Unit)? = null
    override val hasAudio: Boolean get() = urls.isNotEmpty()
    override val entryCount: Int get() = urls.size

    override fun loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: () -> Unit) {
        urls = mutableListOf(url)
        chapters = chapterTitle?.let { mutableListOf(0 to it) } ?: mutableListOf()
        this.onPlaying = onPlaying
    }

    override fun append(url: String, duration: Double?, chapterTitle: String?): Boolean {
        if (url in urls) return false
        urls += url
        if (chapterTitle != null) chapters += (urls.size - 1) to chapterTitle
        return true
    }

    override fun renameChapter(chunkIndex: Int, title: String) {
        val i = chapters.indexOfFirst { it.first == chunkIndex }
        if (i >= 0) chapters[i] = chunkIndex to title
    }

    override fun stop() {
        stopped += 1
    }

    override fun close() {
        urls = mutableListOf()
    }
}

class FakeAudio : VoiceAudio {
    val fakeQueue = FakeQueue()
    override val queue: VoiceQueue get() = fakeQueue
    var events = mutableListOf<String>()
    var cueOn = false

    override fun activateForRecording() {
        events += "activate.record"
    }

    override fun activateForLive() {
        events += "activate.live"
    }

    override fun activateForReply() {
        events += "activate.reply"
    }

    override fun reactivate() {
        events += "reactivate"
    }

    override fun switchToPlayback() {
        events += "category.playback"
    }

    override fun deactivate() {
        events += "deactivate"
    }

    override fun startCue() {
        if (!cueOn) events += "cue.start"
        cueOn = true
    }

    override fun stopCue() {
        if (cueOn) events += "cue.stop"
        cueOn = false
    }

    override fun playErrorSound() {
        events += "sound.error"
    }

    /**
     * Set: a sentence is "said" until [finishSpeech] (or a new sentence, or
     * [stopSpeaking]), as `RefusalVoice` holds its caller. Unset: at once.
     * Logged as its words (the clip's and the device's).
     */
    var holdSpeech = false
    private var speechWaiter: CompletableDeferred<Unit>? = null
    val isSpeaking: Boolean get() = speechWaiter != null

    override suspend fun speak(refusal: SpokenRefusal) {
        events += "speak: ${refusal.text}"
        if (!holdSpeech) return
        // Like the real speaker: a new sentence ends the one being said.
        finishSpeech()
        val waiter = CompletableDeferred<Unit>()
        speechWaiter = waiter
        waiter.await()
    }

    fun finishSpeech() {
        val waiter = speechWaiter
        speechWaiter = null
        waiter?.complete(Unit)
    }

    override fun stopSpeaking() {
        events += "speak.stop"
        finishSpeech()
    }

    override fun playInterruptionAlert() {
        events += "sound.interruption"
    }

    override fun playLongRecordingWarning() {
        events += "sound.59"
    }

    /** How often the lock screen was told something changed. */
    var nowPlayingRefreshes = 0

    override fun refreshNowPlaying() {
        nowPlayingRefreshes += 1
    }

    override fun voiceConversationEnded() {
        events += "conversation.ended"
    }

    override fun announcementQueued(nodeId: Int, url: String) {
        events += "announcement $nodeId $url"
    }
}

/** The live conversation as the turn sees it; the test says how it goes ([over]). */
class FakeLive : VoiceLive {
    override var isOffered = true
    override var hasMicrophone = false
    override var onNode: ((Int) -> Unit)? = null
    override var onOver: ((CallOutcome) -> Unit)? = null
    override var onTaken: ((Boolean) -> Unit)? = null
    override var onHeadsetLost: (() -> Unit)? = null
    override var isSayingLast = false
    override var onSaidLast: (() -> Unit)? = null
    val calls = mutableListOf<String>()

    /** Stop comes just as Loore begins to speak. */
    var stopsForLast = false

    /** Whether the phone gives its sound. */
    var givesSound = true
    var along: CallAlong? = null
    private var isOn = false

    override fun press(nodeId: Int?): Boolean {
        calls += "press $nodeId"
        hasMicrophone = givesSound
        return givesSound
    }

    override fun open(along: CallAlong, nodeId: Int?, entry: String?) {
        calls += "open $nodeId" + (entry?.let { " $it" } ?: "")
        this.along = along
        isOn = true
    }

    override fun stopEarly() {
        calls += "stop early"
    }

    /** What was heard before the recording was open. */
    var kept: PcmSource? = null
    override fun takeKept(): PcmSource? = kept?.also { calls += "take kept" }

    override fun signedOut() {
        calls += "signed out"
        kept = null
        isOn = false
        hasMicrophone = false
    }

    override fun stop(): Boolean {
        if (isOn) calls += "stop"
        isSayingLast = isOn && stopsForLast && !isSayingLast
        return isOn
    }

    override fun mute(on: Boolean) {
        calls += "mute $on"
    }

    override fun takeBack() {
        calls += "take back"
    }

    /** Left: as the real one, it ends the recording with it. */
    override fun reset() {
        calls += "reset"
        hasMicrophone = false
        if (isOn) along?.stop { calls += "all is sent" }
        isOn = false
    }

    fun over(how: CallOver, node: Int? = null, parentId: Int? = null) {
        isOn = false
        if (how !is CallOver.Recording || how.why == CallAlone.FINALIZE) hasMicrophone = false
        onOver!!(CallOutcome(how, node, parentId))
    }
}

class FakeNotices : VoiceNotices {
    var toasts = mutableListOf<String>()

    /** Messages that stay until dismissed (#736), in order. */
    val lasting = mutableListOf<String>()
    val notified = mutableListOf<LocalNotice>()

    /** The body each notification was posted with (null: the notice's own). */
    val notifiedBodies = mutableListOf<String?>()
    var capped = 0
    val withdrawn = mutableListOf<LocalNotice>()

    override fun toast(text: String, duration: Double): Int {
        toasts += text
        return toasts.size
    }

    override fun lastingToast(text: String) {
        lasting += text
    }

    val dismissed = mutableListOf<Int>()

    override fun dismissToast(id: Int) {
        dismissed += id
    }

    override fun notify(notice: LocalNotice, body: String?) {
        notified += notice
        notifiedBodies += body
    }

    override fun withdraw(notice: LocalNotice) {
        withdrawn += notice
    }

    override fun spendCapped() {
        capped += 1
    }
}

/** What the phone holds of recordings (`RecordingUploads` in the app); [log] is every call in order. */
class FakeRecordingHooks : RecordingHooks {
    val log = mutableListOf<String>()

    /** Recordings this phone records or still sends. */
    val inHand = mutableSetOf<String>()

    /** Whether what waits here of a recording can be sent now. */
    var sends = true

    override fun signedIn(account: Int) = Unit
    override fun signedOutByPerson(account: Int?) = Unit
    override fun signedOutBySystem(deleted: DeletedAccount?) = Unit
    override val deviceKey = "PHONE"
    override fun hasInHand(sessionId: String) = sessionId in inHand

    override suspend fun sendRest(sessionId: String): Boolean {
        log += "send $sessionId"
        return sends
    }

    override fun forget(sessionId: String) {
        log += "forget $sessionId"
    }

    override suspend fun awaitReleases() {
        log += "await releases"
    }
}

/**
 * One controller (parent 50) on the fakes, with the iPhone tests' short
 * timings, on a test scheduler: [test] runs a body in virtual time, and the
 * controller's jobs live in the test's background scope (cancelled at the end).
 */
abstract class VoiceTurnTestBase {
    protected val testScope = TestScope()
    protected val nowSeconds: () -> Double = { testScope.testScheduler.currentTime / 1000.0 }
    protected val backend = FakeVoiceBackend(nowSeconds)
    protected val audio = FakeAudio()
    protected val recorder = FakeRecorder(testScope.backgroundScope).also { it.audio = audio }
    protected val notices = FakeNotices()
    protected val turn: VoiceTurnController = configured(controller(50))

    init {
        // A spend-cap answer earlier in this JVM may have set it.
        SpendCap.liftsWithPayment = false
    }

    /** A controller on the same fakes, with the default timings and closures. */
    protected fun controller(parentId: Int?) = VoiceTurnController(
        backend, recorder, audio, notices, testScope.backgroundScope, parentId, now = nowSeconds,
    ).also { it.timing.now = { testScope.testScheduler.currentTime.toDouble() } }

    protected fun configured(controller: VoiceTurnController) = controller.apply {
        model = { "gpt-6-luna" }
        aiUsage = { "chat" }
        timings = VoiceTurnController.Timings(
            statusPoll = 0.01, statusGiveUp = 5.0, llmPoll = 0.01, llmGiveUp = 5.0, reconcile = 0.05,
            triggerWatchdog = 0.2, catchUpGrace = 0.05, errorDot = 0.05, tick = 0.01,
            longRecording = 59.0 * 60, errorSound = 0.05,
        )
    }

    protected fun test(body: suspend TestScope.() -> Unit) = testScope.runTest { body() }

    /** Virtual milliseconds since the test began. */
    protected val elapsedMs: Long get() = testScope.testScheduler.currentTime

    /** Waits (in virtual time, 5 ms steps) until [condition] holds, at most [timeout] seconds. */
    protected suspend fun wait(what: String = "", timeout: Double = 2.0, condition: () -> Boolean) {
        val deadline = elapsedMs + (timeout * 1000).toLong()
        while (!condition() && elapsedMs < deadline) delay(5)
        assertTrue("timed out waiting: $what", condition())
    }

    protected val spoken: List<String>
        get() = audio.events.filter { it.startsWith("speak: ") }.map { it.removePrefix("speak: ") }

    protected val errorSounds: Int get() = audio.events.count { it == "sound.error" }

    protected fun status(
        s: String,
        llm: Int? = null,
        user: Int? = null,
        content: String = "hello there",
        warning: String? = null,
        warningCode: String? = null,
    ): StreamingSessionStatus {
        var json = """{"session_id":"sid-1","streaming_status":"$s","content":"$content","chunks":[]"""
        if (llm != null) json += ""","llm_node_id":$llm"""
        if (user != null) json += ""","user_node_id":$user"""
        if (warning != null) json += ""","warning":"$warning""""
        if (warningCode != null) json += ""","warning_code":"$warningCode""""
        return sessionStatus("$json}")
    }

    protected fun sessionStatus(json: String) = StreamingSessionStatus.from(LooreJson.parseObject(json))

    protected fun llm(
        id: Int,
        status: String,
        tts: String? = "pending",
        streaming: Boolean = false,
        content: String? = null,
        continuation: Int? = null,
        error: String? = null,
        errorCode: String? = null,
    ): LLMStatus {
        var json = """{"node_id":$id,"status":"$status","tts_streaming":$streaming,"warnings":[]"""
        if (tts != null) json += ""","tts_task_status":"$tts""""
        if (content != null) json += ""","content":"$content""""
        if (continuation != null) json += ""","continuation_node_id":$continuation"""
        if (error != null) json += ""","error":"$error""""
        if (errorCode != null) json += ""","error_code":"$errorCode""""
        return llmStatus("$json}")
    }

    protected fun llmStatus(json: String) = LLMStatus.from(LooreJson.parseObject(json))

    protected fun draft(json: String) = InterruptedDraft.from(LooreJson.parseObject(json))

    protected fun apiError(status: Int, body: String): ApiError = ApiError.from(status, "application/json", body)

    protected suspend fun recordAndStop() {
        turn.start()
        wait("recording") { turn.state == VoiceTurnController.State.RECORDING }
        turn.stop()
    }

    protected fun waitingCall(id: Int, turnId: Int, tool: String = "update_artifact") = ToolApproval(
        id = id, nodeId = turnId, turnNodeId = turnId, tool = tool, kinds = listOf("other_user"),
        title = "Change your Memory", kind = "memory", artifactTitle = "Memory",
    )

    /** The audio events after the last [marker]. */
    protected fun events(after: String): List<String> {
        val i = audio.events.lastIndexOf(after)
        return if (i < 0) emptyList() else audio.events.drop(i + 1)
    }
}
