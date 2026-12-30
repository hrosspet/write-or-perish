package org.loore.core.call

import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.roundToInt

/** What the line is drawn from: a live conversation's sound ([CallWave]), or a reply's that is played ([ReplyWave]). */
interface LineSound {
    val now: Double

    /** When the line was first drawn: a screen drawn anew (turned on its side) goes on with it. */
    fun shownAt(): Double

    /** Takes what sounded since the last look; the moment of now. */
    fun look(): Long

    /** The point of a moment. */
    fun point(moment: Long): CallWave.Point
}

/**
 * The line on the call's screen is the sound itself: the samples of whoever
 * speaks, as they were spoken, newest at the right (the web's `call/wave.js`).
 * This keeps the last seconds of it, a point for each 20 ms: by turns the
 * highest and the lowest sample of that time, as sound swings. Nothing is drawn
 * here (`CallLine`).
 */
class CallWave(private val time: CallTime) : LineSound {
    enum class Who { YOU, LOORE }

    data class Point(val who: Who?, val value: Float)

    /** The average height of a voice's points. */
    private class Level {
        var value: Float? = null
            private set
        private var count = 0f
        fun add(point: Float) {
            count = minOf(LEVEL_POINTS, count + 1)
            val before = value ?: 0f
            value = before + (abs(point) - before) / count
        }
    }

    private val you = FloatArray(POINTS)
    private val loore = FloatArray(POINTS)
    private val speaks = BooleanArray(POINTS) // the person's voice, not their room
    private val youAt = LongArray(POINTS) { -1 } // which moment a point is of
    private val looreAt = LongArray(POINTS) { -1 }
    private var youTime: Double? = null // the microphone's own time: frames come in bursts
    private var isVoice = false
    private var drawn: Long? = null // up to where Loore's sound was looked at
    private val yourLevel = Level()
    private val looresLevel = Level()

    /** Loore's voice as it left the phone: its last samples, at 24 kHz. */
    var latest: ((Int) -> FloatArray)? = null

    override val now: Double get() = time.now

    private var shown: Double? = null

    override fun shownAt(): Double = shown ?: time.now.also { shown = it }

    private fun moment(time: Double): Long = floor(time / POINT_MS).toLong()
    private fun slot(at: Long): Int = Math.floorMod(at, POINTS)

    private val gain: Float
        get() {
            val yours = yourLevel.value?.takeIf { it != 0f } ?: USUAL_LEVEL
            return ((looresLevel.value ?: USUAL_LEVEL) / yours).coerceIn(1f, HIGHEST_GAIN)
        }

    /** A frame of the microphone, `ms` long, heard `ago` ms ago. */
    fun frame(samples: ShortArray, ms: Double, ago: Double = 0.0) {
        val now = time.now - ago
        val at = youTime?.let { if (abs(now - it - ms) > 80) now else it + ms } ?: now
        youTime = at
        val count = maxOf(1, (ms / POINT_MS).roundToInt())
        val each = samples.size.toDouble() / count
        for (i in 0 until count) {
            val moment = moment(at) - count + 1 + i
            val slot = slot(moment)
            val peak = peak(samples, (i * each).toInt(), ((i + 1) * each).toInt(), highest = moment % 2 == 0L)
            if (isVoice) yourLevel.add(peak)
            you[slot] = (peak * gain).coerceIn(-1f, 1f)
            speaks[slot] = isVoice
            youAt[slot] = moment
        }
    }

    /** The person's voice began or ended `since` ms ago. */
    fun voice(on: Boolean, since: Double = 0.0) {
        isVoice = on
        val now = moment(youTime ?: time.now)
        var at = now
        while (at > now - since / POINT_MS) {
            val slot = slot(at)
            if (youAt[slot] == at) speaks[slot] = on
            at -= 1
        }
    }

    /** What Loore's voice did since the last look, from the player. */
    override fun look(): Long {
        val now = moment(time.now)
        latest?.let { latest ->
            val samples = latest(4096)
            val each = CallVoice.RATE * POINT_MS / 1000
            val from = maxOf(drawn?.let { it + 1 } ?: now, now - (samples.size / each).toLong() + 1)
            for (at in from..now) {
                val end = samples.size - (now - at) * each
                val value = peak(samples, floor(end - each).toInt(), end.toInt(), highest = at % 2 == 0L)
                loore[slot(at)] = value
                looreAt[slot(at)] = at
                if (abs(value) > SILENT) looresLevel.add(value)
            }
        }
        drawn = now
        return now
    }

    override fun point(moment: Long): Point {
        val slot = slot(moment)
        if (youAt[slot] == moment && speaks[slot]) return Point(Who.YOU, you[slot])
        if (looreAt[slot] == moment && abs(loore[slot]) > SILENT) return Point(Who.LOORE, loore[slot])
        return Point(null, 0f)
    }

    companion object {
        const val POINT_MS = 20.0

        /** Below this Loore's voice is silent. */
        const val SILENT = 0.002f
        const val POINTS = 1024 // 20 s: more than the widest screen shows

        // INTRODUCED HEURISTICS (the web's): the person's part of the line is drawn up
        // to this many times higher, so that both come to about the same height.
        const val HIGHEST_GAIN = 4f
        private const val LEVEL_POINTS = 75f
        private const val USUAL_LEVEL = 0.19f

        /** The highest sample of a stretch, or the lowest, between -1 and 1. */
        fun peak(samples: ShortArray, from: Int, to: Int, highest: Boolean): Float =
            peak(from, to, samples.size, highest) { samples[it].toFloat() } / 32768

        fun peak(samples: FloatArray, from: Int, to: Int, highest: Boolean): Float =
            peak(from, to, samples.size, highest) { samples[it] }

        private inline fun peak(from: Int, to: Int, count: Int, highest: Boolean, at: (Int) -> Float): Float {
            var peak = 0f
            for (i in maxOf(0, from) until minOf(to, count)) {
                val value = at(i)
                if (if (highest) value > peak else value < peak) peak = value
            }
            return peak
        }
    }
}
