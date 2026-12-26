package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.json.LooreJson
import org.loore.core.json.int
import org.loore.core.net.ApiEvent

/** What the app does around a call: starting, the screen, phone calls, headsets, the notification, the end. */
class CallControllerTest {
    private val time = SimulatedTime()

    internal class Sound : CallSound {
        override var onFrame: ((ShortArray) -> Unit)? = null
        override var onLost: (() -> Unit)? = null
        override var onBack: (() -> Unit)? = null
        var state = "made"
        var isMuted = false
        override val isLost: Boolean get() = state == "held"
        override fun start(mixer: CallMixer) {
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

    internal class Phone : CallPhone {
        override var isMicrophoneAllowed = true
        var asked: ((Boolean) -> Unit)? = null
        override fun askForMicrophone(done: (Boolean) -> Unit) {
            asked = done
        }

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
        val cards = ArrayList<CallCard?>()
        override fun show(card: CallCard?) {
            if (cards.lastOrNull() != card || cards.isEmpty()) cards += card
        }

        override var isExplained = true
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
        override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) {
            asked += Asked(path, body, done)
        }

        override fun upload(upload: CallUpload, done: (CallAnswer) -> Unit) = done(CallAnswer.Ok(JsonObject(emptyMap())))
        override fun follow(replyId: Int, news: (CallStreamNews) -> Unit) = CallStream {}
        override fun socket(url: String, secret: String): CallSocket = Socket().also { socket ->
            sockets += socket
            time.after(10.0) { socket.onMessage?.invoke("""{"type":"session.created"}""") }
        }

        override fun loadSound(url: String, done: (CallLoaded) -> Unit) = done(CallLoaded.Samples(FloatArray(2400)))

        fun answer(path: String, body: String) = take(path).done(CallAnswer.Ok(LooreJson.parseObject(body)))
        fun refuse(path: String, status: Int?, body: String = "{}") =
            take(path).done(CallAnswer.Failed(CallFailure(status, LooreJson.parseObject(body))))

        private fun take(path: String): Asked = asked.first { it.path == path }.also { asked -= it }
    }

    private val phone = Phone()
    private var net = Net(time)
    private val said = ArrayList<String>()
    private val call = CallController(time, phone, makeNetwork = { Net(time).also { net = it } }).apply {
        willStart = { said += "other sound stops" }
        onEntry = { if (said.lastOrNull() != "an entry") said += "an entry" }
        didEnd = { said += "over at $it" }
        openThread = { said += "thread $it" }
        signOut = { said += "sign out" }
    }
    private val screen get() = call.screen.value

    private val started = """{"call_id":"c1","transcription":{"value":"key","url":"ws://127.0.0.1/t"}}"""

    private fun goLive() {
        call.appeared(7)
        call.start()
        net.answer(CallPath.START, started)
        assertEquals(CallScreenState.Phase.LIVE, screen.phase)
    }

    @Test
    fun aPressStartsTheCallAndALinkDoesNot() {
        call.appeared(null)
        assertEquals("a link", CallScreenState.Phase.BEFORE, screen.phase)
        call.closed()
        call.press()
        time.pass(6000.0)
        call.appeared(null)
        assertEquals("an old press", CallScreenState.Phase.BEFORE, screen.phase)
        call.closed()
        phone.isExplained = false
        call.press()
        call.appeared(null)
        assertEquals("the first call is explained", CallScreenState.Phase.BEFORE, screen.phase)
        call.closed()
        phone.isExplained = true
        call.press()
        call.appeared(7)
        assertEquals(CallScreenState.Phase.STARTING, screen.phase)
        assertEquals(7, net.asked.single().body.int("node_id"))
        assertEquals(listOf("other sound stops"), said)
        assertEquals(CallCard("Starting"), phone.cards.last())
    }

    @Test
    fun theMicrophoneIsAskedForFirst() {
        phone.isMicrophoneAllowed = false
        call.appeared(null)
        call.start()
        assertTrue(screen.asksForMicrophone)
        assertTrue("no paid key before it is there", net.asked.isEmpty())
        phone.asked!!(false)
        assertEquals(CallScreenState.Phase.BEFORE, screen.phase)
        assertEquals(CallProblem.Help.PHONE_SETTINGS, screen.problem?.help)
        assertFalse(phone.isOpen)
        call.start()
        phone.asked!!(true)
        net.answer(CallPath.START, started)
        assertEquals(CallScreenState.Phase.LIVE, screen.phase)
        assertNull(screen.problem)
    }

    @Test
    fun whyACallHasNotStarted() {
        call.appeared(null)
        call.isRecording = { true }
        call.start()
        assertEquals(CallController.RECORDING_TEXT, screen.problem?.text)
        call.isRecording = { false }

        phone.isTaken = true
        call.start()
        assertEquals(CallController.NO_MICROPHONE_TEXT, screen.problem?.text)
        assertNull("the notification goes", phone.cards.last())
        phone.isTaken = false

        call.start()
        net.refuse(CallPath.START, null)
        assertEquals(CallController.UNREACHABLE_TEXT, screen.problem?.text)
        assertFalse(phone.isOpen)
        assertNull(phone.cards.last())

        call.start()
        net.refuse(CallPath.START, 403, """{"code":"ai_usage_none","error":"AI usage is off here."}""")
        assertEquals(CallProblem("AI usage is off here.", CallProblem.Help.ACCOUNT_SETTINGS), screen.problem)
    }

    @Test
    fun whatAStartStillBringsAfterItWasLeftIsIgnored() {
        call.appeared(null)
        call.start()
        call.closed()
        assertFalse(phone.isOpen)
        net.answer(CallPath.START, started)
        assertEquals(CallScreenState.Phase.BEFORE, screen.phase)
        assertTrue(net.sockets.isEmpty())
        assertNull(phone.cards.last())
    }

    @Test
    fun theThreadOpensAfterEnd() {
        goLive()
        assertNotNull(call.wave)
        assertEquals(CallCard("Listening"), phone.cards.last())
        call.end()
        assertEquals("the microphone goes off with the press", "stopped", phone.sound.state)
        assertFalse(phone.isOpen)
        assertEquals("Ending", phone.cards.last()?.word)
        time.pass(3000.0)
        net.answer(CallPath.END, "{}")
        assertEquals(listOf("other sound stops", "over at 7", "thread 7"), said)
        assertNull("everything is sent", phone.cards.last())
        assertFalse(net.sockets.single().isOpen)
        assertNull(call.wave)
    }

    /** Its words are the person's first entry (the web's `onEntry`); a call without a word, above, is none. */
    @Test
    fun whatWasSaidIsAnEntry() {
        goLive()
        call.end()
        time.pass(3000.0)
        net.answer(CallPath.END, """{"entry_id":31}""")
        assertEquals(listOf("other sound stops", "an entry", "over at 31", "thread 31"), said)
    }

    @Test
    fun anotherEndStaysOnTheScreen() {
        goLive()
        time.pass(CallRules.NOBODY_SPOKE_MS + 5000)
        net.answer(CallPath.END, "{}")
        assertEquals(CallScreenState.Phase.OVER, screen.phase)
        assertEquals(CallEndReason.QUIET, screen.over?.reason)
        assertEquals(listOf("other sound stops", "over at 7"), said)
        // "Start again" goes on in the same thread.
        call.start()
        assertEquals(7, net.asked.single().body.int("node_id"))
    }

    @Test
    fun aPhoneCallThatIsTakenAndIsOver() {
        goLive()
        call.mute(true)
        assertTrue(phone.sound.isMuted)
        assertEquals(CallCard("Muted", isMuted = true), phone.cards.last())
        call.mute(false)

        phone.isTaken = true
        phone.onTaken!!(true)
        assertEquals(CallController.HELD_TEXT, screen.held)
        assertEquals("held", phone.sound.state)
        assertEquals(CallCard("No microphone", isHeld = true), phone.cards.last())
        assertFalse("while it goes on, Continue can't", call.goOn())
        call.appBecameActive()
        assertNotNull(screen.held)

        phone.isTaken = false
        phone.onTaken!!(false)
        assertNull(screen.held)
        assertEquals("on", phone.sound.state)
        assertEquals("Listening", phone.cards.last()?.word)
    }

    /** Android says that the phone call is over a moment before it gives the sound to anybody. */
    @Test
    fun theSoundIsFreeAndNotGivenYet() {
        goLive()
        phone.isTaken = true
        phone.onTaken!!(true)
        phone.onTaken!!(false)
        assertNotNull(screen.held)
        time.pass(700.0)
        assertNotNull(screen.held)
        phone.isTaken = false
        time.pass(400.0)
        assertNull("it goes on by itself", screen.held)
        assertEquals("on", phone.sound.state)

        // It is taken again meanwhile: then nobody tries.
        phone.onTaken!!(true)
        phone.isTaken = true
        phone.onTaken!!(false)
        phone.onTaken!!(true)
        phone.isTaken = false
        time.pass(20_000.0)
        assertNotNull(screen.held)
        assertTrue(call.goOn())
    }

    @Test
    fun aPhoneCallWhileTheCallBegins() {
        call.appeared(null)
        call.start()
        phone.onTaken!!(true)
        net.answer(CallPath.START, started)
        assertEquals(CallPicture.State.NO_MICROPHONE, screen.picture?.state)
        assertEquals(CallController.HELD_TEXT, screen.picture?.blocked)
    }

    /** Without an earpiece a headset's end doesn't make Loore speak aloud. */
    @Test
    fun onlyTheLoudspeakerIsLeft() {
        phone.place = CallPlace.headset("Buds", 3)
        goLive()
        assertEquals(CallPlace.Kind.HEADSET, screen.place.kind)
        phone.places = listOf(CallPlace.SPEAKER)
        phone.onPlaces!!(true)
        assertEquals(CallController.ONLY_ALOUD_TEXT, screen.held)
        call.appBecameActive()
        phone.onTaken!!(false)
        assertNotNull("only the person's press goes on aloud", screen.held)
        assertTrue(call.goOn())
        assertEquals(CallPlace.SPEAKER, screen.place)

        phone.onPlaces!!(true)
        phone.place = CallPlace.headset("Buds", 4)
        phone.onPlaces!!(false)
        assertNull("the headset is back", screen.held)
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
        assertEquals(CallController.HELD_TEXT, screen.held)
        phone.places = listOf(CallPlace.SPEAKER)
        phone.onPlaces!!(true)
        assertEquals(CallController.ONLY_ALOUD_TEXT, screen.held)
        phoneCall(false)
        call.appBecameActive()
        time.pass(20_000.0)
        assertNotNull(screen.held)
        assertEquals("held", phone.sound.state)
        assertTrue(call.goOn())
        assertEquals(CallPlace.SPEAKER, screen.place)

        // It is back before the phone call is over.
        phone.place = CallPlace.headset("Buds", 3)
        phoneCall(true)
        phone.onPlaces!!(true)
        phone.onPlaces!!(false)
        assertEquals("the reason is the phone call again", CallController.HELD_TEXT, screen.held)
        phoneCall(false)
        assertNull(screen.held)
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
        assertEquals(CallController.ONLY_ALOUD_TEXT, screen.held)
        assertEquals("held", phone.sound.state)
    }

    @Test
    fun theLastWordsAreSentWhenTheScreenIsLeftOrTheAppIsSwipedAway() {
        goLive()
        call.closed()
        assertEquals("stopped", phone.sound.state)
        assertEquals("over at 7", said.last())
        assertEquals("the notification waits for them", "Ending", phone.cards.last()?.word)
        assertTrue(phone.cards.last()!!.isEnding)
        time.pass(3000.0)
        net.answer(CallPath.END, "{}")
        assertTrue("sent once", net.asked.isEmpty())
        assertNull(phone.cards.last())

        goLive()
        call.appCloses()
        assertEquals("stopped", phone.sound.state)
        assertEquals("Ending", phone.cards.last()?.word)
        time.pass(3000.0)
        assertEquals("an ordinary end", 1, net.asked.count { it.path == CallPath.END })
        net.answer(CallPath.END, "{}")
        assertNull(phone.cards.last())
        assertEquals(CallEndReason.LEAVE, screen.over?.reason)
    }

    @Test
    fun aCallThatOnlyStartsDoesNotBeginAfterTheAppIsSwipedAway() {
        call.appeared(7)
        call.start()
        call.appCloses()
        assertEquals(CallScreenState.Phase.BEFORE, screen.phase)
        assertFalse(phone.isOpen)
        assertNull(phone.cards.last())
        net.answer(CallPath.START, started)
        assertEquals(CallScreenState.Phase.BEFORE, screen.phase)
        assertTrue(net.sockets.isEmpty())

        phone.isMicrophoneAllowed = false
        call.start()
        call.appCloses()
        assertFalse(screen.asksForMicrophone)
        phone.asked!!(true)
        assertEquals("the answer comes too late", CallScreenState.Phase.BEFORE, screen.phase)
        assertFalse(phone.isOpen)
    }

    @Test
    fun signingOutWaitsForWordsThatAreNowhereElse() {
        assertFalse(call.waitsWithSignOut(ApiEvent.Unauthorized()))
        goLive()
        assertTrue(call.waitsWithSignOut(ApiEvent.Unauthorized()))
        call.closed()
        assertEquals("sign out", said.last())
        said.clear()

        goLive()
        call.signedOut()
        assertEquals(CallScreenState.Phase.BEFORE, screen.phase)
        assertNull(screen.nodeId)
        assertNull(phone.cards.last())
        assertTrue("nothing is sent for nobody", net.asked.isEmpty())
        assertFalse(phone.isOpen)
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
        assertEquals(CallPicture.State.LISTENING, screen.picture?.state)
    }
}
