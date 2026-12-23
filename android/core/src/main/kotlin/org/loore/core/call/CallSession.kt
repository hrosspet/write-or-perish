package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import java.security.SecureRandom

/** Loore's voice in a call ([CallPlayer]; a simulated one in the tests). */
interface CallVoicePlaying {
    /** The reply's first sound is out. */
    var onSounding: ((replyId: Int) -> Unit)?

    /** The part was played to its end (or could not be loaded: it is left out). */
    var onHeard: ((replyId: Int, index: Int) -> Unit)?
    fun load(replyId: Int, index: Int, url: String)
    fun begin(replyId: Int)
    fun quieter()

    /** It waits where it is, until [louder]. */
    fun hold()
    fun louder()
    fun silence()

    /** How far the voice has come, null when nothing of a reply was heard yet. */
    fun position(): CallPosition?

    /** Whether its sound is in the room now (and shortly after). */
    val isSounding: Boolean

    /** The last samples that left it, for the line on the screen. */
    fun latest(count: Int): FloatArray
    fun close()
}

/** How a call ended. */
data class CallOutcome(
    val reason: CallEndReason,
    val message: String? = null,
    /** Where the thread opens. */
    val node: Int? = null,
    /** Words that are not saved ("" when only their sound is known). */
    val unsaved: String? = null,
    /** They are tried again, and another outcome says when it worked. */
    val trying: Boolean = false,
)

/** The server's answer to a call's start. */
data class CallStart(val callId: String, val parentId: Int? = null, val secret: CallSecret? = null) {
    companion object {
        fun of(body: JsonObject): CallStart? {
            val callId = body.string("call_id") ?: return null
            return CallStart(callId, body.int("parent_id"), CallSecret.of(body.obj("transcription")))
        }
    }
}

/**
 * One live call: puts the microphone, the transcription, the rules
 * ([CallEngine]), Loore's voice and the server together (the web's
 * `call/session.js`). It knows neither the phone's sound (`CallSound`) nor the
 * screen (`CallController`); time and network come from outside, so that whole
 * calls run in the tests (`CallSimulationTest`).
 *
 * [nodeId]: the thread the call goes on in. [queue] sends the recordings; it
 * outlives the call. [onView]: what the screen shows, when it has changed.
 * [onOver]: the call has ended; again when it is known what became of the last words.
 */
class CallSession(
    private val time: CallTime,
    network: CallNetwork,
    private val queue: CallRecordingQueue,
    private val player: CallVoicePlaying,
    private val timing: CallTiming,
    started: CallStart,
    nodeId: Int? = null,
    callKey: String = randomKey(),
    private val onView: (CallPicture) -> Unit,
    private val onOver: (CallOutcome) -> Unit,
) {
    val wave = CallWave(time).also { it.latest = player::latest }
    private val server = CallServer(network, time)
    private val callId = started.callId
    private val callKey = "$callKey-"

    /** The microphone isn't needed any more: the call ends. */
    var onDeaf: (() -> Unit)? = null

    /** Everything that was said is saved, or given up. */
    var onSettled: (() -> Unit)? = null

    private val engine = CallEngine(
        clock = { time.now }, position = player::position, keyPrefix = this.callKey, parentId = started.parentId ?: nodeId,
    )
    private val recordings = CallRecordings()
    private val detector = CallVoiceDetector()
    private val gate = CallGate<ShortArray>()
    private val meter = CallLevelMeter()
    private val toneMeter = CallToneMeter()

    private var isOver = false
    private var isDeaf = false // the call ends: nothing more is heard
    private var isDropped = false // signed out: what still comes changes nothing
    private var isMuted = false
    private var segment = 1 // the one sound goes to now
    private var frames = 0
    private var shown: CallPicture? = null
    private val following = HashMap<Int, CallReplyFollower>()

    /**
     * The turns the server has not answered yet, and who waits for each; and
     * those of which a try has failed.
     */
    private val onTheWay = HashMap<String, ArrayList<(CallTurnAnswer) -> Unit>>()
    private val inTrouble = HashSet<String>()

    /** The segments whose words went with the call's end, not with a turn. */
    private var endTook: List<Int> = emptyList()

    /** Which segments an entry's recording in the thread already has. */
    private val attached = HashMap<Int, List<Int>>()

    private val events = ArrayDeque<CallEvent>()
    private var isWorking = false

    private var isClosing = false // the app closes: nothing can be waited for
    private var unsent: (() -> CallEnd)? = null // what a closing app still sends after the call's end

    private val transcriber = CallTranscriber(
        time = time,
        secret = started.secret,
        getSecret = { server.freshSecret(callId, it) },
        openSocket = { network.socket(it.url, it.value) },
        dispatch = ::dispatch,
    )
    private val ticking = time.every(TICK_MS) { tick() }

    init {
        player.onSounding = { replyId ->
            timing.firstSound(replyId)
            dispatch(CallEvent.Sounding(replyId))
        }
        player.onHeard = { replyId, index -> dispatch(CallEvent.Heard(replyId, index)) }
        show()
    }

    // Events in, commands out

    /** Events that come while commands are carried out wait their turn. */
    private fun dispatch(event: CallEvent) {
        if (isDropped) return
        events += event
        if (isWorking) return
        isWorking = true
        while (events.isNotEmpty()) engine.handle(events.removeFirst()).forEach(::carryOut)
        isWorking = false
        val view = engine.view()
        if (view.state == CallPicture.State.ENDING) closeMicrophone()
        show(view)
    }

    private fun show(view: CallPicture = engine.view()) {
        if (view == shown) return
        shown = view
        onView(view)
    }

    private fun carryOut(command: CallCommand) {
        when (command) {
            is CallCommand.Again ->
                recordings.end(command.segments, command.seconds)?.let { transcriber.again(command.segment, it) }
            is CallCommand.Commit -> {
                gate.close()
                segment = command.segment + 1
                transcriber.commit(command.segment)
            }
            is CallCommand.Turn -> takeTurn(command.turn)
            is CallCommand.Follow ->
                following[command.replyId] = server.followReply(command.replyId) { takeReply(command.replyId, it) }
            is CallCommand.Unfollow -> following.remove(command.replyId)?.stop()
            is CallCommand.Load -> player.load(command.replyId, command.index, command.url)
            is CallCommand.Begin -> player.begin(command.replyId)
            CallCommand.Quieter -> player.quieter()
            CallCommand.Hold -> player.hold()
            CallCommand.Louder -> player.louder()
            CallCommand.Silence -> player.silence()
            is CallCommand.Stop -> server.stopReply(command.replyId, command.heard)
            is CallCommand.Recording -> keepRecording(command.entryId, command.segments)
            CallCommand.LessSensitive -> detector.lessSensitive()
            CallCommand.AsSensitive -> detector.asSensitive()
            is CallCommand.Finish -> finish(command.finish)
        }
    }

    private fun takeReply(replyId: Int, event: CallEvent) {
        if (event is CallEvent.Part) timing.firstPart(replyId)
        dispatch(if (event is CallEvent.Failed && event.error == null) event.copy(error = NO_ANSWER_TEXT) else event)
    }

    // The turn

    private fun takeTurn(turn: CallTurn) {
        val key = turn.key
        timing.start(key, turn.pausedAt)
        val body = buildJsonObject {
            put("call_id", callId)
            put("key", key)
            put("text", turn.text)
            put("parent_id", turn.parentId)
            put("seconds", transcriber.takeSeconds())
            turn.replaces?.let { put("replaces", it) }
            if (turn.silent) put("silent", true)
            if (turn.missing) put("recording", true)
        }
        onTheWay[key] = ArrayList()
        // Taken now: the call may end meanwhile and let go of the sound.
        val file = if (turn.missing) recordings.file(turn.segments) else null
        server.sendTurn(
            body,
            onTrouble = {
                inTrouble += key
                dispatch(CallEvent.Trouble(key))
            },
            isTaken = { turn.segments.any { it in endTook } },
            isLast = { isOver },
        ) { answer ->
            if (turn.missing && !answer.refused && answer.entryId != null) {
                inTrouble -= key
                dispatch(CallEvent.Taken(key))
                fromRecording(turn, answer.entryId, file) { turnAnswered(key, it) }
            } else {
                turnAnswered(key, answer)
            }
        }
    }

    private fun turnAnswered(key: String, answer: CallTurnAnswer) {
        inTrouble -= key
        onTheWay.remove(key)?.forEach { it(answer) }
        if (answer.refused) {
            val message = answer.message ?: if (answer.ends) null else NOT_SENT_TEXT
            dispatch(CallEvent.Refused(key, message, answer.ends, answer.entryId))
        } else if (answer.entryId != null) {
            timing.answered(key, answer.replyId)
            dispatch(CallEvent.Answered(key, answer.entryId, answer.replyId, answer.text))
        }
    }

    /** The transcription broke down: the words come from the recording. */
    private fun fromRecording(turn: CallTurn, entryId: Int, file: ByteArray?, done: (CallTurnAnswer) -> Unit) {
        fun take(heard: CallRecordingQueue.Heard) {
            if (heard.text != null) attached[entryId] = turn.segments
            // After the end of the call there is no reply to wait for.
            if (heard.replyId != null || (isOver && heard.text != null)) {
                done(CallTurnAnswer(entryId = entryId, replyId = heard.replyId, text = heard.text))
            } else {
                // The entry and its recording are saved; the call goes on.
                val message = heard.failure?.text ?: NOT_UNDERSTOOD_TEXT
                done(CallTurnAnswer(refused = true, entryId = entryId, message = message))
            }
        }
        if (file == null) return take(CallRecordingQueue.Heard())
        queue.transcribe(CallUpload(callId, entryId, file, silent = turn.silent), { !isOver }, ::take)
    }

    private fun keepRecording(entryId: Int, segments: List<Int>) {
        if (attached[entryId] != segments) {
            recordings.file(segments)?.let { queue.send(CallUpload(callId, entryId, it)) }
        }
        recordings.forget(segments)
    }

    // The microphone

    private var isDrawn = false // the person's voice, on the line

    /** On the line, too, a key that is pressed while Loore speaks is no voice. */
    private fun drawVoice(on: Boolean, change: CallVoiceDetector.Change? = null) {
        if (on == isDrawn) return
        isDrawn = on
        wave.voice(on, if (change == null) 0.0 else (if (change.from > 0) change.from else change.since) + 40)
    }

    /** 20 ms of the microphone's sound ([CallVoice.FRAME] samples). */
    fun frame(samples: ShortArray) {
        if (isOver || isDeaf) return
        frames += 1
        if (!isMuted) {
            val isLoore = player.isSounding
            detector.loore(isLoore)
            val change = detector.push(meter.level(samples), toneMeter.tone(samples))
            drawVoice(detector.voice && (detector.sure || !isLoore), change)
            if (change != null) {
                dispatch(if (change.voice) CallEvent.Sound(change.since, change.sure) else CallEvent.Silence(change.since))
            }
            if (isOver) return
            for (frame in gate.push(samples, detector.voice, change?.from ?: 0.0)) {
                transcriber.append(frame)
                recordings.append(segment, frame)
            }
        }
        wave.frame(samples, CallVoice.FRAME_MS)
        if (frames % TICK_FRAMES == 0) tick()
    }

    private fun tick() {
        if (isOver) return
        transcriber.tick()
        dispatch(CallEvent.Tick(detector.dip))
    }

    private fun quietMicrophone() {
        drawVoice(false)
        detector.reset()
        gate.reset()
    }

    /**
     * The microphone is gone (a phone call, another app, a headset that went
     * away); `blocked`: what the person can do.
     */
    fun microphoneLost(blocked: String? = null) {
        if (isOver || isDeaf) return
        quietMicrophone()
        dispatch(CallEvent.Microphone(false, blocked))
    }

    fun microphoneBack() {
        if (isOver || isDeaf) return
        dispatch(CallEvent.Microphone(true))
    }

    fun mute(on: Boolean) {
        if (isOver || isMuted == on) return
        isMuted = on
        quietMicrophone()
        dispatch(if (on) CallEvent.Mute else CallEvent.Unmute)
    }

    /**
     * From the press on End nothing more is heard; the last words may still be
     * on their way.
     */
    private fun closeMicrophone() {
        if (isDeaf) return
        isDeaf = true
        onDeaf?.invoke()
    }

    // The network

    fun networkLost() = transcriber.networkLost()
    fun networkBack() = transcriber.networkBack()
    fun networkChanged() = transcriber.networkChanged()

    // The end

    fun end(reason: CallEndReason = CallEndReason.PERSON) = dispatch(CallEvent.End(reason))

    /**
     * The screen is gone, the app is not (the web's `leave`): an ordinary end, whose
     * words are tried on. A call that has ended goes on trying as it is.
     */
    fun leave() = dispatch(CallEvent.End(CallEndReason.LEAVE))

    /** The app closes: what was said goes out now, and nothing is waited for. */
    fun closeNow() {
        if (isClosing) return
        isClosing = true
        unsent?.let { server.endCallNow(it()) }
        dispatch(CallEvent.Leave)
    }

    /** Signed out: nothing can be sent any more, and nothing goes on. */
    fun drop() {
        isDropped = true
        isOver = true
        isClosing = true
        unsent = null
        close()
        onSettled?.invoke()
    }

    private fun close() {
        ticking.cancel()
        closeMicrophone()
        transcriber.close()
        following.values.forEach { it.stop() }
        following.clear()
        player.close()
    }

    private fun finish(how: CallFinish) {
        isOver = true
        val file = if (how.segments.isEmpty()) null else recordings.file(how.segments)
        val end = CallEnd(
            callId = callId, key = "${callKey}end", text = how.text, parentId = how.parentId,
            seconds = transcriber.takeSeconds(), recording = how.missing && file != null && !isClosing,
        )
        close()
        if (isClosing) {
            endTook = how.segments
            server.endCallNow(end)
            onSettled?.invoke()
            return
        }
        lastTurn(how, end) { sendEnd(how, it, file) }
    }

    private fun say(how: CallFinish, node: Int? = null, unsaved: String? = null, trying: Boolean = false) =
        onOver(CallOutcome(how.reason, how.message, node ?: engine.view().node, unsaved, trying))

    /**
     * The last turn may still be on its way. What was said after it belongs under
     * its entry, so its answer is waited for, however long it takes.
     */
    private fun lastTurn(how: CallFinish, end: CallEnd, done: (CallEnd) -> Unit) {
        val key = how.after
        val waiting = onTheWay[key] ?: return done(end)
        val instead = end.copy(text = how.unsaved, recording = false)
        unsent = { if (key in inTrouble) instead else end }
        val notYet = time.after(NOT_YET_SAVED_MS) { say(how, unsaved = how.unsaved ?: "", trying = true) }
        waiting.add { answer ->
            notYet.cancel()
            val last = when {
                answer.entryId != null -> end.copy(parentId = answer.entryId)
                how.unsaved != null -> end.copy(text = how.unsaved)
                else -> end
            }
            // The engine hears of the answer first, so that the thread is known.
            time.after(0.0) { done(last) }
        }
    }

    private fun sendEnd(how: CallFinish, end: CallEnd, file: ByteArray?) {
        val isWorthIt = !end.text.isNullOrEmpty() || end.recording
        unsent = if (isWorthIt) ({ end }) else null

        fun over(entryId: Int?, unsaved: String?) {
            unsent = null
            say(how, node = entryId, unsaved = unsaved)
            if (entryId == null || file == null) {
                onSettled?.invoke()
                return
            }
            val kept = CallUpload(callId, entryId, file)
            if (end.recording) {
                queue.transcribe(kept, { false }) { onSettled?.invoke() }
            } else {
                queue.send(kept)
                onSettled?.invoke()
            }
        }

        fun attempt(i: Int) {
            server.endCall(end) { answer ->
                when {
                    answer is CallAnswer.Ok -> over(answer.body.int("entry_id"), null)
                    // Nothing to save: the end itself is not worth waiting for.
                    !isWorthIt -> over(null, null)
                    answer is CallAnswer.Failed && !answer.failure.mayPass -> over(null, end.text ?: "")
                    else -> {
                        // Said meanwhile, so that the words can be seen; tried on as
                        // long as the app is open.
                        say(how, unsaved = end.text ?: "", trying = true)
                        time.after(END_RETRY_MS[minOf(i, END_RETRY_MS.size - 1)]) { attempt(i + 1) }
                    }
                }
            }
        }
        attempt(0)
    }

    companion object {
        // INTRODUCED HEURISTICS (the web's).
        const val TICK_FRAMES = 5 // a tick with every fifth frame: ten a second
        const val TICK_MS = 250.0 // and without frames (no microphone), from a timer
        val END_RETRY_MS = doubleArrayOf(1000.0, 3000.0, 8000.0, 20_000.0)

        /** A turn that takes longer than this at the end is said to be not saved yet. */
        const val NOT_YET_SAVED_MS = 2000.0

        const val NO_ANSWER_TEXT = "Loore couldn't answer. What you said is saved. Say something to try again."
        const val NOT_SENT_TEXT = "Loore can't be reached. What you said is kept and goes with your next words."
        const val NOT_UNDERSTOOD_TEXT = "Loore couldn't make out what you said. Say it once more."

        fun randomKey(): String {
            val bytes = ByteArray(9).also { SecureRandom().nextBytes(it) }
            return bytes.joinToString("") { "%02x".format(it) }
        }
    }
}
