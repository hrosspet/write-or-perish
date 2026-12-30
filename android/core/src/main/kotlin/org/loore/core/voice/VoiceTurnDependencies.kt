package org.loore.core.voice

import kotlinx.coroutines.Deferred
import kotlinx.coroutines.flow.Flow
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.PcmSource
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.UploadOutcome
import org.loore.core.call.CallAlong
import org.loore.core.call.CallOutcome
import org.loore.core.feature.ToolApproval
import org.loore.core.model.GleanSources
import org.loore.core.model.LLMStatus
import org.loore.core.net.SseMessage
import org.loore.core.state.AppState

// What a voice turn needs from the outside world, as interfaces so the turn's
// state machine is unit-tested with fakes (port of `VoiceTurnDependencies.swift`,
// design §3.10). Every method is called on the controller's thread (the main
// thread in the app).

/** The network calls of a voice turn (map C §9; live: [LiveVoiceBackend]). */
interface VoiceBackend {
    /** `POST /api/drafts/streaming/init`. */
    suspend fun startSession(parentId: Int?, aiUsage: String): StreamingInitResponse

    /**
     * `POST …/claim` before "Continue recording" (#388): this phone becomes the
     * session's writer, and recording stops at the device that had it before.
     * [takeOver]: also while that device still holds it (A.247).
     */
    suspend fun claimSession(sessionId: String, takeOver: Boolean = false): StreamingClaimResponse

    /** The session's chunk upload address, as a path (`/api/drafts/streaming/<sid>/audio-chunk`). */
    fun uploadUrl(sessionId: String): String

    /**
     * `POST …/finalize`. A 400 "not in recording state" (a retried finalize
     * whose first answer was lost) must be treated as success by the caller.
     * [entry] "glean": the first recording of a fresh Glean-card session (#435).
     */
    suspend fun finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?)

    /** `GET …/status`. */
    suspend fun sessionStatus(sessionId: String): StreamingSessionStatus

    /** Legacy `POST /api/voice/` when finalize created no reply node. */
    suspend fun legacyVoice(
        content: String,
        model: String?,
        aiUsage: String?,
        parentId: Int?,
        sessionId: String?,
        entry: String?,
    ): VoiceSessionResponse

    /** `GET /api/nodes/<id>/llm-status`. */
    suspend fun llmStatus(nodeId: Int): LLMStatus

    /**
     * `POST /api/read/from-node/<id>` with `{}`: a glean under the node, a live
     * call on the server's default model (the Voice screen has no picker, as on
     * the web; the default is what `suggested-model?purpose=read` names).
     * [source] (NEWS_GLEAN_V1) "news" or "world_risks" posts to that source's
     * route instead; null or "people" is the tweets' route.
     */
    suspend fun startGlean(nodeId: Int, source: String?): GleanStartResponse

    /** `POST /api/nodes/<id>/tts`: [TTSTriggerOutcome.Ready] for 200, [TTSTriggerOutcome.Started] for 202. */
    suspend fun requestTTS(nodeId: Int): TTSTriggerOutcome

    /** `GET /api/nodes/<id>/tts-status`. */
    suspend fun ttsStatus(nodeId: Int): TTSStatus

    /**
     * `GET /api/sse/nodes/<id>/tts-stream[?last_chunk=N]`, reconnecting with the
     * highest chunk seen. Collecting it opens it; cancelling the collector closes it.
     */
    fun ttsStream(nodeId: Int, lastChunk: Int?): Flow<SseMessage>

    /** `DELETE …/discard`. Never throws. */
    suspend fun discard(sessionId: String)

    /**
     * `GET /api/tool-approvals?node=<id>`: the write tool calls waiting for the
     * person's approval in that node's thread (Peter, 2026-11-12).
     */
    suspend fun pendingApprovals(nodeId: Int): List<ToolApproval>

    /**
     * `GET /api/voice/approval-announcement?node=<id>`: the spoken announcement
     * to append after the reply's audio while its changes wait.
     */
    suspend fun approvalAnnouncement(nodeId: Int): ApprovalAnnouncement

    /** Server clock (`GET /api/voice/timing/clock`, seconds). */
    suspend fun timingClock(): Double

    /** `POST /api/voice/timing`. Never throws. */
    suspend fun postTiming(nodeId: Int, marks: Map<String, Double>, offsetMs: Double, rttMs: Double)
}

/**
 * The recorder as the turn sees it (live: the app's recorder over the chunk
 * uploader). The callbacks are set by the controller and called on its thread.
 */
interface VoiceRecording {
    /** Seconds recorded, including an offset for a resumed session. */
    val elapsed: Double

    /** Debug file source reached its end (acts as "stop and send"). */
    var onSourceEnded: (() -> Unit)?

    /** The server could not read the recording's beginning (`init_parse_failed`): it stops here. The audio stays on the phone. */
    var onFatal: ((String) -> Unit)?

    /**
     * Another device went on with the recording, or it has ended (A.247), with
     * the sentence for the person: recording stops here, what is left is sent,
     * and nothing is finalized. Not while [stop] runs: its outcome has it.
     */
    var onElsewhere: ((String) -> Unit)?

    /**
     * The server refused a chunk as past what one recording may hold (the
     * uploader's limit), with its words: no later chunk is sent; the chunks
     * before are on the server, so the recording stops and is finalized.
     */
    var onLimit: ((String) -> Unit)?

    /**
     * The server refuses this recording's audio (402, 429), so nothing more of
     * it would reach Loore: the recording stops at once, and [stop]'s outcome
     * has the server's words (#755). The audio stays on the phone.
     */
    var onRefused: (() -> Unit)?

    /**
     * The microphone stopped and could not be restarted (after a route
     * change): capture is held, as after an interruption.
     */
    var onSourceFailed: (() -> Unit)?

    /** Starts capture; chunks go to [uploadUrl] numbered from [firstChunkIndex]. Throws when the microphone cannot start. */
    fun start(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double)

    /**
     * As [start], but the chunks stay on the phone until [releaseHeldChunks]
     * (#388: a continued recording sends nothing before its claim answered).
     */
    fun startHoldingChunks(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double)

    /**
     * The claim answered: the held chunks and every later one go to the server,
     * numbered from [firstChunkIndex] (the index the claim named).
     */
    fun releaseHeldChunks(firstChunkIndex: Int)

    /**
     * A live conversation goes on along with it (docs/LIVE-CALL.md) and writes the words
     * down: the server only keeps the sound of the chunks sent from now on.
     */
    var storeOnly: Boolean

    /** The chunk ends here, and the next one begins: its number. All that was recorded so far is in the ones before. */
    fun cut(): Int

    /** Person's pause: flushes the current segment; capture keeps the session alive. */
    fun pause()

    /** Throws when the microphone does not restart. */
    fun resume()

    /** System interruption: flush what was captured and hold. */
    fun interrupt()

    /**
     * Stops capture, uploads everything, reports what the server stored. The
     * controller calls it in a non-cancellable context: the uploads finish
     * even when the turn is left meanwhile.
     */
    suspend fun stop(): UploadOutcome

    /**
     * A continued recording whose claim failed ends: what was recorded while it
     * waited is dropped. Any other recording that runs is left as by [leave],
     * without the segment not yet cut.
     */
    fun cancel()

    /**
     * Leaving mid-recording (#753): capture stops, the unfinished segment is
     * queued with the others, nothing is finalized. Free for a new recording at
     * once; the result says what became of the session, which is let go
     * ([letGo]) unless a recorder on this phone opened it again meanwhile.
     * One with nothing worth keeping goes to [discard] instead. Not [offered]:
     * it is not let go of yet; the live conversation it ran along with says
     * later whether something of it is to be offered ([offer]) or not ([forget]).
     */
    fun leave(offered: Boolean = true, discard: suspend (String) -> Unit): Deferred<RecordingLeft>

    /**
     * What is left of the recording of a live conversation can be offered: the
     * rest is sent, then the session is released on the server, also when
     * nothing of it is on the phone any more. Returns once that is done, or
     * can't be now.
     */
    suspend fun offer(sessionId: String)

    /**
     * Stopped, but not finalized: what is left is sent, then the session is
     * released on the server, so that it is offered to the person at once.
     */
    fun letGo(sessionId: String)

    /** The session is finalized or discarded: forgotten here once nothing of it is left to send. */
    fun forget(sessionId: String)

    /**
     * Before the claim of a continued recording: a release of it that is still
     * on its way is waited for, and none is sent until the claim has answered.
     */
    suspend fun beforeClaim(sessionId: String)

    /** The recording's transcription stream said that another device went on with it (#388). */
    fun continuedElsewhere()
}

/**
 * The live conversation of a recording (docs/LIVE-CALL.md), as the turn sees it (live: the
 * app's `CallController`). The recording is the turn's; the conversation listens along, and
 * whatever happens to it, the recording goes on.
 */
interface VoiceLive {
    /** This account speaks live with Loore. */
    val isOffered: Boolean

    /** The microphone is the conversation's: also when the recording goes on without it. */
    val hasMicrophone: Boolean

    /** The newest node of the thread has changed. */
    var onNode: ((Int) -> Unit)?

    /** It is over: with the answer to Stop, without one, or the recording goes on alone. */
    var onOver: ((CallOutcome) -> Unit)?

    /** The recording that goes on alone lost its microphone to another app (true), or could have it again. */
    var onTaken: ((Boolean) -> Unit)?

    /** The recording that goes on alone lost its headset. */
    var onHeadsetLost: (() -> Unit)?

    /** Stop was pressed just as Loore began to speak: the microphone is off, and this answer is said to its end. */
    val isSayingLast: Boolean

    /** The sign-in is over: nothing more is sent for this account, and what [takeKept] did not take is gone. */
    fun signedOut()

    /** That answer is over, and something is still to be answered ([onOver] follows). */
    var onSaidLast: (() -> Unit)?

    /**
     * In the press on Record: takes the phone's sound and asks the server, whose answer is
     * not waited for. False: the phone doesn't give it, and the recording is all there is.
     */
    fun press(nodeId: Int?): Boolean

    /** It records: the conversation listens along. [entry]: "glean" for a thread started from the Glean card. */
    fun open(along: CallAlong, nodeId: Int?, entry: String?)

    /**
     * "Stop", before the server has opened the recording: the microphone goes off, and
     * what was said since the press on Record is kept for [open].
     */
    fun stopEarly()

    /**
     * The screen is left before the server has opened the recording: the microphone goes
     * off, and what was heard since the press on Record is handed over. Null: too little
     * to keep, as for a recording that was left.
     */
    fun takeKept(): PcmSource?

    /** "Stop". False: there is no conversation (any more), and Stop is the recording's. */
    fun stop(): Boolean
    fun mute(on: Boolean)

    /** "Continue", after another app had the microphone. Throws while it still has it. */
    fun takeBack()

    /** Nothing records any more, or the screen is left: what has no answer yet goes out. */
    fun reset()
}

/** The queue player as the turn sees it (live: the app's chunk queue player). */
interface VoiceQueue {
    val hasAudio: Boolean
    val entryCount: Int

    /** The person wants audio to play (false after a pause). */
    val isPlaying: Boolean

    /** The queue ran out and waits for more chunks. */
    val waitingForChunks: Boolean

    /** More audio is still being generated for this queue (the time line's dot). */
    var generatingTTS: Boolean

    /** Replaces the queue with its first chunk and plays it; [onPlaying] when audio starts. */
    fun loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: () -> Unit)

    /** Appends a chunk (deduplicated by URL); false when it was already queued. */
    fun append(url: String, duration: Double?, chapterTitle: String?): Boolean

    /** Renames the chapter that starts at chunk [index]. */
    fun renameChapter(chunkIndex: Int, title: String)

    /** Stops playing; the queue stays loaded (replayable). */
    fun stop()

    /** Unloads the queue. */
    fun close()
}

/** Audio routing, cue and chimes as the turn sees them (live: the app's audio center). */
interface VoiceAudio {
    val queue: VoiceQueue

    /** Routes and focuses audio for recording; throws when it cannot. */
    fun activateForRecording()

    /**
     * As [activateForRecording], for a recording whose microphone is the live
     * conversation's ([VoiceLive.press] takes it).
     */
    fun activateForLive()

    /** Routes audio for a reply (a resumed reply, nothing recorded). */
    fun activateForReply()

    /** Activates again after an interruption (Resume); throws when it cannot. */
    fun reactivate()

    /** Stop: the routing switches from recording to playback. */
    fun switchToPlayback()

    /** The turn is over: audio focus and routing are released. */
    fun deactivate()

    /** The thinking cue (looping); calling it again while it plays re-asserts it. */
    fun startCue()
    fun stopCue()
    fun playErrorSound()

    /**
     * Says a refused turn's sentence aloud (#651, #648): its clip in the replies'
     * voice, else the device's own speech ([RefusalVoice]). Returns when it is
     * said, or when [stopSpeaking] stops it.
     */
    suspend fun speak(refusal: SpokenRefusal)

    /** Stops that sentence at once (a new recording starts); [speak] returns. */
    fun stopSpeaking()
    fun playInterruptionAlert()
    fun playLongRecordingWarning()

    /** Something the lock screen shows changed. */
    fun refreshNowPlaying()

    /** The conversation is over (the Voice screen closed): its lock-screen controls go. */
    fun voiceConversationEnded()

    /**
     * The approval announcement of reply [nodeId] joined the end of the queue:
     * it leaves the queue once none of that reply's changes waits.
     */
    fun announcementQueued(nodeId: Int, url: String)
}

/** Person-facing side effects: toasts and local notifications. */
interface VoiceNotices {
    /** Shows a toast for [duration] seconds; returns its id. */
    fun toast(text: String, duration: Double): Int

    /** A message that stays until the person dismisses it (#736). */
    fun lastingToast(text: String)
    fun dismissToast(id: Int)

    /** [body]: the notification's text, else the notice's own. */
    fun notify(notice: LocalNotice, body: String? = null)
    fun withdraw(notice: LocalNotice)

    /** The monthly spend cap was reached: the app's banner. */
    fun spendCapped()
}

/** The local notifications of a voice turn (§3.19), by their fixed identifiers. */
enum class LocalNotice(val id: String) {
    RECORDING_PAUSED("org.loore.voice.recording-paused"),
    LONG_RECORDING("org.loore.voice.long-recording"),

    /** The server took no more of the recording, which stopped (#736; the server's words go in the body). */
    RECORDING_STOPPED("org.loore.voice.recording-stopped"),
    RESUME_FAILED("org.loore.voice.resume-failed"),

    /** A lock-screen Record that could not start (the reason goes in the body). */
    RECORD_FAILED("org.loore.voice.record-failed"),

    /** A lock-screen Glean that could not start (#475; the reason goes in the body). */
    GLEAN_FAILED("org.loore.voice.glean-failed"),

    /**
     * A lock-screen Glean of News or World risks (NEWS_GLEAN_V1) refused because
     * the source has nothing (more) to read; the server's sentence is the body.
     */
    GLEAN_NOTHING_NEW("org.loore.voice.glean-nothing-new"),

    /** Two hours of one recording are turned into text: from here on it is kept as audio (A.249). */
    TEXT_ENDED("org.loore.voice.text-ended"),

    /** The text of a finished recording is late ([RecordingLimits.TEXT_LATE_MESSAGE]). */
    TEXT_LATE("org.loore.voice.text-late"),

    /** The server ended the sign-in while a recording ran or was being sent (A.249; `AppState.signOutLocally`). */
    SIGNED_OUT("org.loore.voice.signed-out");

    val title: String
        get() = when (this) {
            RECORDING_PAUSED -> "Recording paused — tap to resume"
            LONG_RECORDING -> RecordingLimits.LONG_RECORDING_TITLE
            RECORDING_STOPPED -> "Your recording has stopped"
            RESUME_FAILED -> "The recording could not resume"
            RECORD_FAILED -> "Loore could not start recording"
            GLEAN_FAILED -> "Loore could not start the glean"
            GLEAN_NOTHING_NEW -> "Nothing new to glean"
            TEXT_ENDED -> RecordingLimits.TOO_LONG_TITLE
            TEXT_LATE -> RecordingLimits.TEXT_LATE_TITLE
            SIGNED_OUT -> "You’ve been signed out"
        }

    val body: String
        get() = when (this) {
            RECORDING_PAUSED ->
                "The microphone stopped (a call, or another app or device took it). Everything up to the interruption is saved."
            LONG_RECORDING -> RecordingLimits.LONG_RECORDING_ADVICE
            RECORDING_STOPPED -> ChunkUploader.LONGEST_RECORDING_MESSAGE
            RESUME_FAILED -> "The microphone did not restart. Open Loore and press Resume; everything up to the pause is saved."
            RECORD_FAILED, GLEAN_FAILED -> "Open Loore and try again."
            GLEAN_NOTHING_NEW -> GleanSources.NOTHING_NEW_TEXT
            TEXT_ENDED -> RecordingLimits.TOO_LONG_ADVICE
            TEXT_LATE -> RecordingLimits.TEXT_LATE_ADVICE
            SIGNED_OUT -> AppState.KEPT_AFTER_SIGN_OUT
        }
}

/**
 * The server's limits on one recording as Voice says them (port of
 * `RecordingLimits.swift`; `backend/utils/recording_limits.py`, web
 * `utils/recordingLimits.js`). The four-hour words are
 * [ChunkUploader.LONGEST_RECORDING_MESSAGE].
 *
 * Past the length one recording may have transcribed (two hours; Peter,
 * 2026-11-21), the server keeps the rest of a recording as audio without
 * turning it into text. Said once per recording, when it has that much audio,
 * with the 59-minute warning's chime (A.249). Not a failure: no error sound.
 */
object RecordingLimits {
    const val TOO_LONG_CODE = "recording_too_long"

    /**
     * The most audio of one recording that is turned into text, in seconds
     * (backend `MAX_TRANSCRIBED_SECONDS`). The app counts what the server
     * counts (#736): the recording's audio, never the time spent paused.
     */
    const val TRANSCRIBED_SECONDS: Double = 2.0 * 60 * 60

    const val TOO_LONG_TITLE = "This recording is longer than two hours"
    const val TOO_LONG_ADVICE =
        "The rest of it is saved as audio, but not turned into text. For more text, continue in a new recording."
    const val TOO_LONG_MESSAGE = "$TOO_LONG_TITLE. $TOO_LONG_ADVICE"

    /** The 59-minute warning (#127). Nothing ends a recording at an hour: it names the two-hour transcription limit. */
    const val LONG_RECORDING_TITLE = "You’ve been recording for 59 minutes"
    const val LONG_RECORDING_ADVICE =
        "One recording is turned into text up to two hours; for longer, continue in a new recording."
    const val LONG_RECORDING_WARNING = "$LONG_RECORDING_TITLE. $LONG_RECORDING_ADVICE"

    /**
     * After Stop: the text comes within seconds; when it isn't there after a
     * minute (heuristic, as on the web), that is said once, with the chime and
     * a notification, and shown until it is there (A.249).
     */
    const val TEXT_LATE_SECONDS = 60.0
    const val TEXT_LATE_TITLE = "The text of your recording is taking longer than usual"
    const val TEXT_LATE_ADVICE = "What you said is saved, and Loore keeps trying. You don't have to wait here."
    const val TEXT_LATE_MESSAGE = "$TEXT_LATE_TITLE. $TEXT_LATE_ADVICE"

    /** The message for a `chunk_error` code, or null for a failure. */
    fun untranscribedMessage(code: String?): String? = if (code == TOO_LONG_CODE) TOO_LONG_MESSAGE else null
}
