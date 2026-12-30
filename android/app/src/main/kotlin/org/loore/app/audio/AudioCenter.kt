package org.loore.app.audio

import android.content.Context
import android.media.MediaPlayer
import android.os.SystemClock
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.annotation.OptIn
import androidx.media3.common.util.UnstableApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.yield
import org.loore.app.call.AndroidCallPhone
import org.loore.app.call.CallSpeech
import org.loore.app.call.MainCallTime
import org.loore.app.state.AppContainer
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.DictationController
import org.loore.core.audio.DictationPlatform
import org.loore.core.audio.RecordedChunk
import org.loore.core.audio.ThinkingCueLevel
import org.loore.core.audio.VoiceActivityState
import org.loore.core.audio.VoiceRecorder
import org.loore.core.call.CallController
import org.loore.core.call.CallLoaded
import org.loore.core.call.LiveCallNetwork
import org.loore.core.call.ReplyWave
import org.loore.core.nav.AppRoute
import org.loore.core.voice.LiveVoiceBackend
import org.loore.core.voice.LiveWord
import org.loore.core.voice.LocalNotice
import org.loore.core.voice.LockScreenGlean
import org.loore.core.voice.RefusalVoice
import org.loore.core.voice.SpokenRefusal
import org.loore.core.voice.VoiceApprovals
import org.loore.core.voice.VoiceAudio
import org.loore.core.voice.VoiceNotices
import org.loore.core.voice.VoiceQueue
import org.loore.core.voice.VoiceRecording
import org.loore.core.voice.VoiceTurnController
import java.io.File
import java.util.Locale
import kotlin.coroutines.resume

/**
 * The app's audio (port of the iPhone's `AudioCenter`, design §3.10–§3.20),
 * one per process: the shared reply queue on ExoPlayer, the sounds, the
 * recording route, the Voice conversation (its controller lives here, not in
 * the screen), the conversation's notification and its buttons, and the
 * spoken refusals. Implements the Voice turn's [VoiceAudio] and [VoiceNotices],
 * and the writing forms' dictation's [DictationPlatform] ([dictationAudio]).
 * Main-thread confined.
 */
@OptIn(UnstableApi::class)
class AudioCenter(context: Context, private val container: AppContainer) : VoiceAudio, VoiceNotices {
    private val context = context.applicationContext
    private val app get() = container.app

    /** The Voice turn's scope: `Main`, not `Main.immediate` (the controller's rule). */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    val engine = ExoQueueEngine(this.context, container.api.http)
    val player = ChunkQueue(engine) { url -> if (url.startsWith("/")) container.api.origin.trimEnd('/') + url else url }
    val sounds = Sounds { ThinkingCueLevel.from(container.prefs.string(THINKING_CUE_KEY)) }
    private val routing = AudioRouting(this.context)
    val backend = LiveVoiceBackend(api = { container.api }, deviceKey = { container.uploads.deviceKey })

    /** Account → Voice: the thinking cue's volume, kept on this device. */
    var thinkingCue: ThinkingCueLevel
        get() = ThinkingCueLevel.from(container.prefs.string(THINKING_CUE_KEY))
        set(value) = container.prefs.setString(THINKING_CUE_KEY, value.raw)

    /** A short sample of [level] (not while a voice turn uses the audio). */
    fun sampleThinkingCue(level: ThinkingCueLevel) {
        if (controller?.isActive == true) return
        sounds.sample(level)
    }

    /** The client the audio requests go through. */
    val backendApi: org.loore.core.net.ApiClient get() = container.api

    /** The capture's level for the Voice screen's bars. */
    private val _inputLevel = MutableStateFlow(0f)
    val inputLevel: StateFlow<Float> = _inputLevel.asStateFlow()

    /** The Voice screen is in front (the mini-player hides). */
    private val _voiceScreenVisible = MutableStateFlow(false)
    val voiceScreenVisible: StateFlow<Boolean> = _voiceScreenVisible.asStateFlow()

    private var route: AudioRouting.Route? = null
    private var tick: Job? = null
    private var idleStop: Job? = null
    private var queuedAnnouncement: Pair<Int, String>? = null

    /** The recorder the Voice conversation uses. */
    val voiceRecorder: VoiceRecorder = makeRecorder()

    override val queue: VoiceQueue = QueueAdapter(player)

    private val refusalVoice = RefusalVoice().apply {
        fetch = { backend.refusalClip(it) }
        playClip = ::playClip
        stopClip = ::stopClip
        sayOnDevice = ::sayOnDevice
        stopDevice = { tts?.stop() }
    }

    private var controller: VoiceTurnController? = null

    /** The Voice conversation, made at first use. */
    val voice: VoiceTurnController
        get() = controller ?: makeVoice().also { controller = it }

    val hasVoice: Boolean get() = controller != null

    private val callTime = MainCallTime()

    /**
     * The sound of the reply that plays, for its line on the Voice screen. Each file is
     * read a second time (the player keeps none); what plays knows nothing of it.
     */
    private val replyWave = ReplyWave(
        callTime, files = { player.entries.map { it.url } }, isOn = { app.capabilities.liveCall }, hasAll = engine::hasAll,
        sounding = engine::sounding,
        read = ::readPoints,
    ).also { player.wave = it }
    private var pointsNetwork: LiveCallNetwork? = null

    /** Tried twice. What it answers breaks it off. */
    private fun readPoints(file: String, done: (FloatArray?) -> Unit): () -> Unit {
        val network = pointsNetwork ?: LiveCallNetwork(
            container.api, { emptyList() }, CallSpeech::points, callTime::onThread,
        ).also { pointsNetwork = it }
        // As a path: only then the request carries the sign-in.
        val path = file.removePrefix(container.api.origin.trimEnd('/'))
        // (A network that is closed asks for nothing more.)
        fun ask(isAgain: Boolean): Unit = network.loadSound(path) { loaded ->
            when (loaded) {
                is CallLoaded.Samples -> done(loaded.samples)
                is CallLoaded.Failed -> if (loaded.mayPass && !isAgain) callTime.after(1000.0) { ask(isAgain = true) } else done(null)
            }
        }
        ask(isAgain = false)
        return {
            network.close()
            if (pointsNetwork === network) pointsNetwork = null
        }
    }

    /** The live conversation of the Voice recordings (`docs/LIVE-CALL.md`, "Android"), made with the first of them. */
    val call: CallController by lazy {
        // Debug builds only (`LaunchOptions` reads nothing in the others).
        val debugFolder = container.options.callSound?.let { File(File(this.context.filesDir, "debug-audio"), it) }
        hasCall = true
        CallController(
            callTime, AndroidCallPhone(this.context, callTime, container.uploads.log, debugFolder),
            makeNetwork = { LiveCallNetwork(container.api, ::phoneLanguages, CallSpeech::samples, callTime::onThread) },
            makeMicrophone = ::ordinaryMicrophone,
            // A recording that a debug build reads from a file is today's.
            isAllowed = { app.capabilities.liveCall && debugAudioFile == null },
            report = ::reportCallTiming,
            note = container.uploads.log::note,
        ).also {
            it.willStart = ::makeRoomForCall
            it.onFinished = ::callFinished
        }
    }
    private var hasCall = false

    /** The conversation is left, and its last words are still on their way: the service stays until they are out. */
    private var isSaving = false
    private val isStillSaving: Boolean get() = (hasCall && call.isFinishing) || container.uploads.unopened.isSaving

    private fun phoneLanguages(): List<String> =
        android.os.LocaleList.getDefault().let { list -> List(list.size()) { list[it].toLanguageTag() } }

    /** The live conversation begins: what plays stops. */
    private fun makeRoomForCall() {
        // An entry whose sound is still loading would begin in the middle of it.
        listen.stopLoading()
        player.rest()
        sounds.stopCue()
        refusalVoice.stop()
        stopFirstQuestion()
    }

    /** The last words of the conversations that were left are out. */
    private fun callFinished() {
        if (!isSaving || isStillSaving) return
        isSaving = false
        if (controller?.isActive != true && activeDictation == null) AudioService.stop(context)
    }

    /** The times of a turn, with the difference between the two clocks (the web's `voiceTiming`). */
    private fun reportCallTiming(replyId: Int, marks: Map<String, Double>) {
        scope.launch {
            val best = (1..3).map {
                val asked = System.currentTimeMillis().toDouble()
                val server = runCatching { backend.timingClock() }.getOrNull() ?: return@launch
                val answered = System.currentTimeMillis().toDouble()
                (answered - asked) to (server * 1000 - (asked + answered) / 2)
            }.minBy { it.first }
            backend.postTiming(replyId, marks, best.second, best.first)
        }
    }

    /** Listen-aloud outside Voice: nodes, profiles and saved references in the shared queue (§3.20). */
    val listen = org.loore.core.audio.ListenAloud(
        api = { container.api },
        sse = { org.loore.core.net.SseClient(container.api) },
        queue = player,
        scope = scope,
        voiceModeEnabled = { app.user.value?.voiceModeEnabled == true },
        toast = { text, seconds -> toast(text, seconds) },
        playError = { sounds.playError() },
        convertedRecording = { id ->
            val file = AudioFiles.fetch(container.api, File(this.context.cacheDir, "listen"),
                "/api/nodes/$id/audio-download?format=mp3", "node-$id-recording.mp3")
            android.net.Uri.fromFile(file).toString()
        },
        appendAnnouncement = { nodeId -> appendApprovalAnnouncement(nodeId) },
    )

    /** A reply's spoken audio was loaded: while one of its changes waits for approval, the announcement joins the end. */
    private suspend fun appendApprovalAnnouncement(nodeId: Int) {
        val announcement = runCatching { backend.approvalAnnouncement(nodeId) }.getOrNull() ?: return
        val url = announcement.clip ?: return
        if (player.source == ChunkQueue.Source.Node(nodeId) && player.append(url, announcement.duration)) {
            queuedAnnouncement = nodeId to url
        }
    }

    /** The approval dialog's model for the conversation (once per controller). */
    val approvals: VoiceApprovals by lazy {
        VoiceApprovals(container.api, voice, scope, onApproved = {}, onDecided = { recheckAnnouncement() })
    }

    init {
        AudioService.bindPlayer(this.context, engine.player)
        player.mayPlay = { !hasCall || !call.hasMicrophone }
        container.uploads.release = { backend.release(it) }
        container.uploads.unopened.onIdle = ::callFinished
        container.uploads.unopened.onOffered = { controller?.onInterruptedLeft?.invoke() }
        container.uploads.unopened.onRefused = { toast(it, 8.0) }
        player.onDrained = { if (player.source == ChunkQueue.Source.Voice) controller?.queueDrained() }
        player.onStartedPlaying = { if (player.source == ChunkQueue.Source.Voice) controller?.queueStartedPlaying() }
        player.onFinished = {
            if (player.source == ChunkQueue.Source.Voice) controller?.queueFinished() else listen.finishedQueue()
        }
        player.onTransport = { playing ->
            if (player.source == ChunkQueue.Source.Voice) {
                if (playing) controller?.playbackResumed() else controller?.playbackPaused()
            }
        }
        player.onPlaybackError = { toast(it, 6.0) }
        scope.launch {
            player.state.collect { s -> if (s.loaded && s.playing) startTicking() }
        }
        routing.onSilenced = { began ->
            if (began) controller?.systemInterruptionBegan() else controller?.systemInterruptionEnded()
            if (began) activeDictation?.systemInterruptionBegan() else activeDictation?.systemInterruptionEnded()
        }
        routing.onHeadsetLost = {
            controller?.headsetMicLost()
            activeDictation?.headsetMicLost()
        }
        scope.launch {
            app.signals.approvalsDecided.drop(1).collect { toolApprovalsDecidedElsewhere() }
        }
    }

    /**
     * A change was decided on a thread page: a Voice conversation waiting for
     * it asks the server again (only while something waits there), and so
     * does an announcement at the end of the loaded queue.
     */
    private fun toolApprovalsDecidedElsewhere() {
        recheckAnnouncement()
        val v = controller ?: return
        if (v.approvalWaiting) scope.launch { v.refreshApprovalsIfWaiting() }
    }

    fun makeRecorder(): VoiceRecorder = VoiceRecorder(
        uploader = container.uploads.uploader,
        scope = scope,
        makeSource = ::makeSource,
        makeEncoder = { MediaCodecAacEncoder() },
        notes = container.uploads.log,
    ).apply {
        onLevel = { level ->
            _inputLevel.value = level
            container.uploads.log.level(level)
        }
    }

    /** Debug builds may read a WAV file instead of the microphone (`loore.audioFile`). */
    val debugAudioFile: File?
        get() = container.options.audioFile?.let { File(File(context.filesDir, "debug-audio"), it) }?.takeIf { it.exists() }

    /** A debug build whose sound comes from files needs no microphone. */
    val usesDebugSound: Boolean get() = debugAudioFile != null || container.options.callSound != null

    private fun makeSource(): org.loore.core.audio.PcmSource {
        // Both hear the same: the live conversation and the recording that runs along.
        if (hasCall) call.microphone()?.let { return it }
        debugAudioFile?.let { return WavFileSource(it) }
        return ordinaryMicrophone()
    }

    private fun ordinaryMicrophone(): org.loore.core.audio.PcmSource {
        val r = route ?: routing.beginRecording().also { route = it }
        return MicrophoneSource(r.source, r.preferredInput)
    }

    private fun makeVoice(): VoiceTurnController {
        val v = VoiceTurnController(
            backend = backend,
            recorder = voiceRecorder,
            audio = this,
            notices = this,
            scope = scope,
            log = { container.uploads.log.note(it) },
        )
        v.model = { app.user.value?.preferredModel }
        v.aiUsage = { app.user.value?.defaultAIUsage?.raw ?: "none" }
        v.gleanSource = { app.user.value?.gleanSource }
        v.userGleans = { app.capabilities.gleanEnabled }
        v.appIsActive = { Alerts.appInFront }
        v.onGleaningReady = { id -> app.open(AppRoute.Thread(id)) }
        v.live = call
        v.onLeftUnopened = container.uploads.unopened::keep
        scope.launch {
            // Not with every word that is said.
            call.state.map { listOf(it.phase, it.picture?.state, it.isLast, it.isMuted, it.held) }.distinctUntilChanged().collect { refreshNotification() }
        }
        scope.launch {
            v.snapshot.collect {
                refreshNotification(it)
                _voiceState.value = it.state
            }
        }
        AudioService.handler = lockScreenHandler
        AudioService.onTaskRemoved = taskRemoved
        return v
    }

    private val lockScreenHandler: (VoiceAction) -> Unit = { action -> scope.launch { lockScreenCommand(action) } }

    /** Swiped away from Recents: the conversation ends, and a dictation is left as its closed form leaves it (#753). */
    private val taskRemoved: () -> Unit = {
        scope.launch {
            controller?.tearDown()
            activeDictation?.leave()
        }
    }

    // App lifecycle

    fun appBecameActive() {
        Alerts.appInFront = true
        idleStop?.cancel()
        if (hasCall) call.appBecameActive()
        controller?.appDidBecomeActive()
    }

    fun appWentToBackground() {
        Alerts.appInFront = false
        controller?.appDidEnterBackground()
        scheduleIdleStop()
    }

    fun setVoiceScreenVisible(visible: Boolean) {
        _voiceScreenVisible.value = visible
        if (visible) container.uploads.unopened.sendAll()
    }

    /** Sign-out: the conversation and a dictation end, the queue closes, the service stops. */
    fun signedOut() {
        if (controller?.signedOut() == true) scope.launch {
            // The end of the sign-in clears the messages: after that.
            yield()
            toast(VoiceTurnController.SAID_WHILE_SIGNED_OUT_MESSAGE, 8.0)
        }
        activeDictation?.signedOut()
        dictationCopies(context).deleteRecursively()
        listen.reset()
        player.close()
        replyWave.forget()
        pointsNetwork?.close()
        pointsNetwork = null
        File(context.cacheDir, "listen").deleteRecursively()
        AudioService.stop(context)
        routing.endRecording()
        route = null
    }

    private fun startTicking() {
        if (tick?.isActive == true) return
        tick = scope.launch {
            while (isActive && player.isLoaded) {
                player.tick()
                delay(100)
            }
        }
    }

    /** 30 idle minutes in the background (no recording, no audio, nothing pending): the service stops (§3.18). */
    private fun scheduleIdleStop() {
        idleStop?.cancel()
        if (!AudioService.running) return
        idleStop = scope.launch {
            delay(30L * 60 * 1000)
            val v = controller
            if (!Alerts.appInFront && (v == null || !v.isActive) && !player.isPlaying && activeDictation == null) {
                v?.tearDown()
                AudioService.stop(context)
            }
        }
    }

    // The notification (the Live Activity's phases, §3.18)

    private fun activityState(s: VoiceTurnController.Snapshot): VoiceActivityState {
        val v = controller
        val glean = when (v?.lockScreenGlean) {
            LockScreenGlean.READY -> VoiceActivityState.GleanButton.READY
            LockScreenGlean.WAITING -> VoiceActivityState.GleanButton.WAITING
            null -> null
        }
        if (s.isGleaning) return VoiceActivityState(VoiceActivityState.Phase.GLEANING, gleanAccepted = s.gleanAccepted)
        val phase = when (s.state) {
            VoiceTurnController.State.IDLE -> VoiceActivityState.Phase.READY
            VoiceTurnController.State.STARTING -> VoiceActivityState.Phase.STARTING
            VoiceTurnController.State.RECORDING -> when {
                s.isInterrupted -> VoiceActivityState.Phase.INTERRUPTED
                s.isPaused -> VoiceActivityState.Phase.PAUSED
                else -> VoiceActivityState.Phase.RECORDING
            }
            VoiceTurnController.State.STOPPING ->
                if (hasCall && call.isSayingLast) VoiceActivityState.Phase.RECORDING else VoiceActivityState.Phase.SENDING
            VoiceTurnController.State.TRANSCRIBING -> if (s.closes) VoiceActivityState.Phase.SENDING else VoiceActivityState.Phase.THINKING
            VoiceTurnController.State.AWAITING_AUDIO ->
                if (s.phase == VoiceTurnController.Phase.READY) VoiceActivityState.Phase.READY else VoiceActivityState.Phase.THINKING
            VoiceTurnController.State.DRAINING -> if (s.awaitingNextNode) VoiceActivityState.Phase.THINKING else VoiceActivityState.Phase.REPLYING
            VoiceTurnController.State.PLAYING -> VoiceActivityState.Phase.REPLYING
            VoiceTurnController.State.DONE -> VoiceActivityState.Phase.FINISHED
        }
        val ready = phase in setOf(VoiceActivityState.Phase.READY, VoiceActivityState.Phase.REPLYING, VoiceActivityState.Phase.FINISHED)
        val live = liveActivity(s)
        return VoiceActivityState(
            phase, elapsed = s.elapsed.toInt(),
            // A conversation has no length to watch.
            clockRunning = phase == VoiceActivityState.Phase.RECORDING && !s.isLive && live?.isMuted != true,
            glean = if (ready) glean else null, gleaned = ready && s.gleaningDone && phase == VoiceActivityState.Phase.READY,
            approvalWaiting = ready && s.approvalWaiting, live = live,
            closing = s.closing == VoiceTurnController.Closing.NOTING,
        )
    }

    /** While it records, on an account that speaks live: the screen's word. */
    private fun liveActivity(s: VoiceTurnController.Snapshot): VoiceActivityState.Live? {
        if (s.phase != VoiceTurnController.Phase.RECORDING || s.closes || !(s.isLive || s.alone != null)) return null
        val now = call.state.value
        return VoiceActivityState.Live(
            LiveWord.of(s, now).text, isMuted = now.isMuted, isHeld = now.isOn && now.held != null, isLast = now.isLast,
        )
    }

    /** At most ~3 updates a second, the last always posted (Android drops updates past 5 a second). */
    private val notices = org.loore.core.audio.Coalescer<VoiceNotice>(scope) { AudioService.show(context, it) }

    /** The recording clock's base, kept while the clock runs, so the notice does not change at each tick. */
    private var clockBase: Long? = null

    private fun refreshNotification(s: VoiceTurnController.Snapshot = voice.snapshot.value) {
        if (!AudioService.running) {
            notices.reset()
            return
        }
        // The conversation is over; only its last words keep the service.
        if (isSaving) return
        val a = activityState(s)
        val actions = a.buttons.map {
            when (it) {
                VoiceActivityState.Button.PAUSE -> VoiceAction.PAUSE
                VoiceActivityState.Button.RESUME -> VoiceAction.RESUME
                VoiceActivityState.Button.STOP -> VoiceAction.STOP
                VoiceActivityState.Button.RECORD -> VoiceAction.RECORD
                VoiceActivityState.Button.GLEAN -> VoiceAction.GLEAN
                VoiceActivityState.Button.MUTE -> VoiceAction.MUTE
                VoiceActivityState.Button.UNMUTE -> VoiceAction.UNMUTE
                VoiceActivityState.Button.CONTINUE -> VoiceAction.CONTINUE
            }
        }
        val since = if (a.clockRunning) {
            clockBase ?: (SystemClock.elapsedRealtime() - (s.elapsed * 1000).toLong()).also { clockBase = it }
        } else {
            clockBase = null
            null
        }
        notices.offer(VoiceNotice(a.title, a.detail, since, actions, media = a.phase == VoiceActivityState.Phase.REPLYING))
    }

    // Lock-screen buttons (the iPhone's Live Activity intents)

    private suspend fun lockScreenCommand(action: VoiceAction) {
        val v = controller ?: return
        when (action) {
            VoiceAction.PAUSE -> v.pauseRecording()
            VoiceAction.RESUME -> v.resumeRecording()
            VoiceAction.STOP -> v.stop()
            VoiceAction.RECORD -> recordFromLockScreen(v)
            VoiceAction.GLEAN -> gleanFromLockScreen(v)
            VoiceAction.MUTE -> v.mute(true)
            VoiceAction.UNMUTE -> v.mute(false)
            VoiceAction.CONTINUE -> call.goOn()
        }
    }

    private var lastToast: Pair<String, Long>? = null

    private suspend fun gleanFromLockScreen(v: VoiceTurnController) {
        if (!v.canGlean) return
        if (app.spendCapped.value) {
            app.notifySpendBlocked()
            notify(LocalNotice.GLEAN_FAILED, org.loore.core.text.SpendCap.toastMessage(org.loore.core.text.SpendCap.Action.GLEAN))
            return
        }
        if (!app.online.value) {
            notify(LocalNotice.GLEAN_FAILED, "You're offline. Glean again when you're back online.")
            return
        }
        val tapped = SystemClock.elapsedRealtime()
        if (!v.glean()) {
            val reason = lastToast?.takeIf { it.second >= tapped }?.first
            notify(LocalNotice.GLEAN_FAILED, reason ?: LocalNotice.GLEAN_FAILED.body)
        }
    }

    /** Record from the lock screen: the next turn, also while the reply plays, or a new one between turns. */
    private suspend fun recordFromLockScreen(v: VoiceTurnController) {
        // The second tap of a double tap on Stop is no Record, and nothing has failed.
        if (v.isGleaning || v.hasJustStopped) return
        if (app.spendCapped.value) {
            app.notifySpendBlocked()
            val text = org.loore.core.text.SpendCap.toastMessage(org.loore.core.text.SpendCap.Action.RECORD)
            toast(text, 8.0)
            notify(LocalNotice.RECORD_FAILED, text)
            v.announceUsageLimit()
            return
        }
        if (!app.online.value) {
            notify(LocalNotice.RECORD_FAILED, "You're offline. Record again when you're back online.")
            return
        }
        if (v.approvalWaiting) v.refreshApprovalsIfWaiting()
        when (val reason = v.newTurnRefusalReason) {
            is VoiceTurnController.NewTurnRefusal.ApprovalWaiting -> {
                notify(LocalNotice.RECORD_FAILED, v.newTurnRefusal ?: LocalNotice.RECORD_FAILED.body)
                v.announceApprovalWaiting()
                return
            }
            is VoiceTurnController.NewTurnRefusal.ThreadTooLong ->
                if (v.phase == VoiceTurnController.Phase.READY || v.phase == VoiceTurnController.Phase.PLAYBACK) {
                    notify(LocalNotice.RECORD_FAILED, reason.message)
                    v.announceBlock()
                    return
                }
            else -> Unit
        }
        when (v.phase) {
            VoiceTurnController.Phase.PLAYBACK -> v.continueConversation()
            VoiceTurnController.Phase.READY -> {
                val block = v.snapshot.value.aiBlock
                if (block != null) {
                    notify(LocalNotice.RECORD_FAILED, block.body)
                    return
                }
                v.start()
            }
            else -> return
        }
        val tapped = SystemClock.elapsedRealtime()
        withTimeoutOrNull((LOCK_SCREEN_START_WAIT * 1000).toLong()) {
            while (v.snapshot.value.state == VoiceTurnController.State.STARTING) delay(100)
        }
        if (v.snapshot.value.state == VoiceTurnController.State.IDLE) {
            val reason = v.newTurnRefusal ?: lastToast?.takeIf { it.second >= tapped }?.first
            notify(LocalNotice.RECORD_FAILED, reason ?: LocalNotice.RECORD_FAILED.body)
            v.untilSpoken()
        }
    }

    // VoiceAudio

    override fun activateForRecording() {
        container.uploads.log.begin("record tap")
        route = if (debugAudioFile != null) null else routing.beginRecording()
        container.uploads.log.note("route: " + (route?.describe ?: "debug audio file"))
        startVoiceService()
    }

    override fun activateForLive() {
        container.uploads.log.begin("record tap, live")
        container.uploads.unopened.pressed()
        startVoiceService()
    }

    private fun startVoiceService() {
        isSaving = false
        if (!AudioService.running) {
            AudioService.start(context, VoiceNotice("Starting…", "Loore · Voice"))
        }
    }

    override fun activateForReply() = Unit

    override fun reactivate() {
        if (hasCall && call.hasMicrophone) return call.takeBack()
        if (route == null && debugAudioFile == null) route = routing.beginRecording()
    }

    override fun switchToPlayback() {
        routing.endRecording()
        route = null
    }

    override fun deactivate() {
        routing.endRecording()
        route = null
    }

    override fun startCue() {
        sounds.startCue()
        AudioService.waiting(true)
    }

    override fun keepAwake() = AudioService.waiting(true)

    override fun stopCue() {
        sounds.stopCue()
        AudioService.waiting(false)
    }

    override fun playErrorSound() = sounds.playError()

    override suspend fun speak(refusal: SpokenRefusal) = refusalVoice.say(refusal)

    override fun stopSpeaking() = refusalVoice.stop()

    override fun playInterruptionAlert() = sounds.playInterruption()

    override fun playLongRecordingWarning() = sounds.playLongRecordingWarning()

    override fun refreshNowPlaying() = refreshNotification()

    override fun voiceConversationEnded() {
        routing.endRecording()
        route = null
        notices.reset()
        clockBase = null
        // Without its notification Android lets the app sleep as soon as another one is in front.
        isSaving = isStillSaving && AudioService.running
        if (isSaving) AudioService.show(context, VoiceNotice("Saving", "Loore · Voice")) else AudioService.stop(context)
    }

    override fun announcementQueued(nodeId: Int, url: String) {
        queuedAnnouncement = nodeId to url
    }

    /** A decision in the approval dialog: the announcement at the queue's end goes once nothing of its reply waits. */
    private fun recheckAnnouncement() {
        val (nodeId, url) = queuedAnnouncement ?: return
        scope.launch {
            val waiting = runCatching { backend.pendingApprovals(nodeId) }.getOrNull() ?: return@launch
            if (waiting.isEmpty()) {
                player.dropTrailing(url)
                queuedAnnouncement = null
            }
        }
    }

    // VoiceNotices

    override fun toast(text: String, duration: Double): Int {
        lastToast = text to SystemClock.elapsedRealtime()
        return app.toasts.show(text, duration)
    }

    override fun lastingToast(text: String) {
        lastToast = text to SystemClock.elapsedRealtime()
        app.toasts.showLasting(text)
    }

    override fun dismissToast(id: Int) = app.toasts.dismiss(id)

    override fun notify(notice: LocalNotice, body: String?) = Alerts.post(context, alertId(notice), notice.title, body ?: notice.body)

    override fun withdraw(notice: LocalNotice) = Alerts.withdraw(context, alertId(notice))

    override fun spendCapped() = app.notifySpendBlocked()

    private fun alertId(notice: LocalNotice) = notice.ordinal + 1

    // Dictation (the writing forms' microphone)

    /** The writing form's dictation while it records (interruptions and the headset's loss go to it). */
    var activeDictation: DictationController? = null
        private set

    private val dictationsInProgress = mutableSetOf<DictationController>()
    private val _dictationInProgress = MutableStateFlow(false)

    /** A dictation between its first chunk and its transcript (the iPhone's share of `AudioCenter.recordingInProgress`, #438). */
    val dictationInProgress: StateFlow<Boolean> = _dictationInProgress.asStateFlow()

    /** The Voice turn's state, once a conversation exists. */
    private val _voiceState = MutableStateFlow<VoiceTurnController.State?>(null)

    /**
     * A recording in progress (the iPhone's `AudioCenter.recordingInProgress`,
     * `Gates.recordingInProgress`): while one is, the root screen keeps the
     * screen it is made on instead of the not-let-in screen.
     */
    val recordingInProgress: StateFlow<Boolean> = kotlinx.coroutines.flow.combine(_voiceState, _dictationInProgress) { voice, dictation ->
        org.loore.core.state.Gates.recordingInProgress(voice, dictation)
    }.stateIn(scope, kotlinx.coroutines.flow.SharingStarted.Eagerly, false)

    /** The service was started for a dictation (not for a conversation already running). */
    private var serviceForDictation = false

    /** What a dictation needs from the device (§3.14): the shared recorder, the route, the service, sounds, alerts. */
    val dictationAudio: DictationPlatform = object : DictationPlatform {
        override val deviceKey: String get() = container.uploads.deviceKey
        override val usesDebugAudioFile: Boolean get() = debugAudioFile != null
        override val savedAudioDir: File get() = dictationCopies(context)
        override val voiceActive: Boolean get() = controller?.isActive == true

        override fun makeRecorder(observer: (RecordedChunk) -> Unit): VoiceRecording =
            this@AudioCenter.makeRecorder().apply { chunkObserver = observer }

        /**
         * The route as Voice chooses it, and the foreground service (type
         * microphone), so the recording goes on with the screen off or in
         * another app, as on the iPhone. Started at the record tap, with the
         * form in front, which Android requires for the microphone type.
         */
        override fun activateRecording() {
            container.uploads.log.begin("dictation tap")
            route = if (debugAudioFile != null) null else routing.beginRecording()
            container.uploads.log.note("route: " + (route?.describe ?: "debug audio file"))
            if (!AudioService.running) {
                AudioService.start(context, VoiceNotice("Recording", DICTATION_NOTICE_TEXT, since = SystemClock.elapsedRealtime()))
                AudioService.onTaskRemoved = taskRemoved
                serviceForDictation = true
            }
        }

        override fun reactivateRecording() = reactivate()

        override fun deactivateRecording() {
            routing.endRecording()
            route = null
            if (!serviceForDictation) return
            serviceForDictation = false
            if (controller?.isActive == true) return
            AudioService.stop(context)
        }

        override fun playErrorSound() = sounds.playError()
        override fun playInterruptionAlert() = sounds.playInterruption()
        override fun playLongRecordingWarning() = sounds.playLongRecordingWarning()
        override fun postNotice(notice: LocalNotice) = this@AudioCenter.notify(notice)
        override fun withdrawNotice(notice: LocalNotice) = this@AudioCenter.withdraw(notice)

        override fun dictationRecording(dictation: DictationController) {
            activeDictation = dictation
        }

        override fun dictationStopped(dictation: DictationController) {
            if (activeDictation === dictation) activeDictation = null
        }

        override fun dictationInProgress(dictation: DictationController, inProgress: Boolean) {
            if (inProgress) dictationsInProgress += dictation else dictationsInProgress -= dictation
            _dictationInProgress.value = dictationsInProgress.isNotEmpty()
        }
    }

    // Spoken refusals: the server's clip, else the device's speech

    private var clipPlayer: MediaPlayer? = null

    private suspend fun playClip(bytes: ByteArray): Boolean {
        val file = File(context.cacheDir, "refusal.mp3")
        withContext(Dispatchers.IO) { file.writeBytes(bytes) }
        return suspendCancellableCoroutine { cont ->
            val mp = MediaPlayer()
            clipPlayer = mp
            runCatching {
                mp.setDataSource(file.path)
                mp.setOnCompletionListener { it.release(); if (clipPlayer === it) clipPlayer = null; if (cont.isActive) cont.resume(true) }
                mp.setOnErrorListener { p, _, _ -> p.release(); if (cont.isActive) cont.resume(false); true }
                mp.prepare()
                mp.start()
            }.onFailure {
                mp.release()
                if (cont.isActive) cont.resume(false)
            }
            cont.invokeOnCancellation { runCatching { mp.stop(); mp.release() } }
        }
    }

    private fun stopClip() {
        clipPlayer?.let { runCatching { it.stop(); it.release() } }
        clipPlayer = null
    }

    // The first question of a person without an invitation (PR 883): the one file made for everyone

    private var questionPlayer: MediaPlayer? = null

    /**
     * Plays the question an uninvited person's first reflection opens with
     * (`GET /api/free-period/question.mp3`); false when it could not be
     * fetched or played. Never asks for speech (the iPhone's `playFirstQuestion`).
     */
    suspend fun playFirstQuestion(): Boolean {
        val bytes = backend.firstQuestionClip() ?: return false
        val file = File(context.cacheDir, "first-question.mp3")
        withContext(Dispatchers.IO) { file.writeBytes(bytes) }
        stopFirstQuestion()
        return suspendCancellableCoroutine { cont ->
            val mp = MediaPlayer()
            questionPlayer = mp
            runCatching {
                mp.setDataSource(file.path)
                mp.setOnCompletionListener { it.release(); if (questionPlayer === it) questionPlayer = null; if (cont.isActive) cont.resume(true) }
                mp.setOnErrorListener { p, _, _ -> p.release(); if (questionPlayer === p) questionPlayer = null; if (cont.isActive) cont.resume(false); true }
                mp.prepare()
                mp.start()
            }.onFailure {
                mp.release()
                if (questionPlayer === mp) questionPlayer = null
                if (cont.isActive) cont.resume(false)
            }
            cont.invokeOnCancellation { runCatching { mp.stop(); mp.release() } }
        }
    }

    fun stopFirstQuestion() {
        questionPlayer?.let { runCatching { it.stop(); it.release() } }
        questionPlayer = null
    }

    private var tts: TextToSpeech? = null

    private suspend fun sayOnDevice(text: String) {
        withTimeoutOrNull(15_000) {
            val engine = tts ?: suspendCancellableCoroutine<TextToSpeech?> { cont ->
                var made: TextToSpeech? = null
                made = TextToSpeech(context) { status ->
                    if (cont.isActive) cont.resume(if (status == TextToSpeech.SUCCESS) made else null)
                }
            }?.also { it.language = Locale.ENGLISH; tts = it } ?: return@withTimeoutOrNull
            suspendCancellableCoroutine { cont ->
                engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) = Unit
                    override fun onDone(utteranceId: String?) { if (cont.isActive) cont.resume(Unit) }

                    @Deprecated("Deprecated in Java")
                    override fun onError(utteranceId: String?) { if (cont.isActive) cont.resume(Unit) }
                    override fun onStop(utteranceId: String?, interrupted: Boolean) { if (cont.isActive) cont.resume(Unit) }
                })
                engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, "loore-refusal")
                cont.invokeOnCancellation { engine.stop() }
            }
        }
    }

    companion object {
        const val THINKING_CUE_KEY = ThinkingCueLevel.PREFS_KEY

        /** Most time a lock-screen Record waits for the session and the microphone (the iPhone's heuristic). */
        const val LOCK_SCREEN_START_WAIT = 15.0

        /** The service notification's second line while a writing form records (the clock runs beside it). */
        const val DICTATION_NOTICE_TEXT = "Loore · Dictation"
    }
}

/** The shared queue as the Voice turn sees it (the iPhone's `ChunkQueuePlayer: VoiceQueue`). */
private class QueueAdapter(private val q: ChunkQueue) : VoiceQueue {
    override val hasAudio: Boolean get() = q.hasAudio
    override val entryCount: Int get() = q.entries.size
    override val isPlaying: Boolean get() = q.isPlaying
    override val waitingForChunks: Boolean get() = q.waitingForChunks
    override var generatingTTS: Boolean
        get() = q.generatingTTS
        set(value) {
            q.generatingTTS = value
        }

    override fun loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: () -> Unit) {
        q.load(
            listOf(url), listOf(duration), title = "Voice", source = ChunkQueue.Source.Voice,
            chapters = chapterTitle?.let { listOf(org.loore.core.audio.QueueChapter(it, 0, 0.0)) } ?: emptyList(),
            onPlaying = onPlaying,
        )
    }

    override fun append(url: String, duration: Double?, chapterTitle: String?): Boolean = q.append(url, duration, chapterTitle)

    override fun renameChapter(chunkIndex: Int, title: String) = q.renameChapter(chunkIndex, title)

    override fun stop() = q.stop()

    override fun close() = q.close()
}

/** The dictations' copies for "Save audio" (private, not backed up); emptied at launch and at sign-out. */
fun dictationCopies(context: Context): File = File(context.noBackupFilesDir, "dictation-audio")
