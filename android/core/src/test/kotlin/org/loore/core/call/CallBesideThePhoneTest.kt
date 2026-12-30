package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.string
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.pow
import kotlin.math.sin
import kotlin.random.Random

/**
 * The live conversation beside the rest of the phone (the iPhone's `CallControllerTests`):
 * one that is still ending when the next one begins, a phone call, leaving, signing
 * out. The session, the rules and the transcription are the app's; the phone, the
 * recording and the network are pretended, and time passes when the test says so.
 */
class CallBesideThePhoneTest {
    private val time = SimulatedTime()

    /** The transcription: a sentence for every segment. */
    private inner class Socket(private val network: Network) : CallSocket {
        override var isOpen = false
        override var onMessage: ((String) -> Unit)? = null
        override var onClose: (() -> Unit)? = null

        init {
            time.after(100.0) {
                isOpen = true
                onMessage?.invoke("""{"type":"session.created"}""")
            }
        }

        override fun send(message: String) {
            val type = LooreJson.parseObject(message).string("type")
            if (type == "input_audio_buffer.append") network.sent += 1
            if (type != "input_audio_buffer.commit") return
            network.answered -= 1
            if (network.answered < 0) return
            if (isFirstWordKnown) isFirstWordKnown = false else network.items += 1
            val item = "item${network.items}"
            val text = network.sentences.removeFirstOrNull().orEmpty()
            onMessage?.invoke("""{"type":"input_audio_buffer.committed","item_id":"$item"}""")
            time.after(300.0) {
                onMessage?.invoke(
                    """{"type":"conversation.item.input_audio_transcription.completed","item_id":"$item","transcript":"$text"}""",
                )
            }
        }

        /** A word of the sound that still goes on. */
        fun understand(word: String) {
            network.items += 1
            isFirstWordKnown = true
            onMessage?.invoke(
                """{"type":"conversation.item.input_audio_transcription.delta","item_id":"item${network.items}","delta":"$word"}""",
            )
        }

        private var isFirstWordKnown = false
        override fun close() {
            isOpen = false
        }
    }

    /** Loore's voice, without a sound. */
    private class Player : CallVoicePlaying {
        override var onSounding: ((Int) -> Unit)? = null
        override var onHeard: ((Int, Int) -> Unit)? = null
        override var isSounding = false
        val done = ArrayList<String>()
        override fun load(replyId: Int, index: Int, url: String) = Unit
        override fun begin(replyId: Int) {
            isSounding = true
            onSounding?.invoke(replyId)
        }

        override fun quieter() {
            done += "quieter"
        }

        override fun hold() {
            done += "hold"
        }

        override fun louder() {
            done += "louder"
        }

        override fun silence() {
            isSounding = false
            done += "silence"
        }

        override fun position() = if (isSounding) CallPosition(0, 0.3) else null
        override fun latest(count: Int) = FloatArray(0)
        override fun close() = Unit
    }

    private inner class Network : CallController.Net {
        var isOnline = true
        val sentences = ArrayDeque(listOf(SAID))
        var items = 0
        var sent = 0 // frames of sound

        /** So many segments get their words; those after them never do. */
        var answered = Int.MAX_VALUE
        lateinit var socket: Socket
        private var nodes = 10

        /** What reached the server: path and words. */
        val arrived = ArrayList<Pair<String, String>>()

        /** Loore's answer is on its way in this stream. */
        var news: ((CallStreamNews) -> Unit)? = null

        override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) {
            time.after(if (path == CallPath.START) startTakes else if (path == CallPath.STOP) stopTakes else 100.0) {
                if (!isOnline) return@after done(CallAnswer.Failed(CallFailure(null)))
                if (refuses) return@after done(CallAnswer.Failed(CallFailure(403)))
                arrived += path to body.string("text").orEmpty()
                nodes += 2
                val isClosing = body.bool("final") == true && body.string("text").isNullOrEmpty()
                val answer = when {
                    isClosing -> """{"entry_id":null,"reply_id":${nodes + 1},"closing":true,"aloud":true}"""
                    path == CallPath.START -> """{"call_id":"c$nodes","transcription":{"value":"key","url":"ws://127.0.0.1/t"}}"""
                    path == CallPath.END -> """{"recording":true}"""
                    else -> """{"entry_id":$nodes,"reply_id":${nodes + 1},"value":"key","url":"ws://127.0.0.1/t"}"""
                }
                done(CallAnswer.Ok(LooreJson.parseObject(answer)))
            }
        }

        override fun upload(upload: CallUpload, done: (CallAnswer) -> Unit) {
            time.after(100.0) {
                done(if (isOnline) CallAnswer.Ok(JsonObject(emptyMap())) else CallAnswer.Failed(CallFailure(null)))
            }
        }

        override fun follow(replyId: Int, news: (CallStreamNews) -> Unit): CallStream {
            this.news = news
            return CallStream {}
        }

        override fun socket(url: String, secret: String): CallSocket = Socket(this).also { socket = it }
        override fun loadSound(url: String, done: (CallLoaded) -> Unit) = done(CallLoaded.Samples(FloatArray(48_000) { 0.1f }))
        override fun close() {
            isOnline = false
        }

        /** Loore had answered: with words or without, one turn more at Stop. */
        fun turns() = arrived.filter { it.first == CallPath.TURN }.map { it.second }
        fun timesArrived(words: String) = arrived.count { words in it.second }
        fun ends() = arrived.count { it.first == CallPath.END }
    }

    private val phone = CallControllerTest.Phone()
    private val networks = ArrayList<Network>()
    private var startTakes = 100.0
    private var stopTakes = 100.0

    /** With the app's own [PhoneCallSound] on these engines, instead of a pretended sound. */
    private var engines: ArrayList<PhoneCallSoundTest.Engine>? = null

    private inner class PhoneWithEngines : CallPhone by phone {
        override fun makeSound(): CallSound {
            val engines = engines ?: return phone.makeSound()
            return PhoneCallSound(time, onThread = { it() }) { PhoneCallSoundTest.Engine().also { engines += it } }
        }
    }

    private var isSentAll = false
    private val taken = ArrayList<Boolean>()

    /** The server refuses the conversation. */
    private var refuses = false
    private val outcomes = ArrayList<CallOutcome>()
    private var along = CallControllerTest.Along()
    private val ordinary = CallControllerTest.Microphone()
    private val call = CallController(
        time, PhoneWithEngines(), makeNetwork = { Network().also { networks += it } }, makeMicrophone = { ordinary },
    ).apply {
        onOver = { outcomes += it }
        onFinished = { isSentAll = true }
        onTaken = { taken += it }
    }
    private val live get() = call.state.value

    /** Record is pressed, and the recording has its session a moment later. */
    private fun record(node: Int? = null) {
        assertTrue(call.press(node))
        time.pass(50.0)
        along = CallControllerTest.Along()
        call.open(along, node, null)
    }

    private fun goLive(node: Int? = null) {
        record(node)
        time.pass(600.0)
        assertEquals(LiveState.Phase.LIVE, live.phase)
    }

    /** A made-up voice, or a quiet room, 20 ms at a time. */
    private fun hear(voice: Boolean, ms: Double) {
        repeat((ms / CallVoice.FRAME_MS).toInt()) { i ->
            phone.sound.onFrame!!(
                ShortArray(CallVoice.FRAME) { k ->
                    if (!voice) return@ShortArray (k % 19 - 9).toShort()
                    val t = (i * CallVoice.FRAME + k).toDouble() / CallVoice.RATE
                    val pitch = 140 + 15 * sin(2 * PI * 1.3 * t)
                    val wave = (1..8).sumOf { sin(2 * PI * pitch * it * t) / it }
                    (wave * 5000 * (0.35 + 0.65 * abs(sin(PI * 3 * t)))).coerceIn(-32_000.0, 32_000.0).toInt().toShort()
                },
            )
            time.pass(CallVoice.FRAME_MS)
        }
    }

    /** One sentence, and Loore's answer to it has begun. */
    private fun sayASentenceAndLetLooreSpeak() {
        hear(voice = true, 1500.0)
        hear(voice = false, 1500.0)
        val news = networks.last().news!!
        news(CallStreamNews.Event("text", """{"text":"You could tell her on Sunday."}"""))
        news(CallStreamNews.Event("part", """{"index":0,"url":"/a.mp3","text":"You could tell her on Sunday."}"""))
        time.pass(500.0)
    }

    /** The loudspeaker plays for so long. */
    private fun looreIsHeard(ms: Double) {
        repeat((ms / 20).toInt()) {
            phone.sound.mixer!!.render(FloatArray((CallMixer.RATE / 50).toInt()))
            time.pass(20.0)
        }
    }

    private fun assertClosed(how: CallOver, why: CallEndReason = CallEndReason.STOPPED) {
        assertTrue("$how", how is CallOver.Closing && how.aloud && how.entryId == null)
        assertEquals(why, (how as CallOver.Closing).why)
    }

    // The end, and the next one

    /** Without a pause of its own: the press on Stop sends what was said, and the usual reply comes. */
    @Test
    fun stopIsAnsweredAsAfterARecording() {
        goLive(node = 7)
        hear(voice = true, 1500.0)
        assertTrue(call.stop())
        assertEquals("the microphone is off at once", "stopped", phone.sound.state)
        assertEquals(LiveState.Phase.STOPPING, live.phase)
        time.pass(5000.0)
        val how = outcomes.single().how as CallOver.Answered
        assertEquals(how.entryId, how.replyId - 1)
        assertEquals(1, networks[0].timesArrived(SAID))
        assertEquals("nothing is offered", listOf("stop"), along.told)
        assertEquals(LiveState.Phase.OFF, live.phase)
    }

    /**
     * Stop just as Loore begins to speak: the person was still waiting for it. The microphone
     * goes off, the answer is heard to its end, and then Loore closes the conversation.
     */
    @Test
    fun stopAsLooreBeginsToSpeak() {
        goLive(node = 7)
        sayASentenceAndLetLooreSpeak()
        looreIsHeard(300.0)
        assertTrue(call.stop())
        assertTrue("the microphone is off", phone.sound.isMuted)
        assertNull("nobody listens any more", phone.sound.onFrame)
        assertEquals("the recording ends", listOf("stop"), along.told)
        assertEquals("and Loore's voice goes on", "on", phone.sound.state)
        assertTrue(phone.isOpen)
        assertTrue(live.isLast)
        assertTrue(call.isSayingLast)
        assertEquals(CallPicture.State.SPEAKING, live.picture?.state)
        // A double tap changes nothing.
        looreIsHeard(200.0)
        assertTrue(call.stop())
        assertTrue(call.isSayingLast)

        looreIsHeard(700.0)
        assertTrue(outcomes.isEmpty())
        networks[0].news!!(CallStreamNews.Event("done", """{"text":"You could tell her on Sunday.","speech":true}"""))
        looreIsHeard(1000.0)
        time.pass(5000.0)
        assertClosed(outcomes.single().how)
        assertEquals("nothing is answered twice", listOf(SAID, ""), networks[0].turns())
        assertEquals("nothing of it was cut off", 0, networks[0].arrived.count { it.first == CallPath.STOP })
        assertEquals("Stop's turn is the end", 0, networks[0].ends())
        assertEquals("the recording ended once", 1, along.told.count { it == "stop" })
        assertEquals("stopped", phone.sound.state)
        assertFalse(phone.isOpen)
        assertFalse(call.isSayingLast)
        assertFalse(call.isFinishing)
    }

    /** Pressed once more: Loore is silent. */
    @Test
    fun stopOnceMoreWhileItIsSaid() {
        goLive(node = 7)
        sayASentenceAndLetLooreSpeak()
        looreIsHeard(200.0)
        call.stop()
        looreIsHeard(700.0)
        time.pass(400.0)
        assertTrue(call.isSayingLast)
        assertTrue(call.stop())
        assertEquals("stopped", phone.sound.state)
        time.pass(5000.0)
        assertClosed(outcomes.single().how)
        assertEquals("the server knows where", 1, networks[0].arrived.count { it.first == CallPath.STOP })
    }

    /** Stop while a phone call has the sound: nothing waits for the end of that call. */
    @Test
    fun stopDuringAPhoneCall() {
        for (isHeard in listOf(false, true)) {
            goLive(node = 7)
            sayASentenceAndLetLooreSpeak()
            if (isHeard) looreIsHeard(200.0)
            phone.onTaken!!(true)
            time.pass(300.0)
            assertTrue(call.stop())
            assertFalse(call.isSayingLast)
            assertEquals("stopped", phone.sound.state)
            time.pass(5000.0)
            assertClosed(outcomes.last().how)
            assertFalse(phone.isOpen)
        }
        assertEquals(2, outcomes.size)
    }

    /** A phone call during it: it waits, and goes on without the microphone. */
    @Test
    fun aPhoneCallWhileTheLastAnswerIsSaid() {
        goLive(node = 7)
        sayASentenceAndLetLooreSpeak()
        looreIsHeard(200.0)
        call.stop()
        phone.onTaken!!(true)
        time.pass(20_000.0)
        assertNotNull(live.held)
        assertTrue(call.isSayingLast)
        phone.onTaken!!(false)
        time.pass(1000.0)
        assertNull(live.held)
        assertEquals("on", phone.sound.state)
        assertTrue("the microphone stays off", phone.sound.isMuted)
        assertNull(phone.sound.onFrame)
        networks[0].news!!(CallStreamNews.Event("done", """{"text":"You could tell her on Sunday.","speech":true}"""))
        looreIsHeard(2000.0) // the answer is as long
        time.pass(5000.0)
        assertClosed(outcomes.single().how)
        assertFalse(phone.isOpen)
    }

    /** Loore is speaking: its voice stops, and it closes the conversation. */
    @Test
    fun stopWhileLooreSpeaks() {
        goLive(node = 7)
        sayASentenceAndLetLooreSpeak()
        looreIsHeard(900.0)
        time.pass(200.0)
        stopTakes = 600.0
        assertEquals(CallPicture.State.SPEAKING, live.picture?.state)
        assertTrue(call.stop())
        assertEquals("stopped", phone.sound.state)
        time.pass(10_000.0)
        assertClosed(outcomes.single().how)
        assertTrue("the screen may know before", call.hasAnswered)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertEquals("nothing is answered twice", listOf(SAID, ""), networks[0].turns())
        val stop = networks[0].arrived.indexOfFirst { it.first == CallPath.STOP }
        assertTrue("Loore is told first how far it was heard", stop in 0 until networks[0].arrived.indexOfLast { it.first == CallPath.TURN })
        assertEquals(0, networks[0].ends())
        assertFalse(call.isFinishing)
        assertTrue(isSentAll)
    }

    /** All was answered, and the line is gone: nobody waits for Loore's last turn. */
    @Test
    fun stopAfterAnAnswerWithoutAConnection() {
        goLive(node = 7)
        sayASentenceAndLetLooreSpeak()
        looreIsHeard(1500.0)
        networks[0].isOnline = false
        assertTrue(call.stop())
        time.pass(1500.0)
        assertTrue(outcomes.isEmpty())
        time.pass(1000.0)
        assertEquals(CallOver.Ended(CallEndReason.STOPPED), outcomes.single().how)
        assertFalse(phone.isOpen)
        assertEquals(1, outcomes.size)
    }

    /** Stop while the connection is gone: the recording has it all, and is finalized. */
    @Test
    fun stopWithoutAConnection() {
        goLive(node = 7)
        networks[0].isOnline = false
        hear(voice = true, 1500.0)
        call.stop()
        time.pass(60_000.0)
        val outcome = outcomes.single()
        assertEquals(CallOver.Recording(CallAlone.FINALIZE), outcome.how)
        assertEquals(7, outcome.parentId)
        assertFalse(phone.isOpen)
    }

    /**
     * It was left while its end could not be sent. When that goes out, the next
     * recording is already on, and hears nothing of it.
     */
    @Test
    fun whatAnOldConversationStillSaysDoesNotTouchTheNextOne() {
        goLive()
        val first = networks[0]
        val left = along
        first.isOnline = false
        hear(voice = true, 1500.0)
        call.reset()
        time.pass(1000.0)

        goLive(node = 7)
        val second = phone.sound
        assertTrue("the first one is still sending", call.isFinishing)
        first.isOnline = true
        time.pass(30_000.0)
        assertEquals(1, first.ends())
        assertEquals("its recording can be offered", "left", left.told.last())
        assertFalse(call.isFinishing)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals("on", second.state)
        assertTrue(phone.isOpen)
        assertTrue(outcomes.isEmpty())
        assertTrue(along.told.isEmpty())
    }

    /** The page goes while the connection is gone: the server hears of it later. */
    @Test
    fun leavingWithoutAConnectionLosesNothing() {
        for (isTurnOnItsWay in listOf(false, true)) {
            goLive(node = 7)
            val network = networks.last()
            network.isOnline = false
            hear(voice = true, 1500.0)
            if (isTurnOnItsWay) hear(voice = false, 1500.0)
            isSentAll = false
            call.reset()
            assertEquals("the microphone is off at once", "stopped", phone.sound.state)
            time.pass(8000.0)
            assertTrue("the app stays awake", call.isFinishing)
            assertFalse(isSentAll)
            network.isOnline = true
            time.pass(60_000.0)
            assertEquals("a turn on its way: $isTurnOnItsWay", 1, network.ends())
            assertEquals("left", along.told.last())
            assertFalse(call.isFinishing)
            assertTrue(isSentAll)
        }
    }

    // While the server still opens the recording

    private fun open(node: Int?) {
        along = CallControllerTest.Along()
        call.open(along, node, null)
    }

    /** It takes four seconds. What was said meanwhile is answered, and the pause after it counts. */
    @Test
    fun aSlowServerCostsNoWord() {
        assertTrue(call.press(7))
        hear(voice = true, 1500.0)
        hear(voice = false, 2500.0)
        assertEquals(0, networks[0].sent)
        open(7)
        time.pass(700.0)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertTrue(networks[0].sent > 0)
        hear(voice = false, 600.0)
        assertEquals("the pause was long enough already", 1, networks[0].timesArrived(SAID))
    }

    /** It takes long, and most of that is silence: the words are not late, they were not sent yet. */
    @Test
    fun aLongSilenceBeforeItWasOpen() {
        assertTrue(call.press(7))
        hear(voice = true, 1500.0)
        hear(voice = false, 6000.0)
        open(7)
        time.pass(700.0)
        hear(voice = false, 2000.0)
        assertEquals(listOf(SAID), networks[0].arrived.filter { it.first == CallPath.TURN }.map { it.second })
    }

    /** The sound from before is cut into the same segments as if it had come live: not at every short pause. */
    @Test
    fun aShortPauseBeforeItWasOpenIsNoEndOfASentence() {
        fun speak() {
            for (pause in listOf(240.0, 240.0, 700.0, 240.0, 1500.0)) {
                hear(voice = true, 500.0)
                hear(voice = false, pause)
            }
        }
        goLive(node = 7)
        speak()
        time.pass(1000.0)
        val live = networks.last().items
        call.reset()
        time.pass(1000.0)

        assertTrue(call.press(7))
        speak()
        open(7)
        time.pass(1000.0)
        assertTrue(live > 0)
        assertEquals(live, networks.last().items)
    }

    /** Some of the words from before it was open never came back: Stop notices, and the recording answers. */
    @Test
    fun wordsFromBeforeItWasOpenAreMissedAtStop() {
        assertTrue(call.press(7))
        hear(voice = true, 1500.0)
        hear(voice = false, 1000.0)
        hear(voice = true, 1500.0)
        networks[0].answered = 1
        open(7)
        hear(voice = false, 300.0)
        assertTrue(call.stop())
        time.pass(5000.0)
        assertEquals(CallOver.Recording(CallAlone.FINALIZE), outcomes.single().how)
    }

    /**
     * The transcription falls silent while it catches up: the second sentence's sound begins
     * with the first once more, and only that comes. The turn says that words are missing.
     */
    @Test
    fun aTranscriptionThatFallsSilentWhileItCatchesUp() {
        var now = 10_000.0
        val turns = ArrayList<CallTurn>()
        val engine = CallEngine(clock = { now })
        fun tell(event: CallEvent) {
            turns += engine.handle(event).filterIsInstance<CallCommand.Turn>().map { it.turn }
        }
        fun wait(ms: Int) = repeat(ms / 100) {
            now += 100
            tell(CallEvent.Tick())
        }
        engine.heard(since = now - 500)
        repeat(2) {
            tell(CallEvent.Sound())
            wait(1500)
            tell(CallEvent.Silence())
            wait(700)
            engine.notSentYet()
        }
        assertTrue(turns.isEmpty())
        tell(CallEvent.Words(1, "I called my sister.", final = true))
        tell(CallEvent.Words(2, "I called my sister."))
        wait(4000)
        assertEquals(listOf(1, 2), turns.first().segments)
        assertTrue(turns.first().missing)
    }

    /** Stop meanwhile: the microphone goes off at once, and what was said gets its answer. */
    @Test
    fun stopBeforeTheRecordingIsOpen() {
        assertTrue(call.press(7))
        hear(voice = true, 1500.0)
        call.stopEarly()
        assertTrue(phone.sound.isMuted)
        time.pass(3000.0)
        open(7)
        assertTrue(call.stop())
        assertEquals("stopped", phone.sound.state)
        time.pass(5000.0)
        assertTrue("${outcomes.single().how}", outcomes.single().how is CallOver.Answered)
        assertEquals(1, networks[0].timesArrived(SAID))
    }

    // The conversation's sound brings nothing

    /** Within seconds the recording has the ordinary microphone, and no error is said. */
    @Test
    fun aDeadMicrophoneAndTheOrdinaryOneTakesOver() {
        val engines = ArrayList<PhoneCallSoundTest.Engine>().also { engines = it }
        record(node = 7)
        time.pass(PhoneCallSound.GIVE_UP_AFTER_MS + 2 * PhoneCallSound.LOOK_EVERY_MS)
        assertEquals("on", ordinary.state)
        assertEquals(CallOver.Recording(CallAlone.LOST), outcomes.single().how)
        assertEquals(7, outcomes.single().parentId)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertFalse(phone.isOpen)
        assertFalse(engines.any { it.isRunning })
        assertFalse("Stop is the recording's", call.stop())
        call.reset()
        assertEquals("stopped", ordinary.state)
    }

    /** There is no conversation, and its sound is dead: nobody is told that another app has the microphone. */
    @Test
    fun aRefusedStartAndADeadMicrophone() {
        val engines = ArrayList<PhoneCallSoundTest.Engine>().also { engines = it }
        refuses = true
        record(node = 7)
        time.pass(3000.0)
        assertEquals(CallOver.Recording(CallAlone.REFUSED), outcomes.single().how)
        assertTrue("it is opened anew", engines.size > 1)
        assertTrue("$taken", taken.isEmpty())
        time.pass(4000.0)
        assertEquals("on", ordinary.state)
        assertTrue("$taken", taken.isEmpty())
        call.reset()

        // Another app that has it is said, also when it was gone before.
        record(node = 7)
        time.pass(3000.0)
        engines.last().silenced!!(true)
        assertEquals(listOf(true), taken)
    }

    // The server takes long to answer the start

    /** "Starting" stays, what is said is kept as one piece, and the conversation has it all when the answer comes. */
    @Test
    fun aSlowStartCatchesUp() {
        startTakes = 12_000.0
        record(node = 7)
        hear(voice = true, 1500.0)
        hear(voice = false, 1500.0)
        hear(voice = true, 2000.0)
        hear(voice = false, 5000.0)
        assertEquals(LiveState.Phase.STARTING, live.phase)
        assertEquals("nothing says that a connection is lost", CallPicture.State.LISTENING, live.picture?.state)
        assertTrue(outcomes.isEmpty())
        assertEquals("nothing is sent before", 0, networks[0].sent)
        hear(voice = false, 3000.0)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals(1, networks[0].timesArrived(SAID))
        assertEquals("in one piece", 1, networks[0].items)
        assertTrue(outcomes.isEmpty())
    }

    /** Stop while it still starts: the recording has it all. */
    @Test
    fun stopDuringASlowStart() {
        startTakes = 12_000.0
        record(node = 7)
        hear(voice = true, 1500.0)
        assertTrue(call.stop())
        assertEquals("stopped", phone.sound.state)
        time.pass(5000.0)
        assertEquals(CallOver.Recording(CallAlone.FINALIZE), outcomes.single().how)
        time.pass(20_000.0)
        assertEquals("the late answer changes nothing", 1, outcomes.size)
        assertEquals(LiveState.Phase.OFF, live.phase)
    }

    // While it starts

    /** Another app has the microphone, or Android's own switch is off, before the server has answered. */
    @Test
    fun aMicrophoneThatIsSilentFromTheStart() {
        val engines = ArrayList<PhoneCallSoundTest.Engine>().also { engines = it }
        startTakes = 1000.0
        record()
        engines.last().silenced!!(true)
        time.pass(1000.0)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals(CallPicture.State.NO_MICROPHONE, live.picture?.state)
        repeat(100) {
            engines.last().hear()
            time.pass(CallVoice.FRAME_MS)
        }
        assertEquals("the silence changes nothing", CallPicture.State.NO_MICROPHONE, live.picture?.state)
        engines.last().silenced!!(false)
        engines.last().hear()
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
    }

    /** It brings nothing at all, and the server takes longer than that is waited for. */
    @Test
    fun aDeadMicrophoneAndASlowServer() {
        val engines = ArrayList<PhoneCallSoundTest.Engine>().also { engines = it }
        startTakes = 3000.0
        record()
        time.pass(3200.0)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals(CallPicture.State.NO_MICROPHONE, live.picture?.state)
        engines.last().hear()
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
    }

    /** The conversation never began: Stop is the recording's, as without it. */
    @Test
    fun stopWhileItStarts() {
        startTakes = 20_000.0
        record(node = 7)
        time.pass(1000.0)
        assertEquals(LiveState.Phase.STARTING, live.phase)
        assertTrue(call.stop())
        assertEquals("stopped", phone.sound.state)
        assertFalse(phone.isOpen)
        time.pass(30_000.0)
        assertEquals(CallOver.Recording(CallAlone.FINALIZE), outcomes.single().how)
        assertTrue("the turn ends the recording", along.told.isEmpty())
        assertFalse(call.isFinishing)
    }

    @Test
    fun muteWhileItStarts() {
        startTakes = 3000.0
        record()
        time.pass(1000.0)
        call.mute(true)
        assertTrue(phone.sound.isMuted)
        time.pass(3000.0)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals(CallPicture.State.MUTED, live.picture?.state)
        call.mute(false)
        assertFalse(phone.sound.isMuted)
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
    }

    @Test
    fun afterSigningOutNothingStays() {
        goLive()
        sayASentenceAndLetLooreSpeak()
        assertNotNull(live.picture)
        call.signedOut()
        assertNull(live.picture)
        assertEquals("stopped", phone.sound.state)
        assertTrue(outcomes.isEmpty())
    }

    /** Nor of one that was left and is still trying. */
    @Test
    fun afterSigningOutOneThatWasLeftTriesNoLonger() {
        goLive()
        networks[0].isOnline = false
        hear(voice = true, 1500.0)
        call.reset()
        time.pass(4000.0)
        call.signedOut()
        networks[0].isOnline = true
        time.pass(60_000.0)
        assertFalse(call.isFinishing)
        assertEquals(0, networks[0].ends())
    }

    // A phone call in the middle

    /** The person talks on the phone for an hour. */
    @Test
    fun oneThatWaitsForThreeMinutesEndsAlsoWhenLooreWasSpeaking() {
        goLive()
        sayASentenceAndLetLooreSpeak()
        assertEquals(CallPicture.State.SPEAKING, live.picture?.state)
        phone.onTaken!!(true)
        time.pass(170_000.0)
        assertNotNull(live.held)
        time.pass(15_000.0)
        assertClosed(outcomes.single().how, why = CallEndReason.QUIET)
        assertFalse(phone.isOpen)
        assertFalse(call.goOn())
    }

    @Test
    fun aShortPhoneCallAndItGoesOn() {
        goLive()
        sayASentenceAndLetLooreSpeak()
        phone.onTaken!!(true)
        time.pass(100_000.0)
        assertTrue(call.goOn())
        assertEquals("on", phone.sound.state)
        // The next one is counted from its own beginning.
        phone.onTaken!!(true)
        time.pass(100_000.0)
        assertNotNull(live.held)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertTrue(call.goOn())
    }

    // Over Loore's voice

    /**
     * The web's test of the same: what comes back of Loore's voice from a loudspeaker is as
     * loud as this. Where nothing leaks it is somebody. It is sent for its words all the same.
     */
    @Test
    fun aSoundAsLoudAsTheLeakDoesNotMakeLooreQuieter() {
        for ((leaks, times) in listOf(true to 0, false to 1)) {
            val network = Network()
            val player = Player()
            val session = CallSession(
                time, network, CallServer(network, time), CallControllerTest.Along(), CallRecordingQueue(network, time), player,
                CallTiming(time) { _, _ -> }, CallLater(Result.success(CallStart("c", CallSecret("key", "ws://127.0.0.1/t", null)))),
                onView = {}, onOver = {},
            )
            session.leaks(leaks)
            fun hear(ms: Double, loud: Double) = repeat((ms / CallVoice.FRAME_MS).toInt()) { i ->
                // Speech is not even: a steady sound is taken for a machine.
                val size = loud * (0.5 + 0.5 * abs(sin(i * CallVoice.FRAME_MS / 90)))
                session.frame(
                    ShortArray(CallVoice.FRAME) { k ->
                        val t = (i * CallVoice.FRAME + k).toDouble() / CallVoice.RATE
                        ((1..8).sumOf { sin(2 * PI * 140 * it * t) / it } * size).toInt().toShort()
                    },
                )
                time.pass(CallVoice.FRAME_MS)
            }
            hear(1000.0, 3.0)
            hear(1500.0, 5000.0)
            hear(1500.0, 3.0)
            val news = network.news!!
            news(CallStreamNews.Event("text", """{"text":"You could tell her on Sunday."}"""))
            news(CallStreamNews.Event("part", """{"index":0,"url":"/a.mp3","seconds":9,"text":"You could tell her on Sunday."}"""))
            hear(1000.0, 3.0)
            assertTrue(player.isSounding)
            val before = network.sent
            hear(600.0, 400.0)
            assertEquals("leaks: $leaks", times, player.done.count { it == "quieter" })
            assertTrue("it is sent", (network.sent - before) * CallVoice.FRAME_MS >= 600)
            session.drop()
        }
    }

    /**
     * The web's test of the same: all of a whisper is sent, but Loore goes on at its
     * level until there is a word, and that stops it.
     */
    @Test
    fun aWhisperOverLooreStopsItByItsFirstWordOnly() {
        val network = Network()
        val player = Player()
        val session = CallSession(
            time, network, CallServer(network, time), CallControllerTest.Along(), CallRecordingQueue(network, time), player,
            CallTiming(time) { _, _ -> }, CallLater(Result.success(CallStart("c", CallSecret("key", "ws://127.0.0.1/t", null)))),
            onView = {}, onOver = {},
        )
        val random = Random(4)
        fun hear(ms: Double, size: (Double) -> Double) {
            val count = (ms / CallVoice.FRAME_MS).toInt()
            repeat(count) { i ->
                val loud = 9 + 6000 * size(i.toDouble() / count)
                session.frame(ShortArray(CallVoice.FRAME) { random.nextDouble(-loud, loud).toInt().toShort() })
                time.pass(CallVoice.FRAME_MS)
            }
        }
        val quiet = { _: Double -> 0.0 }
        fun syllables(count: Int) = { t: Double -> 0.12 + 0.88 * sin(PI * count * t).pow(2) }
        hear(500.0, quiet)
        hear(1500.0, syllables(6)) // a whisper is known while Loore is silent, too
        hear(1500.0, quiet)
        val news = network.news!!
        news(CallStreamNews.Event("text", """{"text":"You could tell her on Sunday."}"""))
        news(CallStreamNews.Event("part", """{"index":0,"url":"/a.mp3","seconds":9,"text":"You could tell her on Sunday."}"""))
        hear(1000.0, quiet)
        assertTrue(player.isSounding)

        val before = network.sent
        hear(620.0, syllables(3))
        hear(420.0, quiet)
        hear(1500.0, syllables(6))
        hear(100.0, quiet)
        assertTrue("from its first sound", (network.sent - before) * CallVoice.FRAME_MS > 2500)
        assertEquals(emptyList<String>(), player.done)
        assertEquals(0, network.arrived.count { it.first == CallPath.STOP })
        network.socket.understand("Wait")
        assertEquals(listOf("silence"), player.done)
        time.pass(500.0)
        assertEquals(1, network.arrived.count { it.first == CallPath.STOP })
        session.drop()
    }

    private companion object {
        const val SAID = "I called my sister this morning."
    }
}
