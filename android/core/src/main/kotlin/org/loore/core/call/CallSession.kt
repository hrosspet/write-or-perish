package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.obj
import org.loore.core.json.string
import java.security.SecureRandom
import kotlin.math.roundToInt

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

/**
 * The recording that runs along (docs/LIVE-CALL.md), as the call sees it: the Voice
 * turn's own, whose microphone the call listens to. Whatever happens to the call, it
 * has what was said since the last answer.
 */
interface CallAlong {
    val sessionId: String

    /** A new piece of it begins here: its number. What was said before is in those before it. */
    fun next(): Int

    /** What was said before its piece [before] is answered, and has its own recording. */
    fun answered(before: Int)

    /** Nothing more is recorded. [saved]: the server has all of it, or what is missing is given up. */
    fun stop(saved: () -> Unit)

    /** It holds words that are nowhere else: it can be offered. */
    fun left()

    /** It holds no word, and there is no call that could tell the server so. */
    fun discard()
}

/** 20 ms of the microphone's sound, and when it was heard. */
class CallHeard(val at: Double, val samples: ShortArray)

/** The call is over. [node]: the newest one it made. [parentId]: where the recording goes on. */
data class CallOutcome(val how: CallOver, val node: Int? = null, val parentId: Int? = null)

/** The server's answer to a call's start. */
data class CallStart(val callId: String, val secret: CallSecret? = null) {
    companion object {
        fun of(body: JsonObject): CallStart? {
            val callId = body.string("call_id") ?: return null
            return CallStart(callId, CallSecret.of(body.obj("transcription")))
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
 * [starting]: the server's answer to the call's start, which may still be on its
 * way: what is said until then is kept and goes out with it. [nodeId]: the node the
 * first entry comes under. [entry]: "glean" when a new thread is started from the
 * Glean card. [queue] sends the recordings; it outlives the call. [onView]: what the
 * screen shows, when it has changed. [onOver]: the call is over; not told when the
 * screen was left while the answer to Stop was on its way.
 */
class CallSession(
    private val time: CallTime,
    network: CallNetwork,
    private val server: CallServer,
    private val along: CallAlong,
    private val queue: CallRecordingQueue,
    private val player: CallVoicePlaying,
    private val timing: CallTiming,
    private val starting: CallLater<Result<CallStart>>,
    nodeId: Int? = null,
    private val entry: String? = null,
    callKey: String = randomKey(),
    private val onView: (CallPicture) -> Unit,
    private val onOver: (CallOutcome) -> Unit,
) {
    val wave = CallWave(time).also { it.latest = player::latest }
    private var callId: String? = null
    private var isFirstSecret = true // that came with the start
    private val callKey = "$callKey-"

    /** The microphone isn't needed any more, by the call or by the recording. Loore still says its last answer. */
    var onMicrophoneOff: (() -> Unit)? = null

    /** Nor the loudspeaker: the phone's sound isn't needed any more. */
    var onDeaf: (() -> Unit)? = null

    /** Everything that was said is saved, or given up. */
    var onSettled: (() -> Unit)? = null

    /** For the recording's log: numbers only. */
    var onNote: ((String) -> Unit)? = null

    /** The moment that is gone through ([begin]); null: now. */
    private var replayed: Double? = null

    private val engine = CallEngine(
        clock = { replayed ?: time.now }, position = player::position, keyPrefix = this.callKey, parentId = nodeId,
    )
    private val recordings = CallRecordings()
    private val detector = CallVoiceDetector()
    private val gate = CallGate<ShortArray>()
    private val meter = CallLevelMeter()
    private val toneMeter = CallToneMeter()

    private var isOver = false
    private var isDeaf = false // the call ends: nothing more is heard
    private var isSilent = false // nor said
    private var isDropped = false // signed out: what still comes changes nothing
    private var isMuted = false
    private var segment = 1 // the one sound goes to now
    private var frames = 0
    private var shown: CallPicture? = null
    private val following = HashMap<Int, CallReplyFollower>()

    /** Which segments an entry's recording in the thread already has. */
    private val attached = HashMap<Int, List<Int>>()

    /** Whether an entry's own recording is saved. */
    private val saved = HashMap<Int, CallLater<Boolean>>()

    /**
     * The number of the piece of the running recording that began in the pause after
     * which the last turn was sent: all that is said later may not be in its entry.
     */
    private var sinceTurn = 0

    /** The newest answered part that the running recording still holds. */
    private var held: AnsweredPart? = null
    private var lettingGo = CallLater(Unit)

    /** The end was one with nothing unanswered: the server drops all of the recording. */
    private var nothingLeft = false

    /** Of the turn that Stop sent. */
    private var finalKey: String? = null

    /** The server learns how far Loore was heard. */
    private var interrupting = CallLater(Unit)

    /** The recording has ended with the listening, and the server has it. */
    private var stopped = CallLater(Unit)

    private val events = ArrayDeque<CallEvent>()
    private var isWorking = false

    /** Whether the engine was told that there is no transcription (yet). */
    private var isOffline = false

    /** The server's answer to the start: whether there is a transcription to be opened. */
    private val ready = CallLater<Boolean>()

    private val transcriber = CallTranscriber(
        time = time,
        ready = ready,
        getSecret = ::secret,
        openSocket = { network.socket(it.url, it.value) },
        dispatch = { event ->
            val wasOffline = isOffline
            if (event is CallEvent.Offline) isOffline = true
            if (event == CallEvent.Online) isOffline = false
            if (event != CallEvent.Online || wasOffline) dispatch(event)
        },
    )
    private val ticking = time.every(TICK_MS) { tick() }

    init {
        player.onSounding = { replyId ->
            timing.firstSound(replyId)
            dispatch(CallEvent.Sounding(replyId))
        }
        player.onHeard = { replyId, index -> dispatch(CallEvent.Heard(replyId, index)) }
        show()
        starting.then { start ->
            callId = start.getOrNull()?.callId
            if (callId == null) {
                goOnAlone(if (CallNotStarted.isWithoutAnswer(start)) CallAlone.SLOW else CallAlone.REFUSED, atOnce = true)
            } else if (isOffline && !isOver) {
                // From now on it is a connection like any other that is not there.
                dispatch(CallEvent.Offline())
            }
            ready.set(callId != null)
        }
    }

    private fun goOnAlone(why: CallAlone, atOnce: Boolean = false) = dispatch(CallEvent.Plain(why, atOnce))

    /** Without one there is no live transcription, now or in a minute. */
    private fun secret(done: (CallSecret?) -> Unit) = starting.then { start ->
        val started = start.getOrNull()
        when {
            started == null -> done(null)
            isFirstSecret && started.secret != null -> {
                isFirstSecret = false
                done(started.secret)
            }
            else -> server.freshSecret(started.callId) { secret, isRefused ->
                if (isRefused) goOnAlone(CallAlone.LOST)
                done(secret)
            }
        }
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
        if (view.state == CallPicture.State.ENDING) stopHearing()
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
            is CallCommand.Turn -> {
                if (!command.turn.final) sinceTurn = along.next()
                takeTurn(command.turn)
            }
            is CallCommand.Follow ->
                following[command.replyId] = server.followReply(command.replyId) { takeReply(command.replyId, it) }
            is CallCommand.Unfollow -> following.remove(command.replyId)?.stop()
            is CallCommand.Load -> player.load(command.replyId, command.index, command.url)
            is CallCommand.Begin -> player.begin(command.replyId)
            CallCommand.Quieter -> {
                noteLevels("Loore gets quieter")
                player.quieter()
            }
            CallCommand.Hold -> {
                noteLevels("Loore waits")
                player.hold()
            }
            CallCommand.Louder -> player.louder()
            CallCommand.Silence -> player.silence()
            is CallCommand.Stop -> {
                val told = CallLater<Unit>()
                interrupting = told
                server.stopReply(command.replyId, command.heard, command.ended) { told.set(Unit) }
            }
            CallCommand.Deaf -> {
                microphoneOff()
                onMicrophoneOff?.invoke()
            }
            is CallCommand.Recording -> keepRecording(command.entryId, command.segments)
            is CallCommand.Passed -> passed(command)
            CallCommand.LessSensitive -> {
                detector.lessSensitive()
                noteLevels("that was nothing")
            }
            // The detector forgets the leak by itself.
            CallCommand.AsSensitive -> Unit
            is CallCommand.Finish -> finish(command.finish)
            is CallCommand.Over -> handOver(command.how, command.parentId)
        }
    }

    private fun takeReply(replyId: Int, event: CallEvent) {
        if (event is CallEvent.Part) timing.firstPart(replyId)
        dispatch(if (event is CallEvent.Failed && event.error == null) event.copy(error = NO_ANSWER_TEXT) else event)
    }

    // The turn

    private fun takeTurn(turn: CallTurn) {
        val key = turn.key
        if (turn.final) finalKey = key
        timing.start(key, turn.pausedAt)
        val seconds = transcriber.takeSeconds()
        // Taken now: the call may end meanwhile and let go of the sound.
        val file = if (turn.missing) recordings.file(turn.segments) else null
        starting.then { start ->
            // Without a call the recording goes on, and has these words.
            val callId = start.getOrNull()?.callId ?: return@then
            val body = buildJsonObject {
                put("call_id", callId)
                put("key", key)
                put("text", turn.text)
                put("parent_id", turn.parentId)
                put("seconds", seconds)
                put("session", along.sessionId)
                turn.replaces?.let { put("replaces", it) }
                if (turn.silent) put("silent", true)
                if (turn.missing) put("recording", true)
                if (entry != null && turn.parentId == null) put("entry", entry)
                if (turn.final) put("final", true)
                if (turn.promised) put("promised", true)
                turn.after?.let { put("after", it) }
            }
            fun send() = server.sendTurn(
                body,
                onTrouble = { dispatch(CallEvent.Trouble(key)) },
                // Its words went with Stop's turn, or are the recording's now.
                isTaken = { isOver || (finalKey != null && finalKey != key) },
            ) { answer ->
                val entryId = answer.entryId
                if (turn.missing && !answer.refused && entryId != null) {
                    dispatch(CallEvent.Taken(key))
                    fromRecording(turn, callId, entryId, file) { turnAnswered(key, it) }
                } else {
                    turnAnswered(key, answer)
                }
            }
            // Loore's closing turn reads how far its last answer was heard. Words are sent at
            // once: the app may be closed.
            if (turn.final && turn.text.isEmpty()) time.within(STOPPED_WITHIN_MS, interrupting) { send() } else send()
        }
    }

    private fun turnAnswered(key: String, answer: CallTurnAnswer) {
        if (answer.refused) {
            val message = answer.message ?: if (answer.ends) null else NOT_SENT_TEXT
            dispatch(CallEvent.Refused(key, message, answer.ends, answer.entryId, answer.code))
        } else {
            timing.answered(key, answer.replyId)
            dispatch(
                CallEvent.Answered(
                    key, answer.entryId, answer.replyId, answer.text, answer.then, answer.closing, answer.aloud, answer.code,
                ),
            )
        }
    }

    /** The transcription broke down: the words come from the recording. */
    private fun fromRecording(turn: CallTurn, callId: String, entryId: Int, file: ByteArray?, done: (CallTurnAnswer) -> Unit) {
        fun take(heard: CallRecordingQueue.Heard) {
            if (heard.text != null) attached[entryId] = turn.segments
            if (heard.replyId != null) {
                done(CallTurnAnswer(entryId = entryId, replyId = heard.replyId, text = heard.text, then = heard.then))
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
        val file = if (attached[entryId] == segments) null else recordings.file(segments)
        val callId = callId
        saved[entryId] = when {
            attached[entryId] == segments -> CallLater(true)
            file == null || callId == null -> CallLater(false)
            else -> CallLater<Boolean>().also { queue.send(CallUpload(callId, entryId, file), it::set) }
        }
        recordings.forget(segments)
    }

    // The recording that runs along

    /** What it holds from before its piece [before] was said in [entryId], which is answered. */
    private class AnsweredPart(val before: Int, val entryId: Int?, val parentId: Int?) {
        var asking: CallLater<Boolean>? = null
    }

    /**
     * An entry was answered, and what comes now is the next one's. Once its own
     * recording is saved, the running one holds nothing of it any more. At an end with
     * nothing unanswered the server drops all of it.
     */
    private fun passed(command: CallCommand.Passed) {
        val part = AnsweredPart(if (command.clean) along.next() else sinceTurn, command.entryId, command.parentId)
        held = part
        val before = lettingGo
        val done = CallLater<Unit>()
        lettingGo = done
        (saved[command.entryId] ?: CallLater(false)).then { isSaved ->
            before.then {
                if (!isSaved || nothingLeft || isDropped) return@then done.set(Unit)
                letGo(part).then { isGone ->
                    if (isGone && held === part) held = null
                    done.set(Unit)
                }
            }
        }
    }

    private fun letGo(part: AnsweredPart): CallLater<Boolean> {
        part.asking?.let { return it }
        val callId = callId ?: return CallLater(false)
        val asking = CallLater<Boolean>()
        part.asking = asking
        along.answered(part.before)
        server.letGo(callId, along.sessionId, part.before, part.entryId, part.parentId) { isGone ->
            part.asking = null
            asking.set(isGone)
        }
        return asking
    }

    // The microphone

    private var isDrawn = false // the person's voice, on the line

    /** On the line, too, a key that is pressed while Loore speaks is no voice. */
    private fun drawVoice(on: Boolean, change: CallVoiceDetector.Change? = null) {
        if (on == isDrawn) return
        isDrawn = on
        wave.voice(on, if (change == null) 0.0 else (if (change.from > 0) change.from else change.since) + 40)
    }

    private fun noteLevels(what: String) {
        fun dB(x: Double?) = x?.roundToInt()?.toString() ?: "unknown"
        onNote?.invoke(
            "$what: sound ${dB(detector.loudest)}, room ${dB(detector.room)}, leak ${dB(detector.leak)}, " +
                "needed ${dB(detector.needed)} dB",
        )
    }

    /**
     * Whether Loore's voice comes from the phone's own loudspeaker, which leaks into the
     * microphone. At the beginning, and when the place changes.
     */
    fun leaks(on: Boolean) = detector.leaks(on)

    /**
     * What the microphone brought since the press on Record, before there was a recording
     * for the conversation to run along with.
     */
    fun begin(early: List<CallHeard>, isAnswered: Boolean) {
        // The server has not answered the start yet: what is said is kept until then.
        if (!isAnswered && !isOver) {
            isOffline = true
            dispatch(CallEvent.Offline(starting = true))
        }
        var last = early.firstOrNull()?.at ?: return
        // A voice may have begun a little before the first frame's time.
        engine.heard(since = last - GAP_MS)
        // With the clock of then: a short pause in a sentence stays a short one.
        for (heard in early) {
            if (heard.at - last > GAP_MS) nothingMoreHeard()
            last = heard.at
            replayed = last
            frame(heard.samples, ago = maxOf(0.0, time.now - last))
            engine.notSentYet()
        }
        // Stopped, muted or taken by another app before it was open.
        if (time.now - last > GAP_MS) nothingMoreHeard()
        replayed = null
        engine.notSentYet()
    }

    private fun nothingMoreHeard() {
        if (detector.voice) dispatch(CallEvent.Silence())
        quietMicrophone()
    }

    /** The conversation's sound brings nothing, and the recording goes on with the ordinary microphone. */
    fun soundGaveUp() = goOnAlone(CallAlone.LOST, atOnce = true)

    /** 20 ms of the microphone's sound ([CallVoice.FRAME] samples), heard [ago] ms ago. */
    fun frame(samples: ShortArray, ago: Double = 0.0) {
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
        wave.frame(samples, CallVoice.FRAME_MS, ago)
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
     * From the press on Stop nothing more is heard, and the recording ends; the last
     * words may still be on their way.
     */
    private fun stopHearing() {
        microphoneOff()
        if (isSilent) return
        isSilent = true
        onDeaf?.invoke()
    }

    private fun microphoneOff() {
        if (isDeaf) return
        isDeaf = true
        stopped = CallLater()
        along.stop { stopped.set(Unit) }
    }

    // The network

    fun networkLost() = transcriber.networkLost()
    fun networkBack() = transcriber.networkBack()
    fun networkChanged() = transcriber.networkChanged()

    // The end

    /** "Stop". */
    fun stop(atOnce: Boolean = false) = dispatch(CallEvent.Stop(atOnce))

    /**
     * The screen is gone, or the app was swiped away. What is unanswered stays in the
     * recording, which is offered. (The web's page tells the server once and waits for
     * nothing; behind the notification Android's app goes on, and does it as after any end.)
     */
    fun leave() = dispatch(CallEvent.Leave)

    /** Signed out: nothing can be sent any more, and nothing goes on. */
    fun drop() {
        if (isDropped) return
        isDropped = true
        isOver = true
        stopHearing()
        close()
        onSettled?.invoke()
    }

    /** The microphone stays open: the recording may go on. */
    private fun close() {
        ticking.cancel()
        quietMicrophone()
        transcriber.close()
        following.values.forEach { it.stop() }
        following.clear()
        player.close()
    }

    /** Stop was answered, or the recording goes on without the call. */
    private fun handOver(how: CallOver, parentId: Int?) {
        isOver = true
        noteLevels("the levels at the end")
        val node = engine.view().node
        close()
        fun over() {
            if (isDropped) return
            if (how != CallOver.Left) onOver(CallOutcome(how, node, parentId))
            onSettled?.invoke()
        }
        if (how !is CallOver.Recording) return over()
        // The recording finds only what was not answered. The own recording of the last
        // answered entry may still be on its way (it is sent on): its words are in the
        // thread, and would be there twice.
        val last = held?.let(::letGo) ?: lettingGo
        if (how.why == CallAlone.FINALIZE) time.within(LET_GO_WITHIN_MS, last) { over() } else over()
    }

    private fun finish(how: CallFinish) {
        isOver = true
        noteLevels("the levels at the end")
        val holdsWords = !how.text.isNullOrEmpty() || how.missing || how.unheard
        val seconds = transcriber.takeSeconds()
        val node = engine.view().node
        stopHearing()
        close()
        nothingLeft = !holdsWords
        fun over() {
            if (isDropped) return
            if (how.reason != CallEndReason.LEAVE) onOver(CallOutcome(CallOver.Ended(how.reason, how.message, how.code), node))
            starting.then { start ->
                val callId = start.getOrNull()?.callId
                if (callId == null) {
                    if (!holdsWords) along.discard() else along.left()
                    onSettled?.invoke()
                    return@then
                }
                sendEnd(
                    CallEnd(
                        callId = callId, key = "${callKey}end", text = how.text, parentId = how.parentId, seconds = seconds,
                        recording = how.missing, unheard = how.unheard, session = along.sessionId,
                    ),
                    holdsWords,
                )
            }
        }
        // The last sound of it goes out first: what the server does with it depends on
        // whether it has any.
        if (holdsWords) time.within(SAVED_WITHIN_MS, stopped) { over() } else over()
    }

    private fun sendEnd(end: CallEnd, holdsWords: Boolean, i: Int = 0) {
        if (isDropped) return
        server.endCall(end) { answer ->
            if (isDropped) return@endCall
            if (answer is CallAnswer.Failed && answer.failure.mayPass && i < END_RETRY_MS.size) {
                time.after(END_RETRY_MS[i]) { sendEnd(end, holdsWords, i + 1) }
                return@endCall
            }
            when {
                answer is CallAnswer.Ok -> if (answer.body.bool("recording") == true) along.left()
                // No call to end: what was recorded holds no word, or has all of them.
                holdsWords -> along.left()
                else -> along.discard()
            }
            onSettled?.invoke()
        }
    }

    companion object {
        // INTRODUCED HEURISTICS (the web's).
        const val GAP_MS = 500.0 // so long without a frame before it began: the microphone was off (only on the phones)
        const val TICK_FRAMES = 5 // a tick with every fifth frame: ten a second
        const val TICK_MS = 250.0 // and without frames (no microphone), from a timer
        val END_RETRY_MS = doubleArrayOf(1000.0, 3000.0, 8000.0, 20_000.0)

        /** So long the end waits for the recording's last sound to arrive. */
        const val SAVED_WITHIN_MS = 5000.0

        /** And a Stop with nothing unanswered for the answer that it has interrupted. */
        const val STOPPED_WITHIN_MS = 1000.0

        /** And for the answered part to be let go of. */
        const val LET_GO_WITHIN_MS = 2000.0

        const val NO_ANSWER_TEXT = "Loore couldn't answer. What you said is saved. Say something to try again."
        const val NOT_SENT_TEXT = "Loore can't be reached. What you said is kept and goes with your next words."
        const val NOT_UNDERSTOOD_TEXT = "Loore couldn't make out what you said. Say it once more."

        fun randomKey(): String {
            val bytes = ByteArray(9).also { SecureRandom().nextBytes(it) }
            return bytes.joinToString("") { "%02x".format(it) }
        }
    }
}
