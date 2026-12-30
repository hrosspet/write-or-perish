package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.audio.PcmSource
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.string

/** What the app does around the live conversation of a recording: the press, phone calls, headsets, the end. */
class CallControllerTest {
    private val time = SimulatedTime()

    internal class Sound : CallSound {
        override var onFrame: ((ShortArray) -> Unit)? = null
        override var onSound: ((ShortArray) -> Unit)? = null
        override var onLost: (() -> Unit)? = null
        override var onBack: (() -> Unit)? = null
        var state = "made"
        var isMuted = false
        override val isLost: Boolean get() = state == "held"
        override var onGaveUp: (() -> Unit)? = null
        override var hasWorked = true

        /** 20 ms of the microphone, as both of its listeners get it. */
        fun hear(value: Int) {
            val samples = ShortArray(CallVoice.FRAME) { value.toShort() }
            onSound?.invoke(samples)
            onFrame?.invoke(samples)
        }
        var mixer: CallMixer? = null
        override fun start(mixer: CallMixer) {
            this.mixer = mixer
            state = "on"
        }

        override fun mute(on: Boolean) {
            isMuted = on
        }

        override fun hold() {
            state = "held"
            onLost?.invoke()
        }

        override fun goOn() {
            state = "on"
            onBack?.invoke()
        }

        override fun stop(then: () -> Unit) {
            state = "stopped"
            then()
        }
    }

    /** An ordinary recording's microphone. */
    internal class Microphone : PcmSource {
        override var onBuffer: ((ShortArray, Int) -> Unit)? = null
        override var onEnd: (() -> Unit)? = null
        override var onFailure: ((String) -> Unit)? = null
        var state = "made"
        var fails = false
        override fun start() {
            check(!fails) { "no input" }
            state = "on"
        }

        override fun pause() {
            state = "paused"
        }

        override fun resume() {
            state = "on"
        }

        override fun stop() {
            state = "stopped"
        }

        /** 20 ms at 48 kHz. */
        fun hear(value: Int) = onBuffer!!(ShortArray(960) { value.toShort() }, 960)
    }

    /** The recording that runs along, and what it is told. */
    internal class Along : CallAlong {
        override val sessionId = "s1"
        val told = ArrayList<String>()
        private var pieces = 0
        override fun next(): CallCut {
            pieces += 1
            return CallCut(pieces)
        }

        override fun answered(cut: CallCut) {
            told += "answered before ${cut.next}"
        }

        override fun stop(saved: () -> Unit) {
            told += "stop"
            saved()
        }

        override fun left() {
            told += "left"
        }

        override fun discard() {
            told += "discard"
        }
    }

    internal class Phone : CallPhone {
        var isOpen = false
        var isTaken = false
        override fun open() {
            check(!isTaken)
            isOpen = true
        }

        override fun takeBack() = check(!isTaken)
        override fun close() {
            isOpen = false
        }

        var sound = Sound()
        override fun makeSound(): CallSound = Sound().also { sound = it }
        override var place = CallPlace.SPEAKER
        override var places = listOf(CallPlace.PHONE, CallPlace.SPEAKER)
        override fun choose(place: CallPlace) {
            this.place = place
        }

        override var onTaken: ((Boolean) -> Unit)? = null
        override var onPlaces: ((Boolean) -> Unit)? = null
        override var onNetwork: ((String?) -> Unit)? = null
    }

    private class Socket : CallSocket {
        override var isOpen = true
        override var onMessage: ((String) -> Unit)? = null
        override var onClose: (() -> Unit)? = null
        override fun send(message: String) = Unit
        override fun close() {
            isOpen = false
        }
    }

    private class Net(private val time: CallTime) : CallController.Net {
        class Asked(val path: String, val body: JsonObject, val done: (CallAnswer) -> Unit)

        val asked = ArrayList<Asked>()
        val sockets = ArrayList<Socket>()

        /** What the connections to the transcription were opened with. */
        val secrets = ArrayList<String>()
        override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) {
            asked += Asked(path, body, done)
        }

        override fun upload(upload: CallUpload, done: (CallAnswer) -> Unit) = done(CallAnswer.Ok(JsonObject(emptyMap())))
        override fun follow(replyId: Int, news: (CallStreamNews) -> Unit) = CallStream {}
        override fun socket(url: String, secret: String): CallSocket = Socket().also { socket ->
            sockets += socket
            secrets += secret
            time.after(10.0) { socket.onMessage?.invoke("""{"type":"session.created"}""") }
        }

        override fun loadSound(url: String, done: (CallLoaded) -> Unit) = done(CallLoaded.Samples(FloatArray(2400)))
        var isClosed = false
        override fun close() {
            isClosed = true
        }

        fun answer(path: String, body: String) = take(path).done(CallAnswer.Ok(LooreJson.parseObject(body)))
        fun refuse(path: String, status: Int?, body: String = "{}") =
            take(path).done(CallAnswer.Failed(CallFailure(status, LooreJson.parseObject(body))))

        private fun take(path: String): Asked = asked.first { it.path == path }.also { asked -= it }
    }

    private val phone = Phone()
    private var net = Net(time)
    private val said = ArrayList<String>()
    private val outcomes = ArrayList<CallOutcome>()
    private var along = Along()
    private var ordinary = Microphone()
    private val notes = ArrayList<String>()
    private val call = CallController(
        time, phone, makeNetwork = { Net(time).also { net = it } }, makeMicrophone = { ordinary }, note = { notes += it },
    ).apply {
        willStart = { said += "other sound stops" }
        onFinished = { said += "all is sent" }
        onOver = { outcomes += it }
        onTaken = { said += if (it) "taken" else "free" }
        onHeadsetLost = { said += "headset lost" }
    }
    private val live get() = call.state.value

    private val started = """{"call_id":"c1","transcription":{"value":"key","url":"ws://127.0.0.1/t"}}"""

    /** Record is pressed, and it records; the server has not answered yet. */
    private fun record() {
        assertTrue(call.press(7))
        along = Along()
        call.open(along, 7, null)
    }

    private fun goLive() {
        record()
        net.answer(CallPath.START, started)
        assertEquals(LiveState.Phase.LIVE, live.phase)
    }

    /** The recording goes on without the conversation. */
    private fun goOnAlone() {
        record()
        net.refuse(CallPath.START, 403, """{"code":"live_call_off"}""")
        assertEquals(CallOver.Recording(CallAlone.REFUSED), outcomes.single().how)
        assertEquals(LiveState.Phase.OFF, live.phase)
        said.clear()
    }

    // The press

    @Test
    fun aPressTakesTheMicrophoneAndAsksTheServerAtOnce() {
        assertTrue(call.press(7))
        assertEquals(listOf("other sound stops"), said)
        assertTrue(phone.isOpen)
        assertEquals("on", phone.sound.state)
        assertEquals("before the recording has its session", 7, net.asked.single().body.int("node_id"))
        assertEquals(LiveState.Phase.STARTING, live.phase)
        assertTrue(call.hasMicrophone)
        net.answer(CallPath.START, started)
        assertTrue("nothing is said about it before it records", outcomes.isEmpty())
        call.open(along, 7, null)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
        assertNotNull(call.wave)
        assertEquals(1, net.sockets.size)
    }

    @Test
    fun withoutThePhonesSoundThereIsOnlyTheRecording() {
        phone.isTaken = true
        assertFalse(call.press(7))
        assertFalse(call.hasMicrophone)
        assertNull(call.microphone())
        assertFalse(phone.isOpen)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertTrue("no paid key for it", net.asked.isEmpty())
        assertFalse("Stop is the recording's", call.stop())
    }

    /** The recording has the same sound, from the press on, twice as many samples a second. */
    @Test
    fun theRecordingHearsWhatTheConversationHears() {
        assertTrue(call.press(null))
        val heard = ArrayList<Short>()
        val microphone = call.microphone()!!
        microphone.onBuffer = { samples, count -> heard += samples.take(count) }
        microphone.start()
        phone.sound.onSound!!(shortArrayOf(100, 200))
        phone.sound.onSound!!(shortArrayOf(400))
        assertEquals("nothing jumps between two frames", listOf<Short>(50, 100, 150, 200, 300, 400), heard)
        microphone.stop()
        assertNull(phone.sound.onSound)
    }

    // Between the press on Record and the server's answer

    /** What the recorder gets, by the loudness of each piece. */
    private fun heardBy(microphone: PcmSource): List<Int> {
        val heard = ArrayList<Int>()
        microphone.onBuffer = { samples, count -> heard += samples[count - 1].toInt() }
        return heard
    }

    @Test
    fun whatIsSaidBeforeTheRecordingIsOpenComesFirstAndInItsOrder() {
        assertTrue(call.press(7))
        (1..200).forEach { phone.sound.hear(it) } // 4 s
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        // Some more comes while the recorder takes what was kept.
        val take = microphone.onBuffer!!
        microphone.onBuffer = { samples, count ->
            if (heard.size == 100) phone.sound.onSound!!(ShortArray(CallVoice.FRAME) { 201 })
            take(samples, count)
        }
        microphone.start()
        assertEquals((1..201).toList(), heard)
        phone.sound.hear(202)
        assertEquals(202, heard.last())
    }

    @Test
    fun theKeptSoundHasALimit() {
        assertTrue(call.press(7))
        val most = (CallMicrophone.LONGEST_KEPT_MS / CallVoice.FRAME_MS).toInt()
        repeat(most + 100) { phone.sound.hear(it) }
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        microphone.start()
        assertEquals("the beginning stays", (0 until most).toList(), heard)
        phone.sound.hear(9999)
        assertEquals("and it goes on from here", 9999, heard.last())
    }

    /** The server never opens it: the microphone goes off, and nothing of it is kept for the next one. */
    @Test
    fun aRecordingThatNeverOpensLeavesNothing() {
        assertTrue(call.press(7))
        repeat(200) { phone.sound.hear(500) }
        call.reset()
        assertEquals("stopped", phone.sound.state)
        assertFalse(phone.isOpen)
        assertNull(call.microphone())

        assertTrue(call.press(7))
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        microphone.start()
        assertTrue(heard.isEmpty())
    }

    @Test
    fun stopBeforeTheRecordingIsOpenTurnsTheMicrophoneOff() {
        assertTrue(call.press(7))
        phone.sound.hear(1)
        call.stopEarly()
        assertTrue("off", phone.sound.isMuted)
        assertFalse("nobody pressed Mute", live.isMuted)
        phone.sound.hear(2)
        call.appBecameActive()
        assertTrue("it stays off", phone.sound.isMuted)
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        microphone.start()
        assertEquals(listOf(1), heard)
    }

    /** Voice is left before the server has opened the recording. */
    @Test
    fun whatWasHeardIsHandedOverWhenVoiceIsLeft() {
        assertNull("nothing runs", call.takeKept())
        for (stops in listOf(false, true)) {
            assertTrue(call.press(7))
            repeat(99) { phone.sound.hear(it) }
            assertNull("a press on Record by accident", call.takeKept())
            phone.sound.hear(99)
            if (stops) call.stopEarly()
            val kept = call.takeKept()!!
            phone.sound.hear(100)
            call.reset()
            assertEquals("stopped", phone.sound.state)
            assertFalse(phone.isOpen)
            val heard = heardBy(kept)
            kept.start()
            assertEquals((0..99).toList(), heard)
        }
        goLive()
        repeat(100) { phone.sound.hear(1) }
        assertNull("the recording has it", call.takeKept())
        call.reset()

        assertTrue(call.press(7))
        repeat(200) { phone.sound.hear(1) }
        call.signedOut()
        assertNull("nothing is kept for the next account", call.takeKept())
    }

    /** It ends before the server has opened the recording: it goes on by itself, as later. */
    @Test
    fun aPhoneCallThatIsOverBeforeTheRecordingIsOpen() {
        assertTrue(call.press(7))
        phone.sound.hear(1)
        phone.isTaken = true
        phone.onTaken!!(true)
        assertEquals("held", phone.sound.state)
        assertEquals(CallController.HELD_TEXT, live.held)
        // Android may need a moment longer until it gives the sound to anybody.
        phone.onTaken!!(false)
        assertEquals("held", phone.sound.state)
        phone.isTaken = false
        time.pass(600.0)
        assertEquals("on", phone.sound.state)
        assertNull(live.held)
        phone.sound.hear(2)
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        microphone.start()
        assertEquals(listOf(1, 2), heard)
        call.open(along, 7, null)
        net.answer(CallPath.START, started)
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
    }

    @Test
    fun afterStopNoPhoneCallTurnsTheMicrophoneOnAgain() {
        assertTrue(call.press(7))
        phone.onTaken!!(true)
        call.stopEarly()
        phone.onTaken!!(false)
        time.pass(6000.0)
        assertEquals("held", phone.sound.state)
    }

    // The conversation's sound brings nothing

    @Test
    fun theOrdinaryMicrophoneTakesOver() {
        goLive()
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        microphone.start()
        phone.sound.hear(1)
        phone.sound.onGaveUp!!()
        assertEquals("for the same recording", CallOver.Recording(CallAlone.LOST), outcomes.single().how)
        assertEquals("on", ordinary.state)
        assertFalse("the phone is as an ordinary recording finds it", phone.isOpen)
        assertFalse("and so is everything else", call.hasMicrophone)
        ordinary.hear(2)
        assertEquals(listOf(1, 2), heard)
        microphone.pause()
        assertEquals("paused", ordinary.state)
        microphone.resume()
        assertEquals("on", ordinary.state)
        call.reset()
        assertEquals("stopped", ordinary.state)
    }

    /** It gives up before the server has opened the recording: nothing said from then on is missing. */
    @Test
    fun theOrdinaryMicrophoneTakesOverBeforeTheRecordingIsOpen() {
        assertTrue(call.press(7))
        phone.sound.onGaveUp!!()
        ordinary.hear(3)
        val microphone = call.microphone()!!
        val heard = heardBy(microphone)
        microphone.start()
        assertEquals(listOf(3), heard)
        call.open(along, 7, null)
        assertEquals(CallOver.Recording(CallAlone.LOST), outcomes.single().how)
        assertEquals(7, outcomes.single().parentId)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertFalse("the recording goes on", "stop" in along.told)
        assertEquals("on", ordinary.state)
    }

    @Test
    fun theOrdinaryMicrophoneFailsToo() {
        ordinary.fails = true
        assertTrue(call.press(7))
        phone.sound.onGaveUp!!()
        val microphone = call.microphone()!!
        assertThrows("said as ever", IllegalStateException::class.java) { microphone.start() }
        call.reset()

        // While it records: held, until the person goes on.
        goLive()
        val second = call.microphone()!!
        val failures = ArrayList<String>()
        second.onFailure = { failures += it }
        second.start()
        phone.sound.onGaveUp!!()
        assertEquals(listOf("no input"), failures)
        second.pause()
        ordinary.fails = false
        second.resume()
        assertEquals("on", ordinary.state)
    }

    /** Twice in a row there was no sound at all: the next recordings begin with the ordinary one. */
    @Test
    fun afterTwoWithoutASoundTheOrdinaryMicrophoneComesFirst() {
        repeat(2) {
            assertTrue(call.press(7))
            phone.sound.hasWorked = false
            phone.sound.onGaveUp!!()
            call.reset()
        }
        said.clear()
        assertFalse(call.press(7))
        assertFalse(phone.isOpen)
        assertNull(call.microphone())
    }

    @Test
    fun oneThatWorkedBeginsTheCountAnew() {
        for (works in listOf(false, true, false)) {
            assertTrue(call.press(7))
            phone.sound.hasWorked = works
            if (!works) phone.sound.onGaveUp!!()
            call.reset()
        }
        assertTrue(call.press(7))
    }

    /**
     * What leaks of Loore's voice into the microphone: known of the loudspeaker, nothing at
     * the ear and on a headset, and begun anew only when the place really changes.
     */
    @Test
    fun theLoudspeakerLeaks() {
        fun leakAtTheEnd(during: () -> Unit = {}): String {
            goLive()
            during()
            call.reset()
            return Regex("leak (-?[0-9]+)").find(notes.last())!!.groupValues[1]
        }
        assertEquals("-35", leakAtTheEnd())
        assertEquals("-100", leakAtTheEnd { call.choose(CallPlace.PHONE) })
        phone.place = CallPlace.headset("Buds", 3)
        assertEquals("-100", leakAtTheEnd())
        assertEquals("-35", leakAtTheEnd { call.choose(CallPlace.SPEAKER) })
        assertTrue(notes.last(), notes.last().startsWith("call: the levels at the end: sound -100, room "))
    }

    // Without the conversation

    @Test
    fun aRefusedStartLeavesTheMicrophoneToTheRecording() {
        goOnAlone()
        assertEquals("where it goes on", 7, outcomes.single().parentId)
        assertTrue(call.hasMicrophone)
        assertTrue(phone.isOpen)
        assertEquals("on", phone.sound.state)
        assertFalse("the recording goes on", "stop" in along.told)
        assertTrue(net.sockets.isEmpty())
        assertFalse("Stop is the recording's", call.stop())
        call.reset()
        assertEquals("stopped", phone.sound.state)
        assertFalse(phone.isOpen)
        assertFalse(call.hasMicrophone)
    }

    @Test
    fun aServerThatTakesTooLongHasNotStartedIt() {
        record()
        time.pass(CallRules.START_WITHIN_MS - 100.0)
        assertTrue(outcomes.isEmpty())
        assertEquals(LiveState.Phase.STARTING, live.phase)
        time.pass(200.0)
        assertEquals(CallOver.Recording(CallAlone.SLOW), outcomes.single().how)
        net.answer(CallPath.START, started)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertTrue(net.sockets.isEmpty())
    }

    /** No answer at all: asked for once more. */
    @Test
    fun aStartWithoutAnAnswerIsTriedOnceMore() {
        record()
        net.refuse(CallPath.START, null)
        assertTrue(outcomes.isEmpty())
        assertTrue(net.asked.isEmpty())
        time.pass(CallRules.START_AGAIN_MS + 100)
        net.answer(CallPath.START, started)
        assertEquals(LiveState.Phase.LIVE, live.phase)
        assertEquals(1, net.sockets.size)
        call.reset()

        record()
        net.refuse(CallPath.START, null)
        time.pass(CallRules.START_AGAIN_MS + 100)
        net.refuse(CallPath.START, null)
        assertEquals("the connection is not there", CallOver.Recording(CallAlone.SLOW), outcomes.single().how)
        time.pass(60_000.0)
        assertTrue("no third time", net.asked.isEmpty())
    }

    /** Every answer of the server ends the waiting at once. */
    @Test
    fun aServersErrorIsARefusal() {
        record()
        net.refuse(CallPath.START, 503)
        assertEquals(CallOver.Recording(CallAlone.REFUSED), outcomes.single().how)
        time.pass(5000.0)
        assertTrue(net.asked.isEmpty())
    }

    /** It is over before the second try: nobody waits for that. */
    @Test
    fun noSecondTryForAConversationThatIsOver() {
        record()
        net.refuse(CallPath.START, null)
        call.reset()
        time.pass(5000.0)
        assertTrue(net.asked.none { it.path == CallPath.START })
    }

    @Test
    fun aPhoneCallWhileTheRecordingIsAlone() {
        goOnAlone()
        phone.isTaken = true
        phone.onTaken!!(true)
        assertEquals(listOf("taken"), said)
        assertEquals("held", phone.sound.state)
        assertThrows(IllegalStateException::class.java) { call.takeBack() }
        phone.isTaken = false
        phone.onTaken!!(false)
        assertEquals("the person says when it goes on", listOf("taken", "free"), said)
        assertEquals("held", phone.sound.state)
        call.takeBack()
        assertEquals("on", phone.sound.state)
        assertNull(live.held)
    }

    @Test
    fun theHeadsetGoesWhileTheRecordingIsAlone() {
        phone.place = CallPlace.headset("Buds", 3)
        goOnAlone()
        phone.place = CallPlace.PHONE
        phone.onPlaces!!(false)
        assertEquals(listOf("headset lost"), said)
        assertNull("Loore says nothing aloud here", live.held)
    }

    @Test
    fun mutedItStaysMutedWhenTheRecordingGoesOnAlone() {
        record()
        call.mute(true)
        net.refuse(CallPath.START, null)
        assertTrue(live.isMuted)
        assertTrue(phone.sound.isMuted)
        call.mute(false)
        assertFalse(phone.sound.isMuted)
        call.reset()
        call.press(7)
        assertFalse(live.isMuted)
    }

    // The end

    /** The conversation heard nothing; the recording may hold more than it heard, so it is written down. */
    @Test
    fun stopBeforeAnythingWasHeard() {
        goLive()
        assertTrue(call.stop())
        assertEquals("the microphone goes off with the press", "stopped", phone.sound.state)
        assertFalse(phone.isOpen)
        assertEquals(CallOver.Recording(CallAlone.FINALIZE), outcomes.single().how)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertNull(call.wave)
        assertFalse(net.sockets.single().isOpen)
        assertTrue("the turn ends the recording, with the server", net.asked.isEmpty())
        assertTrue(along.told.isEmpty())
        assertFalse(call.isFinishing)
    }

    @Test
    fun threeQuietMinutes() {
        goLive()
        time.pass(CallRules.NOBODY_SPOKE_MS + 5000)
        assertEquals("as with Stop", CallOver.Recording(CallAlone.FINALIZE), outcomes.single().how)
        assertFalse(phone.isOpen)
    }

    @Test
    fun theScreenIsLeft() {
        goLive()
        call.reset()
        assertEquals("stopped", phone.sound.state)
        assertTrue("nobody asks how it went on", outcomes.isEmpty())
        assertEquals(listOf("stop"), along.told)
        assertTrue("the app stays awake", call.isFinishing)
        net.answer(CallPath.END, """{"recording":true}""")
        assertEquals("it can be offered", listOf("stop", "left"), along.told)
        assertFalse(call.isFinishing)

        // Before the recording has its session.
        call.press(7)
        call.reset()
        assertFalse(phone.isOpen)
        net.answer(CallPath.START, started)
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertTrue(net.sockets.isEmpty())
    }

    @Test
    fun signedOutNothingMoreIsSent() {
        goLive()
        call.signedOut()
        assertEquals(LiveState.Phase.OFF, live.phase)
        assertFalse(phone.isOpen)
        assertFalse(call.isFinishing)
        assertTrue("for nobody", net.asked.isEmpty())
        assertTrue(outcomes.isEmpty())
    }

    private val firstAccounts = """{"call_id":"c1","transcription":{"value":"first","url":"ws://127.0.0.1/t"}}"""

    /**
     * The answer to the start is still on its way when the person signs out, and it comes
     * before another account speaks on this phone: that one starts with its own secret.
     */
    @Test
    fun signedOutWhileTheStartsAnswerIsOnItsWay() {
        record()
        val first = net
        call.signedOut()
        assertTrue("its request ends", first.isClosed)
        first.answer(CallPath.START, firstAccounts)

        record()
        assertNull("it has none yet", net.asked.single().body.bool("have_secret"))
        net.answer(CallPath.START, """{"call_id":"c2","transcription":{"value":"second","url":"ws://127.0.0.1/t"}}""")
        assertEquals(listOf("second"), net.secrets)

        call.reset()
        record()
        assertEquals("its own is used again", true, net.asked.single().body.bool("have_secret"))
        assertEquals("and the server knows whose it is", "c2", net.asked.single().body.string("secret_of"))
        net.answer(CallPath.START, """{"call_id":"c3"}""")
        assertEquals(listOf("second"), net.secrets)
    }

    /** It comes only when the other account has pressed Record, and the server sends that one no secret of its own. */
    @Test
    fun theAnswerOfTheFirstAccountComesDuringTheSecondOnes() {
        record()
        val first = net
        call.signedOut()
        record()
        first.answer(CallPath.START, firstAccounts)
        assertEquals("nothing starts with it", LiveState.Phase.STARTING, live.phase)
        net.answer(CallPath.START, """{"call_id":"c2"}""")
        assertTrue(net.secrets.isEmpty())
        assertTrue("it asks for its own", net.asked.any { it.path == CallPath.SECRET })
    }

    /** The same for a secret that a conversation asked for later. */
    @Test
    fun signedOutWhileAFreshSecretIsOnItsWay() {
        val secrets = CallSecrets(time)
        val server = CallServer(net, time, secrets)
        val got = ArrayList<Pair<CallSecret?, Boolean>>()
        server.freshSecret("c1") { secret, refused -> got += secret to refused }
        secrets.forget()
        net.answer(CallPath.SECRET, """{"value":"first","url":"ws://127.0.0.1/t"}""")
        assertEquals(listOf(null to true), got)
        assertNull(secrets.good)

        server.freshSecret("c2") { secret, refused -> got += secret to refused }
        net.answer(CallPath.SECRET, """{"value":"second","url":"ws://127.0.0.1/t"}""")
        assertEquals("second", got.last().first?.value)
        assertEquals("c2", secrets.good?.callId)
    }

    /** Pressed and left before it recorded: nobody waits for that start, and signing out ends it. */
    @Test
    fun signingOutEndsAlsoAStartThatWasLeft() {
        call.press(7)
        val left = net
        call.reset()
        call.signedOut()
        assertTrue(left.isClosed)
    }

    // Phone calls

    @Test
    fun aPhoneCallThatIsTakenAndIsOver() {
        goLive()
        call.mute(true)
        assertTrue(phone.sound.isMuted)
        assertEquals(CallPicture.State.MUTED, live.picture?.state)
        call.mute(false)

        phone.isTaken = true
        phone.onTaken!!(true)
        assertEquals(CallController.HELD_TEXT, live.held)
        assertEquals("held", phone.sound.state)
        assertEquals(CallPicture.State.NO_MICROPHONE, live.picture?.state)
        assertFalse("while it goes on, Continue can't", call.goOn())
        call.appBecameActive()
        assertNotNull(live.held)

        phone.isTaken = false
        phone.onTaken!!(false)
        assertNull(live.held)
        assertEquals("on", phone.sound.state)
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
    }

    /** Android says that the phone call is over a moment before it gives the sound to anybody. */
    @Test
    fun theSoundIsFreeAndNotGivenYet() {
        goLive()
        phone.isTaken = true
        phone.onTaken!!(true)
        phone.onTaken!!(false)
        assertNotNull(live.held)
        time.pass(700.0)
        assertNotNull(live.held)
        phone.isTaken = false
        time.pass(400.0)
        assertNull("it goes on by itself", live.held)
        assertEquals("on", phone.sound.state)

        // It is taken again meanwhile: then nobody tries.
        phone.onTaken!!(true)
        phone.isTaken = true
        phone.onTaken!!(false)
        phone.onTaken!!(true)
        phone.isTaken = false
        time.pass(20_000.0)
        assertNotNull(live.held)
        assertTrue(call.goOn())
    }

    @Test
    fun aPhoneCallWhileItBegins() {
        assertTrue(call.press(7))
        phone.onTaken!!(true)
        call.open(along, 7, null)
        net.answer(CallPath.START, started)
        assertEquals(CallPicture.State.NO_MICROPHONE, live.picture?.state)
        assertEquals(CallController.HELD_TEXT, live.held)
    }

    /** The person talks on the phone for longer than nobody has to speak. */
    @Test
    fun aLongPhoneCallEndsIt() {
        goLive()
        phone.onTaken!!(true)
        time.pass(170_000.0)
        assertNotNull(live.held)
        time.pass(15_000.0)
        assertEquals("as with Stop", CallOver.Recording(CallAlone.FINALIZE), outcomes.single().how)
        assertFalse(phone.isOpen)
        assertFalse(call.goOn())
    }

    /** Without an earpiece a headset's end doesn't make Loore speak aloud. */
    @Test
    fun onlyTheLoudspeakerIsLeft() {
        phone.place = CallPlace.headset("Buds", 3)
        goLive()
        assertEquals(CallPlace.Kind.HEADSET, live.place.kind)
        phone.places = listOf(CallPlace.SPEAKER)
        phone.onPlaces!!(true)
        assertEquals(CallController.ONLY_ALOUD_TEXT, live.held)
        call.appBecameActive()
        phone.onTaken!!(false)
        assertNotNull("only the person's press goes on aloud", live.held)
        assertTrue(call.goOn())
        assertEquals(CallPlace.SPEAKER, live.place)

        phone.onPlaces!!(true)
        phone.place = CallPlace.headset("Buds", 4)
        phone.onPlaces!!(false)
        assertNull("the headset is back", live.held)
    }

    /** It goes while a phone call has the sound: then only the person's press goes on aloud. */
    @Test
    fun theHeadsetGoesDuringAPhoneCall() {
        phone.place = CallPlace.headset("Buds", 3)
        goLive()
        fun phoneCall(on: Boolean) {
            phone.isTaken = on
            phone.onTaken!!(on)
        }
        phoneCall(true)
        assertEquals(CallController.HELD_TEXT, live.held)
        phone.places = listOf(CallPlace.SPEAKER)
        phone.onPlaces!!(true)
        assertEquals(CallController.ONLY_ALOUD_TEXT, live.held)
        phoneCall(false)
        call.appBecameActive()
        time.pass(20_000.0)
        assertNotNull(live.held)
        assertEquals("held", phone.sound.state)
        assertTrue(call.goOn())
        assertEquals(CallPlace.SPEAKER, live.place)

        // It is back before the phone call is over.
        phone.place = CallPlace.headset("Buds", 3)
        phoneCall(true)
        phone.onPlaces!!(true)
        phone.onPlaces!!(false)
        assertEquals("the reason is the phone call again", CallController.HELD_TEXT, live.held)
        phoneCall(false)
        assertNull(live.held)
    }

    /** The phone call is over, the sound isn't given yet, and in this moment the headset goes. */
    @Test
    fun theHeadsetGoesWhileTheCallIsAboutToGoOn() {
        phone.place = CallPlace.headset("Buds", 3)
        goLive()
        phone.isTaken = true
        phone.onTaken!!(true)
        phone.onTaken!!(false)
        phone.onPlaces!!(true)
        phone.isTaken = false
        time.pass(20_000.0)
        assertEquals(CallController.ONLY_ALOUD_TEXT, live.held)
        assertEquals("held", phone.sound.state)
    }

    @Test
    fun fromOneNetworkToAnother() {
        phone.onNetwork!!("wifi")
        goLive()
        time.pass(100.0)
        assertEquals(1, net.sockets.size)
        phone.onNetwork!!("wifi")
        time.pass(100.0)
        assertEquals("the same one", 1, net.sockets.size)
        phone.onNetwork!!("mobile")
        time.pass(1000.0)
        if (net.asked.any { it.path == CallPath.SECRET }) {
            net.answer(CallPath.SECRET, """{"value":"key","url":"ws://127.0.0.1/t"}""")
        }
        time.pass(1000.0)
        assertEquals("another way needs another connection", 2, net.sockets.size)
        assertFalse(net.sockets.first().isOpen)
        assertEquals(CallPicture.State.LISTENING, live.picture?.state)
    }
}
