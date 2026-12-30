package org.loore.core.call

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

/**
 * Loore's voice in a call: waiting, going on and stopping (the web's
 * `player.test.js`). The mixer is played by hand here, no device is used.
 */
class CallPlayerTest {
    private val files = HashMap<String, FloatArray>()
    private val heard = ArrayList<Int>()
    private val sounding = ArrayList<Int>()
    private val time = SimulatedTime()
    private var asked = 0

    /** Whether a file that isn't there may come later. */
    private var mayPass = false

    private val player = CallPlayer(time, CallMixer { time.now / 1000 }) { url, done ->
        asked += 1
        done(files[url]?.let { CallLoaded.Samples(it) } ?: CallLoaded.Failed(mayPass))
    }.also {
        it.onHeard = { _, index -> heard += index }
        it.onSounding = { reply -> sounding += reply }
    }

    private fun sound(seconds: Double, quiet: ClosedFloatingPointRange<Double>? = null) =
        FloatArray((seconds * CallMixer.RATE).toInt()) { i ->
            if (quiet != null && i / CallMixer.RATE in quiet) 0f else if (i % 2 == 0) 0.5f else -0.5f
        }

    private fun play(seconds: Double) = FloatArray((seconds * CallMixer.RATE).toInt()).also { player.mixer.render(it) }

    private fun FloatArray.loudest(from: Double = 0.0) = drop((from * CallMixer.RATE).toInt()).maxOf { abs(it) }

    @Test
    fun heldItWaitsAndGoesOnFromTheLastPauseBetweenTwoWords() {
        files["a"] = sound(2.0)
        files["b"] = sound(4.0, 1.2..1.3)
        player.load(7, 0, "a")
        player.load(7, 1, "b")
        player.begin(7)
        play(4.0) // 2 s into the second part
        player.hold()
        val held = player.position()
        assertEquals(1, held?.part)
        assertEquals(0.5, held?.share ?: 0.0, 0.02)
        assertEquals(0f, play(3.0).loudest(from = 0.05)) // silent within 50 ms
        assertEquals(held, player.position())
        assertFalse(player.isSounding)
        // What comes meanwhile waits too.
        files["c"] = sound(1.0)
        player.load(7, 2, "c")
        assertEquals(0f, play(1.0).loudest())
        player.louder()
        val again = play(0.05)
        assertEquals(0f, again.first()) // the pause
        assertTrue(again.loudest() > 0.4f) // and the word after it, at its full height
        assertEquals(1.3 / 4, player.position()?.share ?: 0.0, 0.03)
        // The rest of the second part, and the third one after it without a gap.
        val rest = play(4 - 1.3 + 1 - 0.1)
        assertEquals(0.5f, rest.drop((0.1 * CallMixer.RATE).toInt()).minOf { abs(it) })
        play(1.0)
        time.pass(100.0)
        assertEquals(listOf(0, 1, 2), heard)
        assertEquals(listOf(7), sounding)
    }

    @Test
    fun aPartHeldAtItsVeryEndCountsAsHeardAndTheNextOneFollows() {
        files["a"] = sound(1.0)
        files["b"] = sound(1.0)
        player.load(7, 0, "a")
        player.begin(7)
        play(1.1)
        player.hold()
        time.pass(100.0)
        assertEquals(emptyList<Int>(), heard) // not while it waits
        player.louder()
        play(0.1)
        time.pass(100.0)
        assertEquals(listOf(0), heard)
        player.load(7, 1, "b")
        assertTrue(play(0.2).loudest() > 0.4f)
        player.hold()
        play(0.2)
        player.silence()
        assertEquals(0f, play(0.2).loudest()) // nothing is played once more
        assertNull(player.position())
    }

    @Test
    fun nothingOfItWasHeardYet() {
        files["a"] = sound(1.0)
        player.load(7, 0, "a")
        player.begin(7)
        player.hold()
        assertFalse(player.mixer.isHeld)
        assertTrue(play(0.2).loudest() > 0.4f)
    }

    @Test
    fun itGoesBackASecondAndAFifthAtMost() {
        val samples = sound(5.0, 0.5..0.7)
        val rate = CallMixer.RATE
        assertTrue(CallMixer.goOnFrom(samples, (3 * rate).toInt()) >= (3 - CallMixer.BACK_SECONDS) * rate - 1)
        assertEquals(0, CallMixer.goOnFrom(samples, (0.1 * rate).toInt()))
    }

    @Test
    fun aPartThatCannotBeLoadedIsLeftOutAfterAWhile() {
        files["b"] = sound(1.0)
        mayPass = true
        player.load(7, 0, "a")
        player.load(7, 1, "b")
        player.begin(7)
        assertEquals(0f, play(1.0).loudest()) // the second one waits for the first
        time.pass(5000.0)
        assertEquals(emptyList<Int>(), heard)
        time.pass(12_000.0)
        assertTrue(play(1.0).loudest() > 0.4f)
        time.pass(100.0)
        assertEquals(listOf(0, 1), heard)
        val tries = asked
        time.pass(60_000.0)
        assertEquals(tries, asked) // and it is left alone
    }

    @Test
    fun whatIsNotHeardYetIsNotCounted() {
        files["a"] = sound(1.0)
        player.mixer.latency = 0.2
        player.load(7, 0, "a")
        player.begin(7)
        play(0.1)
        assertFalse(player.mixer.isOut) // it left, and is still on its way
        play(0.2)
        assertTrue(player.mixer.isOut)
        assertEquals(0.1, player.position()?.share ?: 0.0, 0.001)
        play(0.8)
        assertEquals(0, player.mixer.partsHeard)
        play(0.2)
        assertEquals(1, player.mixer.partsHeard)
    }

    @Test
    fun theSilenceAFileBeginsWithIsCutToAMoment() {
        val samples = FloatArray(24_000) { if (it < 6000) 0f else 0.5f }
        assertEquals(6000 - 720, CallMixer.silenceBefore(samples))
        assertEquals(0, CallMixer.silenceBefore(sound(1.0)))
        assertEquals(0, CallMixer.silenceBefore(FloatArray(24_000)))
    }

    @Test
    fun aWavFileIsReadBackAsItWasWritten() {
        val samples = ShortArray(500) { (it * 37 - 9000).toShort() }
        assertArrayEquals(samples, CallPcm.samplesOfWav(CallPcm.wav(samples, CallVoice.RATE)))
        assertNull(CallPcm.samplesOfWav(CallPcm.wav(samples, 16_000)))
        assertNull(CallPcm.samplesOfWav(ByteArray(100)))
        assertEquals("AQD//w==", CallPcm.base64(shortArrayOf(1, -1)))
    }
}
