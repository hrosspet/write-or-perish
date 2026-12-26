package org.loore.core.audio

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.TranscriptionStreamEvent
import org.loore.core.model.isSpendCap
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.net.SseClient
import org.loore.core.net.SseMessage
import org.loore.core.state.AppState
import org.loore.core.text.SpendCap
import org.loore.core.voice.LastChunkTracker
import org.loore.core.voice.LiveVoiceBackend
import org.loore.core.voice.LocalNotice
import org.loore.core.voice.RecordingLimits
import org.loore.core.voice.StreamingInitResponse
import org.loore.core.voice.StreamingSessionStatus
import org.loore.core.voice.StreamingStatus
import org.loore.core.voice.VoiceRecording
import org.loore.core.voice.VoiceTurnController
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import kotlin.math.roundToLong

/**
 * What a dictation needs from the device (live: the app's audio center).
 * Called on the main thread.
 */
interface DictationPlatform {
    /** This install's recording key (#388), sent with every request about a recording. */
    val deviceKey: String

    /** A debug build reads a file instead of the microphone: no permission is asked. */
    val usesDebugAudioFile: Boolean

    /**
     * Where each dictation's copy for "Save audio" is written as it is
     * recorded (live: a folder in `noBackupFilesDir`, emptied at launch and
     * at sign-out).
     */
    val savedAudioDir: File get() = File(System.getProperty("java.io.tmpdir"), "loore-dictation-audio")

    /** A Voice turn is under way: dictation is refused. */
    val voiceActive: Boolean

    /** A recorder on the shared upload queue; [observer] sees every chunk in order (for "Save audio"). */
    fun makeRecorder(observer: (RecordedChunk) -> Unit): VoiceRecording

    /** Routes audio for recording and keeps the app recording with the screen off; throws when it cannot. */
    fun activateRecording()

    /** Activates again after an interruption (Resume); throws when it cannot. */
    fun reactivateRecording()

    /** The recording ended: routing and the background recording are released. */
    fun deactivateRecording()

    fun playErrorSound()
    fun playInterruptionAlert()
    fun playLongRecordingWarning()

    /** [body]: the notification's text, else the notice's own. */
    fun postNotice(notice: LocalNotice, body: String? = null)
    fun withdrawNotice(notice: LocalNotice)

    /** [dictation] records now: interruptions and the headset's loss go to it. */
    fun dictationRecording(dictation: DictationController)

    /** [dictation] no longer records (only when it is the one that did). */
    fun dictationStopped(dictation: DictationController)

    /** From its first chunk to its transcript a dictation is a recording in progress (#438). */
    fun dictationInProgress(dictation: DictationController, inProgress: Boolean)
}

/** The permissions a record tap asks for (the screen's, since Android asks through an activity). */
interface DictationPermissions {
    /** The microphone: granted, else asked; false when refused. */
    suspend fun microphone(): Boolean

    /** Notifications (Android 13 and later), asked once; a refusal changes nothing here. */
    suspend fun notifications()
}

/**
 * Dictation into a writing form (port of the iPhone's `DictationController`;
 * web `StreamingMicButton` + `useStreamingTranscription`): the same recorder
 * and upload queue as Voice, but `init` and `finalize` carry no `Voice`
 * label, so the server only transcribes (no reply). The transcript arrives
 * in the form; Send saves it with `save-as-node` (the form's job).
 *
 * While recording, the draft's transcription stream delivers `content_update`
 * (every 5-minute batch); `/status` is never called before finalize (#320).
 * After finalize, `all_complete` on the stream or a `/status` poll ends it.
 *
 * Main-thread confined; its jobs run in [scope]. Nothing here logs: the
 * recorder notes chunk sizes and times in the recording log, never words.
 */
class DictationController(
    private val app: AppState,
    private val platform: DictationPlatform,
    private val scope: CoroutineScope,
    /** Opens the transcription stream (live: [SseClient.subscribe]; tests pass their own). */
    private val openStream: StreamOpener = SseClient(app.api).let { sse -> StreamOpener { p, q, o, r -> sse.subscribe(p, q, o, r) } },
    private val timings: Timings = Timings(),
) {
    /** `subscribe(path, query, options, resumeQuery)`, as [SseClient] has it. */
    fun interface StreamOpener {
        fun open(
            path: String,
            query: List<Pair<String, String>>,
            options: SseClient.Options,
            resumeQuery: () -> List<Pair<String, String>>,
        ): Flow<SseMessage>
    }

    enum class State { IDLE, INITIALIZING, RECORDING, FINALIZING, ERROR }

    data class Snapshot(
        val state: State = State.IDLE,
        val isInterrupted: Boolean = false,
        val elapsed: Double = 0.0,
        /** A recording exists for "Save audio" (its copy grows in [DictationPlatform.savedAudioDir] as it is recorded). */
        val hasRecording: Boolean = false,
    )

    /** The waits, in seconds (tests shorten them). */
    data class Timings(
        val tick: Double = 0.25,
        val statusPoll: Double = 2.0,
        val statusGiveUp: Double = 15.0 * 60,
        val textLate: Double = RecordingLimits.TEXT_LATE_SECONDS,
        val longRecording: Double = 59.0 * 60,
        val untranscribed: Double = RecordingLimits.TRANSCRIBED_SECONDS,
        val stream: SseClient.Options = STREAM_OPTIONS,
    )

    /** What the form hears. */
    class Callbacks(
        /** Before recording starts (the form keeps its current text). */
        var started: () -> Unit = {},
        /** The server has made the recording's draft: its session id. */
        var session: (String) -> Unit = {},
        /** The whole transcript so far. */
        var transcript: (String) -> Unit = {},
        /** Another device goes on with the recording, or it has ended (A.247); [failed] follows with the words. */
        var elsewhere: () -> Unit = {},
        /** Transcription finished: the session id (for `save-as-node`) and the transcript. */
        var finished: (String, String) -> Unit = { _, _ -> },
        /** Failed or refused; the flag: a refusal already shown (spend cap toast, subscription banner). */
        var failed: (String?, Boolean) -> Unit = { _, _ -> },
    )

    var callbacks = Callbacks()

    private val _snapshot = MutableStateFlow(Snapshot())
    val snapshot: StateFlow<Snapshot> = _snapshot.asStateFlow()

    val state: State get() = _snapshot.value.state
    val isInterrupted: Boolean get() = _snapshot.value.isInterrupted
    val elapsed: Double get() = _snapshot.value.elapsed
    val hasRecording: Boolean get() = _snapshot.value.hasRecording
    val isActive: Boolean get() = state == State.INITIALIZING || state == State.RECORDING || state == State.FINALIZING

    private var recorder: VoiceRecording? = null
    private var sessionId: String? = null
    private var sseJob: Job? = null
    private var flowJob: Job? = null
    private var tickJob: Job? = null
    /**
     * This dictation's copy for "Save audio" (review 4, finding 3): the chunks
     * appended to a private file as they come, never the whole recording in
     * memory. Deleted at the next start, when the form leaves, and at
     * sign-out (the app also empties the folder at launch).
     */
    private val copyFile: File by lazy { File(platform.savedAudioDir, "dictation-${java.util.UUID.randomUUID()}.m4a") }

    /** A write of the copy failed (storage full): it keeps what it has, and nothing more is appended. */
    private var copyBroken = false
    private var warned = false

    /** This recording's end of the text was said ([sayTextEnded]). */
    private var textEndedSaid = false
    private var interruptionToast: Int? = null

    /** The current hold left the microphone running (a lost headset microphone, #423). */
    private var holdKeepsCapture = false
    private var generation = 0

    private fun setState(new: State) {
        val old = state
        if (old == new) return
        _snapshot.update { it.copy(state = new) }
        // From its first chunk to its transcript the dictation is a recording in progress (#438).
        platform.dictationInProgress(this, new == State.RECORDING || new == State.FINALIZING)
    }

    // Start

    /**
     * Record press (web `handleClick` in `idle`). The caller disables the
     * button when the form's AI usage is None or offline.
     */
    fun start(parentId: Int?, privacy: String, aiUsage: String, permissions: DictationPermissions) {
        if (state != State.IDLE && state != State.ERROR) return
        if (app.spendCapped.value) {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(SpendCap.Action.RECORD), 8.0)
            return
        }
        if (platform.voiceActive) {
            app.toasts.show(VOICE_ACTIVE_MESSAGE, 5.0)
            return
        }
        generation += 1
        val gen = generation
        callbacks.started()
        setState(State.INITIALIZING)
        _snapshot.update { it.copy(hasRecording = false, elapsed = 0.0) }
        discardCopy()
        warned = false
        textEndedSaid = false
        flowJob = scope.launch { begin(gen, parentId, privacy, aiUsage, permissions) }
    }

    private suspend fun begin(gen: Int, parentId: Int?, privacy: String, aiUsage: String, permissions: DictationPermissions) {
        if (!platform.usesDebugAudioFile) {
            if (!permissions.microphone()) {
                if (gen == generation) fail(MicrophoneAccess.OFF_MESSAGE)
                return
            }
            permissions.notifications()
        }
        if (gen != generation) return
        val sid = try {
            val body = buildJsonObject {
                if (parentId != null) put("parent_id", parentId) else put("parent_id", JsonNull)
                put("privacy_level", privacy)
                put("ai_usage", aiUsage)
                put("device_key", platform.deviceKey)
            }
            app.api.post(ApiPath.STREAMING_INIT, body, StreamingInitResponse::from).sessionId
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (gen != generation) return
            when {
                e is ApiError && e.isSpendCap -> {
                    app.toasts.show(SpendCap.toastMessage(SpendCap.Action.RECORD), 8.0)
                    setState(State.IDLE)
                    callbacks.failed(null, true)
                }
                // Payments on (#438): no transcription without a subscription. Refused
                // before the microphone opened; the banner shows the server's words.
                e is ApiError.SubscriptionRequired -> {
                    setState(State.IDLE)
                    callbacks.failed(null, true)
                }
                else -> fail((e as? ApiError)?.userMessage(START_FAILED_MESSAGE) ?: START_FAILED_MESSAGE)
            }
            return
        }
        if (gen != generation) {
            // The form closed while the session was being made (leave, or sign-out):
            // nothing records into it, and kept it would stay a draft that no Send
            // or Discard removes (as Voice does).
            discardQuietly(sid)
            return
        }
        sessionId = sid
        callbacks.session(sid)
        val started = try {
            platform.activateRecording()
            platform.makeRecorder(::keep).also { r ->
                wire(r)
                r.start(sid, ApiPath.streamingChunk(sid), firstChunkIndex = 0, elapsedOffset = 0.0)
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            discardQuietly(sid)
            platform.deactivateRecording()
            fail(VoiceTurnController.MICROPHONE_FAILED_MESSAGE)
            return
        }
        recorder = started
        setState(State.RECORDING)
        platform.dictationRecording(this)
        listen(sid, gen)
        startTicker(gen)
    }

    private fun wire(r: VoiceRecording) {
        r.onFatal = { cannotGoOn(it) }
        r.onElsewhere = {
            callbacks.elsewhere()
            cannotGoOn(it)
        }
        r.onLimit = { reachedLimit(it) }
        r.onRefused = { stop() }
        r.onSourceEnded = { stop() }
        r.onSourceFailed = { holdForInterruption(DEVICE_CHANGE_MESSAGE) }
    }

    private fun keep(chunk: RecordedChunk) {
        if (copyBroken) return
        try {
            copyFile.parentFile?.mkdirs()
            FileOutputStream(copyFile, true).use { it.write(chunk.data) }
        } catch (e: IOException) {
            // A part with a gap would not play: the copy stops at what it has.
            copyBroken = true
            return
        }
        if (!hasRecording) _snapshot.update { it.copy(hasRecording = true) }
    }

    private fun discardCopy() {
        copyFile.delete()
        copyBroken = false
        if (hasRecording) _snapshot.update { it.copy(hasRecording = false) }
    }

    /**
     * "Save audio": the recording so far as one `.m4a` (fragmented MP4) at
     * [dir]/`loore-dictation.m4a`, replacing an earlier copy; null when there
     * is nothing or it could not be written.
     */
    suspend fun writeRecordingFile(dir: File): File? {
        if (!hasRecording) return null
        val source = copyFile
        return withContext(Dispatchers.IO) {
            try {
                dir.mkdirs()
                // Copied in pieces: the recording is never held in memory as a whole.
                File(dir, SAVED_FILE_NAME).also { target -> source.inputStream().use { input -> target.outputStream().use { input.copyTo(it) } } }
            } catch (e: IOException) {
                null
            }
        }
    }

    /** The draft's transcription stream: live `content_update`, then `all_complete`. */
    private fun listen(sid: String, gen: Int) {
        val tracker = LastChunkTracker()
        // The device key (#388): a session another device continued answers
        // `session_taken_over` and ends the stream. The server says it only to
        // an app that keeps the audio it still holds (A.247).
        val query = listOf("device_key" to platform.deviceKey, "keeps_audio" to "1")
        val stream = openStream.open(ApiPath.sseDraftTranscription(sid), query, timings.stream, tracker::resumeQuery)
        sseJob = scope.launch {
            try {
                stream.collect { message ->
                    val event = (message as? SseMessage.Event)?.event ?: return@collect
                    if (gen != generation) return@collect
                    tracker.observe(event)
                    when (val e = TranscriptionStreamEvent.from(event)) {
                        is TranscriptionStreamEvent.ContentUpdate -> callbacks.transcript(e.content)
                        // Audio kept without its text (past the length one recording may have
                        // transcribed): the recording goes on; said once.
                        is TranscriptionStreamEvent.ChunkError -> noticeUntranscribed(e.code)
                        is TranscriptionStreamEvent.AllComplete -> {
                            val content = e.content
                            if (state == State.FINALIZING && content != null) complete(sid, content)
                        }
                        // #388: another device continued this recording; the phone learns it here even while paused.
                        is TranscriptionStreamEvent.Other ->
                            if (e.name == RecordingDevice.TAKEN_OVER_CODE) recorder?.continuedElsewhere()
                        else -> Unit
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // The stream gave up; the /status poll after finalize still finishes the job.
            }
        }
    }

    /** A `chunk_error` that keeps the chunk's audio without its text says it, if this phone has not; nothing for a failure. */
    fun noticeUntranscribed(code: String?) {
        if (code == RecordingLimits.TOO_LONG_CODE) sayTextEnded()
    }

    /**
     * From here on the recording is kept as audio, without its text: said
     * once, with the chime and a notification (A.249; Voice says the same).
     */
    private fun sayTextEnded() {
        if (textEndedSaid) return
        textEndedSaid = true
        warned = true
        platform.playLongRecordingWarning()
        app.toasts.show(RecordingLimits.TOO_LONG_MESSAGE, 10.0)
        platform.postNotice(LocalNotice.TEXT_ENDED)
    }

    private fun startTicker(gen: Int) {
        tickJob?.cancel()
        tickJob = scope.launch {
            while (currentCoroutineContext().isActive && gen == generation && state == State.RECORDING) {
                val now = recorder?.elapsed ?: 0.0
                _snapshot.update { it.copy(elapsed = now) }
                if (now >= timings.untranscribed) {
                    sayTextEnded()
                } else if (!warned && now >= timings.longRecording) {
                    warned = true
                    platform.playLongRecordingWarning()
                    app.toasts.show(RecordingLimits.LONG_RECORDING_WARNING, 10.0)
                    platform.postNotice(LocalNotice.LONG_RECORDING)
                }
                delay(millis(timings.tick))
            }
        }
    }

    // Stop

    /** Stop press (or "Stop & save" after an interruption). */
    fun stop() {
        if (state != State.RECORDING) return
        val sid = sessionId ?: return
        val rec = recorder ?: return
        val gen = generation
        setState(State.FINALIZING)
        tickJob?.cancel()
        endInterruption()
        // Started even when cancelled first (as a Swift task runs): the recorder
        // stops and its uploads finish whatever comes next.
        flowJob = scope.launch(start = CoroutineStart.ATOMIC) {
            var over = false
            try {
                val outcome = withContext(NonCancellable) {
                    rec.stop().also {
                        platform.deactivateRecording()
                        platform.dictationStopped(this@DictationController)
                    }
                }
                if (gen != generation) return@launch
                _snapshot.update { it.copy(elapsed = rec.elapsed) }
                when {
                    // Another device goes on with it, or ended it (A.247): in the
                    // server's words, also as a notification for a dictation in the background.
                    outcome.elsewhere != null -> {
                        callbacks.elsewhere()
                        stopped(outcome.elsewhere)
                        return@launch
                    }
                    outcome.fatalMessage != null -> {
                        platform.playErrorSound()
                        fail(outcome.fatalMessage)
                        return@launch
                    }
                    outcome.gone || outcome.produced == 0 -> {
                        if (!outcome.gone) {
                            discardQuietly(sid)
                            rec.forget(sid)
                            over = true
                        }
                        reset()
                        callbacks.failed(null, false)
                        return@launch
                    }
                    // Refused by the server (#755): in its words, as above.
                    outcome.failed.isNotEmpty() && outcome.refusal != null -> {
                        stopped(outcome.refusal)
                        return@launch
                    }
                    // Finalizing now would leave those chunks out of the transcript (B1).
                    outcome.failed.isNotEmpty() -> {
                        platform.playErrorSound()
                        fail(VoiceTurnController.MISSING_CHUNKS_MESSAGE)
                        return@launch
                    }
                }
                try {
                    val body = buildJsonObject {
                        put("total_chunks", outcome.totalForFinalize)
                        put("device_key", platform.deviceKey)
                    }
                    app.api.send(
                        ApiRequest.json("POST", ApiPath.streamingFinalize(sid), body)
                            .copy(timeoutSeconds = LiveVoiceBackend.FINALIZE_TIMEOUT_SECONDS),
                    )
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    // Not when this was a retried finalize whose first answer was lost.
                    if (!(e is ApiError && VoiceTurnController.isAlreadyFinalizing(e))) {
                        if (gen != generation) return@launch
                        val words = RecordingDevice.wordsAtStop(e)
                        if (words != null) {
                            callbacks.elsewhere()
                            stopped(words)
                        } else {
                            platform.playErrorSound()
                            fail(TRANSCRIPTION_FAILED_MESSAGE)
                        }
                        return@launch
                    }
                }
                rec.forget(sid)
                over = true
                pollUntilDone(sid, gen)
            } finally {
                // Nobody here finishes it: it is offered to the person once the server has all of it.
                if (!over) rec.letGo(sid)
            }
        }
    }

    /** The recording ended here with the server's words, which the person may not see at once: the phone may be in a pocket. */
    private fun stopped(words: String) {
        platform.playErrorSound()
        platform.postNotice(LocalNotice.RECORDING_STOPPED, words)
        fail(words)
    }

    /**
     * After finalize (never before, #320): `/status` every 2 s until completed,
     * at most 15 minutes. How it ends otherwise is said, with the sound: the
     * person may have put the phone away (A.249).
     */
    private suspend fun pollUntilDone(sid: String, gen: Int) {
        var lateToast: Int? = null
        try {
            val began = System.nanoTime()
            val deadline = began + (timings.statusGiveUp * 1e9).toLong()
            while (gen == generation && state == State.FINALIZING && System.nanoTime() < deadline &&
                currentCoroutineContext().isActive
            ) {
                delay(millis(timings.statusPoll))
                if (gen != generation || state != State.FINALIZING) return
                val status = try {
                    app.api.get(ApiPath.streamingStatus(sid), poll = true, read = StreamingSessionStatus::from)
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    null
                }
                when (status?.streamingStatus) {
                    StreamingStatus.COMPLETED -> {
                        complete(sid, status.content)
                        return
                    }
                    StreamingStatus.FAILED -> {
                        platform.playErrorSound()
                        fail(TRANSCRIPTION_FAILED_MESSAGE)
                        return
                    }
                    StreamingStatus.RECORDING -> {
                        platform.playErrorSound()
                        fail(VoiceTurnController.GIVEN_BACK_MESSAGE)
                        return
                    }
                    else -> Unit
                }
                if (gen != generation || state != State.FINALIZING) return
                if (lateToast == null && System.nanoTime() - began >= (timings.textLate * 1e9).toLong()) {
                    platform.playLongRecordingWarning()
                    platform.postNotice(LocalNotice.TEXT_LATE)
                    lateToast = app.toasts.show(RecordingLimits.TEXT_LATE_MESSAGE, 24.0 * 60 * 60)
                }
            }
            if (gen == generation && state == State.FINALIZING) {
                platform.playErrorSound()
                fail(VoiceTurnController.TRANSCRIPTION_SLOW_MESSAGE)
            }
        } finally {
            lateToast?.let {
                app.toasts.dismiss(it)
                platform.withdrawNotice(LocalNotice.TEXT_LATE)
            }
        }
    }

    private fun complete(sid: String, content: String) {
        if (state != State.FINALIZING) return
        sseJob?.cancel()
        setState(State.IDLE)
        callbacks.finished(sid, content)
    }

    // Interruptions, leave, cancel

    /** Resume after an interruption (the button reads "Resume"). */
    fun resume() {
        if (state != State.RECORDING || !isInterrupted) return
        val rec = recorder ?: return
        try {
            platform.reactivateRecording()
            rec.resume()
            endInterruption()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            app.toasts.show(RESTART_FAILED_MESSAGE, 8.0)
        }
    }

    /** Another app or a call took the microphone. */
    fun systemInterruptionBegan() {
        holdForInterruption(CALL_MESSAGE)
    }

    /**
     * The headphones' microphone went away (#423): hold rather than record
     * from the phone's microphone; the microphone keeps running, so Resume
     * needs no restart. Returns whether the recording was paused now.
     */
    fun headsetMicLost(): Boolean = holdForInterruption(HEADSET_MESSAGE, keepCapture = true)

    /**
     * Also when the microphone could not restart after a route change.
     * [keepCapture]: drop samples but keep the microphone running. Returns
     * whether this began a hold.
     */
    private fun holdForInterruption(message: String, keepCapture: Boolean = false): Boolean {
        if (state != State.RECORDING) return false
        if (isInterrupted) {
            // A call during a lost-headset hold: capture stops now (no second alert).
            if (holdKeepsCapture && !keepCapture) {
                recorder?.interrupt()
                holdKeepsCapture = false
            }
            return false
        }
        holdKeepsCapture = keepCapture
        if (keepCapture) recorder?.pause() else recorder?.interrupt()
        _snapshot.update { it.copy(isInterrupted = true) }
        platform.playInterruptionAlert()
        interruptionToast = app.toasts.show(message, 24.0 * 60 * 60)
        platform.postNotice(LocalNotice.RECORDING_PAUSED)
        return true
    }

    fun systemInterruptionEnded() {
        if (state == State.RECORDING && isInterrupted) platform.playInterruptionAlert()
    }

    private fun endInterruption() {
        _snapshot.update { it.copy(isInterrupted = false) }
        holdKeepsCapture = false
        interruptionToast?.let { app.toasts.dismiss(it) }
        interruptionToast = null
        platform.withdrawNotice(LocalNotice.RECORDING_PAUSED)
    }

    /**
     * The form went away for good (web: unmount; #753).
     * - Recording: capture stops at once, the unfinished piece is queued with
     *   the others, and nothing is finalized: the Voice page's recovery banner
     *   offers the recording. Once the server has every chunk the session is
     *   released, so it is offered at once. A recording under
     *   [VoiceRecorder.SHORTEST_KEPT_RECORDING] with no earlier piece is
     *   discarded. A session continued meanwhile is left alone.
     * - Starting: no recording starts, and the session made for it is discarded.
     * - Finalizing: the Stop already on its way finishes, and its transcript
     *   lands in the form's draft, as before.
     * Returns what became of the left recording (tests await it), when one was left.
     */
    fun leave(): Deferred<RecordingLeft>? {
        // The form is gone, and "Save audio" with it.
        discardCopy()
        return leaveRecording()
    }

    private fun leaveRecording(): Deferred<RecordingLeft>? = when (state) {
        State.RECORDING -> {
            val rec = recorder
            if (rec == null) {
                cancel()
                null
            } else {
                generation += 1
                val left = rec.leave(discard = ::discardQuietly)
                listOf(sseJob, flowJob, tickJob).forEach { it?.cancel() }
                platform.deactivateRecording()
                platform.dictationStopped(this)
                endInterruption()
                reset()
                callbacks.failed(null, false)
                left
            }
        }
        State.INITIALIZING -> {
            // The start flow sees the new generation and discards its session.
            generation += 1
            setState(State.IDLE)
            callbacks.failed(null, false)
            null
        }
        State.FINALIZING, State.IDLE, State.ERROR -> null
    }

    /**
     * Sign-out (review 4, finding 4): a recording is left as a closed form
     * leaves it ([leave]), so the segment not yet cut joins the queued chunks
     * and, after a sign-out the person did not ask for (a 401), uploads when
     * the same account signs in again, as a Voice recording does. (A Logout
     * has deleted that account's queue first, so nothing is kept then.)
     * Anything else stops at once ([cancel]).
     */
    fun signedOut() {
        if (state == State.RECORDING && recorder != null) leave() else cancel()
    }

    /** Everything stops at once, and the segment not yet cut is dropped. Stored chunks stay on the server. */
    fun cancel() {
        generation += 1
        discardCopy()
        recorder?.cancel()
        listOf(sseJob, flowJob, tickJob).forEach { it?.cancel() }
        if (isActive) platform.deactivateRecording()
        platform.dictationStopped(this)
        endInterruption()
        reset()
    }

    /** "Retry" press after an error. */
    fun clearError() {
        if (state == State.ERROR) setState(State.IDLE)
    }

    private fun reset() {
        setState(State.IDLE)
        sessionId = null
        recorder = null
    }

    /**
     * The server took no more of this recording (past what one recording may
     * hold, the uploader's limit): said in its words, then stopped and
     * finalized with the chunks it holds, so the text comes as after Stop. The
     * whole recording stays for "Save audio". Found at Stop, it is only said.
     */
    fun reachedLimit(message: String) {
        if (state != State.RECORDING && state != State.FINALIZING) return
        platform.playErrorSound()
        app.toasts.show(message, 10.0)
        if (state == State.RECORDING) stop()
    }

    /**
     * Nothing more can be recorded into the session: the server could not read
     * its audio, or another device goes on with it or ended it (A.247).
     * Recording stops as when the form goes away ([leave]): the piece not yet
     * cut is sent with the others, and nothing is finalized.
     */
    private fun cannotGoOn(message: String) {
        if (state != State.RECORDING) return
        generation += 1
        recorder?.leave(discard = {})
        platform.deactivateRecording()
        platform.dictationStopped(this)
        endInterruption()
        stopped(message)
    }

    private fun fail(message: String) {
        sseJob?.cancel()
        tickJob?.cancel()
        setState(State.ERROR)
        callbacks.failed(message, false)
    }

    private suspend fun discardQuietly(sid: String) = quietly {
        app.api.send(ApiRequest("DELETE", ApiPath.streamingDiscard(sid), query = listOf("device_key" to platform.deviceKey)))
    }

    private suspend fun quietly(block: suspend () -> Unit) {
        try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Ignored, as the iPhone's `try?`: these answers change nothing.
        }
    }

    companion object {
        /**
         * The transcription stream's options. Ends on `all_complete` and on
         * `session_taken_over` (#388). Not on `close`: the server ends one
         * connection after two hours (`backend/routes/sse.py`), recording or
         * not, so the stream reconnects from the last chunk, as the web does;
         * a dictation past two hours keeps its live text and hears the
         * two-hour message (`RecordingLimits`).
         */
        val STREAM_OPTIONS = SseClient.Options(
            stallTimeoutMs = 45_000,
            reconnectDelayMs = 3_000,
            maxReconnects = 20,
            terminalEvents = setOf("all_complete", RecordingDevice.TAKEN_OVER_CODE),
        )

        const val SAVED_FILE_NAME = "loore-dictation.m4a"
        const val VOICE_ACTIVE_MESSAGE = "Finish the voice conversation first."
        const val START_FAILED_MESSAGE = "Could not start recording."
        const val TRANSCRIPTION_FAILED_MESSAGE = "Streaming transcription failed"
        const val RESTART_FAILED_MESSAGE = "The microphone could not restart. Try again in a moment."
        const val CALL_MESSAGE = "Recording paused — another app took the microphone (phone call?). Everything up to " +
            "the interruption is saved. Press Resume to continue."
        const val HEADSET_MESSAGE = "Recording paused — the headphones’ microphone disconnected. Everything up to here " +
            "is saved. Press Resume to continue."
        const val DEVICE_CHANGE_MESSAGE = "Recording paused — the microphone stopped after an audio device change. " +
            "Everything up to here is saved. Press Resume to continue."

        private fun millis(seconds: Double): Long = if (seconds <= 0) 0 else maxOf(1L, (seconds * 1000).roundToLong())
    }
}
