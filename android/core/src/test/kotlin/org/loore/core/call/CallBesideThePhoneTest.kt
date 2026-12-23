package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.json.LooreJson
import org.loore.core.json.string
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.pow
import kotlin.math.sin
import kotlin.random.Random

/**
 * The call beside the rest of the phone (the iPhone's `CallControllerTests`): a call
 * that is still ending when the next one begins, a long phone call, leaving, signing
 * out. The session, the rules and the transcription are the app's; the phone and the
 * network are pretended, and time passes when the test says so.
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
        lateinit var socket: Socket
        private var nodes = 10

        /** What reached the server: path and words. */
        val arrived = ArrayList<Pair<String, String>>()

        /** Loore's answer is on its way in this stream. */
        var news: ((CallStreamNews) -> Unit)? = null

        override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) {
            time.after(100.0) {
                if (!isOnline) return@after done(CallAnswer.Failed(CallFailure(null)))
                arrived += path to body.string("text").orEmpty()
                nodes += 2
                val answer = if (path == CallPath.START) {
                    """{"call_id":"c$nodes","transcription":{"value":"key","url":"ws://127.0.0.1/t"}}"""
                } else {
                    """{"entry_id":$nodes,"reply_id":${nodes + 1},"value":"key","url":"ws://127.0.0.1/t"}"""
                }
                done(CallAnswer.Ok(LooreJson.parseObject(answer)))
            }
        }

        override fun postLast(path: String, body: JsonObject) {
            if (isOnline) arrived += path to body.string("text").orEmpty()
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
        override val isQuiet = true
        override var onQuiet: (() -> Unit)? = null
        fun timesArrived(words: String) = arrived.count { words in it.second }
    }

    private val phone = CallControllerTest.Phone()
    private val networks = ArrayList<Network>()
    private val call = CallController(time, phone, makeNetwork = { Network().also { networks += it } })
    private val screen get() = call.screen.value

    /** The page opens and its button is pressed. */
    private fun startCall(node: Int? = null) {
        call.appeared(node)
        call.start()
        time.pass(600.0)
        assertEquals(CallScreenState.Phase.LIVE, screen.phase)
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

    // The end of a call, and the next one

    /**
     * Its last words were not saved when the page was left. When they are, the next
     * call is already on, and hears nothing of it.
     */
    @Test
    fun whatAnOldCallStillSaysDoesNotTouchTheNextOne() {
        startCall()
        val first = networks[0]
        first.isOnline = false
        hear(voice = true, 1500.0)
        hear(voice = false, 1500.0)
        call.end()
        time.pass(6000.0)
        assertEquals(CallScreenState.Phase.OVER, screen.phase)
        assertEquals(true, screen.over?.trying)
        assertTrue("no other page takes the unsaved words away", screen.needsItsScreen)
        call.closed()
        assertFalse(screen.needsItsScreen)

        startCall(node = 7)
        val second = phone.sound
        first.isOnline = true
        time.pass(30_000.0)
        assertEquals("the words are saved, once", 1, first.timesArrived(SAID))
        assertEquals(CallScreenState.Phase.LIVE, screen.phase)
        assertEquals(7, screen.nodeId)
        assertEquals("on", second.state)
        assertTrue(phone.isOpen)
        assertNull(screen.over)
        assertEquals("Listening", phone.cards.last()?.word)
    }

    /** The page goes while the connection is gone: what was said last is tried on. */
    @Test
    fun leavingWithoutAConnectionLosesNothing() {
        startCall()
        networks[0].isOnline = false
        hear(voice = true, 1500.0)
        call.closed()
        assertEquals(CallScreenState.Phase.BEFORE, screen.phase)
        assertEquals("the microphone is off at once", "stopped", phone.sound.state)
        time.pass(4000.0)
        assertEquals("the notification keeps the app awake", "Ending", phone.cards.last()?.word)
        networks[0].isOnline = true
        time.pass(60_000.0)
        assertEquals(1, networks[0].timesArrived(SAID))
        assertNull(phone.cards.last())
    }

    /** Then the app is swiped away: they go out at once. */
    @Test
    fun theAppClosesWhileACallThatWasLeftIsStillEnding() {
        startCall()
        networks[0].isOnline = false
        hear(voice = true, 1500.0)
        call.closed()
        time.pass(4000.0)
        networks[0].isOnline = true
        call.appCloses()
        call.appCloses() // the service and the screen both tell it
        assertEquals(1, networks[0].timesArrived(SAID))
    }

    @Test
    fun afterSigningOutNothingOfTheCallStays() {
        startCall()
        sayASentenceAndLetLooreSpeak()
        assertNotNull(screen.picture)
        call.signedOut()
        assertNull(screen.picture)
        assertNull(screen.nodeId)
        assertEquals("stopped", phone.sound.state)
    }

    /** Nor of one that was left and is still trying. */
    @Test
    fun afterSigningOutACallThatWasLeftTriesNoLonger() {
        startCall()
        networks[0].isOnline = false
        hear(voice = true, 1500.0)
        call.closed()
        time.pass(4000.0)
        call.signedOut()
        assertNull(phone.cards.last())
        assertEquals(0, networks[0].timesArrived(SAID))
    }

    // A phone call in the middle

    /** The person talks on the phone for an hour. */
    @Test
    fun aCallThatWaitsForThreeMinutesEndsAlsoWhenLooreWasSpeaking() {
        startCall()
        sayASentenceAndLetLooreSpeak()
        assertEquals(CallPicture.State.SPEAKING, screen.picture?.state)
        phone.onTaken!!(true)
        time.pass(170_000.0)
        assertNotNull(screen.held)
        time.pass(15_000.0)
        assertEquals(CallScreenState.Phase.OVER, screen.phase)
        assertEquals(CallEndReason.QUIET, screen.over?.reason)
        assertFalse(phone.isOpen)
        assertFalse(call.goOn())
    }

    @Test
    fun aShortPhoneCallAndItGoesOn() {
        startCall()
        sayASentenceAndLetLooreSpeak()
        phone.onTaken!!(true)
        time.pass(100_000.0)
        assertTrue(call.goOn())
        assertEquals("on", phone.sound.state)
        // The next one is counted from its own beginning.
        phone.onTaken!!(true)
        time.pass(100_000.0)
        assertNotNull(screen.held)
        assertEquals(CallScreenState.Phase.LIVE, screen.phase)
        assertTrue(call.goOn())
    }

    // Over Loore's voice

    /**
     * The web's test of the same: all of a whisper is sent, but Loore goes on at its
     * level until there is a word, and that stops it.
     */
    @Test
    fun aWhisperOverLooreStopsItByItsFirstWordOnly() {
        val network = Network()
        val player = Player()
        val session = CallSession(
            time, network, CallRecordingQueue(network, time), player, CallTiming(time) { _, _ -> },
            CallStart("c", secret = CallSecret("key", "ws://127.0.0.1/t")), onView = {}, onOver = {},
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
