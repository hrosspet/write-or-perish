package org.loore.core.call

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * The line of a played reply is its sound: made-up files, a player that is only a place
 * in them, and a look at the wave for every picture of the screen.
 */
class ReplyWaveTest {
    private val time = SimulatedTime()
    private val sounds = HashMap<String, FloatArray>()
    private var files = listOf("a")
    private val asked = ArrayList<String>()
    private val waiting = ArrayList<() -> Unit>()
    private val brokenOff = ArrayList<String>()
    private var isSlow = false
    private var whole = 0..Int.MAX_VALUE // which files the player has all of

    private var index = 0
    private var ms = 0.0
    private var rate = 1f
    private var isPlaying = true
    private val wave = ReplyWave(
        time, files = { files }, hasAll = { it in whole }, sounding = { if (isPlaying) ReplyWave.Sounding(index, ms, rate) else null },
    ) { file, done ->
        asked += file
        val answer = { done(sounds[file]?.let(ReplyWave::pointsOf)) }
        if (isSlow) waiting += answer else answer()
        return@ReplyWave { brokenOff += file }
    }

    /** A tone of 200 Hz: for each pair, so many seconds as loud as this. */
    private fun sound(vararg parts: Pair<Double, Float>): FloatArray {
        val all = parts.flatMap { (seconds, loud) -> List((seconds * CallVoice.RATE).toInt()) { loud } }
        return FloatArray(all.size) { all[it] * sin(2 * PI * 200 * it / CallVoice.RATE).toFloat() }
    }

    /** The screen is drawn sixty times a second. */
    private fun pass(seconds: Double) = repeat((seconds * 60).roundToInt()) {
        time.pass(1000 / 60.0)
        if (isPlaying) ms += 1000 / 60.0 * rate
        wave.look()
    }

    /** What the line shows of the moment so many seconds ago: how high, and null when it is flat. */
    private fun shown(ago: Double): Float? = wave.point(wave.look() - (ago * 50).roundToInt()).let { if (it.who == null) null else abs(it.value) }

    @Test
    fun loudAndQuietPlacesStandWhereTheyBelong() {
        sounds["a"] = sound(0.5 to 0f, 0.5 to 0.8f, 0.5 to 0.1f, 0.5 to 0f, 0.5 to 0.4f)
        wave.prepare(index)
        wave.begin()
        pass(2.5)
        for (i in 1..8) {
            val at = i * 0.05
            assertEquals("the last half second", 0.4f, shown(at)!!, 0.02f)
            assertNull("the silence before it", shown(0.5 + at))
            assertEquals("the quiet place", 0.1f, shown(1.0 + at)!!, 0.01f)
            assertEquals("the loud place", 0.8f, shown(1.5 + at)!!, 0.02f)
            assertNull("the silence at the beginning", shown(2.0 + at))
        }
        val now = wave.look()
        for (i in 3L..20L) {
            val here = wave.point(now - i)
            assertEquals(CallWave.Who.LOORE, here.who)
            assertTrue("high and low take turns", here.value * wave.point(now - i - 1).value < 0)
        }
    }

    @Test
    fun pausedItComesToRestAndWhatWasDrawnStays() {
        sounds["a"] = sound(5.0 to 0.5f)
        wave.prepare(index)
        wave.begin()
        pass(1.0)
        isPlaying = false
        pass(1.0)
        assertNull(shown(0.1))
        assertNull(shown(0.9))
        assertEquals("the old sound is on its way out", 0.5f, shown(1.2)!!, 0.02f)
        isPlaying = true
        pass(0.5)
        assertEquals(0.5f, shown(0.2)!!, 0.02f)
        assertNull("the pause stays a pause", shown(1.0))
    }

    /** Nothing was drawn for a while (another window lay over it): the line has it all the same. */
    @Test
    fun whatWasNotDrawnAtOnceIsCaughtUpWith() {
        sounds["a"] = sound(0.5 to 0.2f, 0.5 to 0.7f)
        wave.prepare(index)
        wave.begin()
        time.pass(1000.0)
        ms = 1000.0
        assertEquals(0.7f, shown(0.2)!!, 0.02f)
        assertEquals(0.2f, shown(0.8)!!, 0.02f)
    }

    /** Ten seconds on: the new place enters at the right, what was heard before leaves at the left as it was. */
    @Test
    fun movedItFollowsAtTheNewPlace() {
        sounds["a"] = sound(10.0 to 0.2f, 10.0 to 0.7f)
        wave.prepare(index)
        wave.begin()
        pass(1.0)
        ms += 10_000
        pass(1.0)
        assertEquals(0.7f, shown(0.5)!!, 0.02f)
        assertEquals("not drawn anew for the other place", 0.2f, shown(1.5)!!, 0.02f)
    }

    /** Twice as fast a moment covers two points: a short loud sound is still seen. */
    @Test
    fun playedFasterNoLoudPlaceIsLost() {
        for (fast in listOf(1f, 1.25f, 1.5f, 2f)) for (start in 0 until 8) {
            val quiet = sound(3.0 to 0.1f)
            // One point of the file, 20 ms long.
            for (i in 0 until 480) quiet[(50 + start) * 480 + i] *= 8
            sounds["$fast $start"] = quiet
            files = listOf("$fast $start")
            wave.prepare(index)
            wave.begin()
            rate = fast
            ms = 0.0
            pass(2.0 / fast)
            val now = wave.look()
            val highest = (0L..150L).maxOf { abs(wave.point(now - it).value) }
            assertEquals("$fast times as fast, point ${50 + start}", 0.8f, highest, 0.05f)
        }
    }

    @Test
    fun thePiecesFollowOneAnother() {
        files = listOf("a")
        sounds["a"] = sound(1.0 to 0.3f)
        sounds["b"] = sound(1.0 to 0.6f)
        wave.prepare(index)
        wave.begin()
        pass(1.0)
        files = listOf("a", "b")
        isSlow = true
        index = 1
        ms = 0.0
        wave.prepare(index)
        pass(0.5)
        assertFalse("the line stays, and rests", wave.needsPulse(1))
        assertNull(shown(0.2))
        val known = wave.known.value
        waiting.single()()
        assertEquals("the screen is told", known + 1, wave.known.value)
        pass(0.4)
        assertEquals("from now on it is the second one's", 0.6f, shown(0.2)!!, 0.02f)
        assertNull(shown(0.6))
        assertEquals("the end of the first", 0.3f, shown(1.1)!!, 0.02f)
        wave.prepare(index)
        assertEquals("each file is read once", listOf("a", "b"), asked)
    }

    /** On a slow connection Loore's words don't wait for their picture: only the piece that plays, and when the player has it. */
    @Test
    fun onlyThePieceThatPlaysIsReadAndTheSoundComesFirst() {
        files = List(40) { "$it" }
        files.forEach { sounds[it] = sound(0.1 to 0.3f) }
        whole = 0..9
        index = 10
        wave.prepare(index)
        assertTrue("the player still needs the connection for it", asked.isEmpty())
        whole = 0..39
        repeat(3) { wave.prepare(index) }
        assertEquals("none ahead", listOf("10"), asked)
        index = 11
        repeat(3) { wave.prepare(index) }
        assertEquals(listOf("10", "11"), asked)
        assertTrue("none was broken off", brokenOff.isEmpty())
    }

    @Test
    fun whatNobodyNeedsAnyMoreIsBrokenOff() {
        files = listOf("a", "b")
        sounds["a"] = sound(1.0 to 0.3f)
        sounds["b"] = sound(1.0 to 0.6f)
        isSlow = true
        wave.prepare(0)
        wave.prepare(1)
        assertEquals("the player went on", listOf("a"), brokenOff)
        waiting.removeAt(0)()
        assertEquals("its answer is late", 0, wave.known.value)
        whole = 0..0
        wave.prepare(1)
        assertEquals("the player loads again", listOf("a", "b"), brokenOff)
        whole = 0..1
        wave.prepare(1)
        assertEquals("then it is read from the beginning", listOf("a", "b", "b"), asked)
        waiting[waiting.lastIndex]()
        assertEquals(1, wave.known.value)
    }

    /** The screen looks ten times a second. */
    private fun plays(seconds: Double) = repeat((seconds * 10).roundToInt()) {
        time.pass(100.0)
        if (isPlaying) ms += 100
        wave.prepare(index)
    }

    /** Only what sounds counts, so neither loading nor a pause; a later piece may take longer. */
    @Test
    fun aPieceThatTakesLongGetsThePulse() {
        files = listOf("a", "b")
        sounds["a"] = sound(1.0 to 0.3f)
        sounds["b"] = sound(1.0 to 0.6f)
        isSlow = true
        isPlaying = false
        plays(5.0)
        assertFalse("nothing sounds yet", wave.needsPulse(0))
        isPlaying = true
        plays(0.6)
        assertFalse(wave.needsPulse(0))
        val told = wave.known.value
        plays(0.2)
        assertTrue(wave.needsPulse(0))
        assertEquals("the screen is told", told + 1, wave.known.value)
        waiting.removeAt(0)()
        assertFalse("read after all", wave.needsPulse(0))

        index = 1
        plays(2.0)
        isPlaying = false
        plays(5.0)
        isPlaying = true
        plays(0.8)
        assertFalse("a later one", wave.needsPulse(1))
        plays(0.4)
        assertTrue(wave.needsPulse(1))
        waiting.removeAt(0)()
        assertFalse(wave.needsPulse(1))
    }

    @Test
    fun aPieceThatCantBeReadGetsThePulseAtOnce() {
        files = listOf("a", "b")
        sounds["b"] = sound(1.0 to 0.3f)
        assertFalse("not asked yet", wave.needsPulse(0))
        wave.prepare(0)
        assertTrue(wave.needsPulse(0))
        wave.prepare(0)
        wave.prepare(1)
        assertTrue("also when the other one is read", wave.needsPulse(0))
        assertFalse(wave.needsPulse(1))
        assertFalse("nor one that isn't there", wave.needsPulse(2))
        assertEquals("asked once each", listOf("a", "b"), asked)
    }

    /** After the sign-out nothing goes on, and a late answer is nobody's. */
    @Test
    fun whatIsGoneIsForgotten() {
        sounds["a"] = sound(1.0 to 0.3f)
        isSlow = true
        wave.prepare(index)
        wave.forget()
        assertEquals(listOf("a"), brokenOff)
        waiting.single()()
        assertEquals(0, wave.known.value)
        files = emptyList()
        wave.prepare(index)
        assertFalse(wave.needsPulse(index))
    }

    /** The decoder gives the sound in pieces of any length: the points are the same, and as the live line's. */
    @Test
    fun thePointsDontDependOnHowTheSoundComes() {
        val all = sound(0.31 to 0.3f, 0.2 to 0.7f, 0.05 to 0f)
        val whole = ReplyWave.pointsOf(all)
        val points = ReplyWave.Points(CallVoice.RATE)
        var at = 0
        for (size in generateSequence(1) { it * 3 % 1153 + 1 }) {
            if (at >= all.size) break
            points.add(all.copyOfRange(at, minOf(all.size, at + size)))
            at += size
        }
        assertArrayEquals(whole, points.all(), 0f)
        assertEquals(28, whole.size)
        for (i in whole.indices) assertEquals(CallWave.peak(all, i * 480, (i + 1) * 480, highest = i % 2 == 0), whole[i], 0f)
    }
}
