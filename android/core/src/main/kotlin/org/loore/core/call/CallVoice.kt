package org.loore.core.call

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Whether the person is speaking, from the microphone's sound alone: the
 * web's `call/voice.js`. The level of each 20 ms frame (in the band of a
 * voice) is compared with the room's own level, which is learned all the time.
 */
object CallVoice {
    const val RATE = 24_000
    const val FRAME_MS = 20.0
    const val FRAME = RATE * 20 / 1000

    // INTRODUCED HEURISTICS (the web's; levels in dB).
    const val ABOVE_ROOM = 9.0 // a voice begins this far above the room
    const val STILL_ABOVE = 5.0 // and lasts while it is this far above it
    const val RISE = 6.0 // it rises this much within RISE_MS; a car coming near doesn't
    const val RISE_MS = 300.0
    const val FAINTEST = -62.0 // below this nothing counts
    const val BEGIN_FRAMES = 4 // of the last five
    const val END_MS = 200.0 // quiet this long: it has ended

    /**
     * Loore's own voice reaches the microphone in spite of the echo
     * cancellation: while it speaks the person has to be louder.
     */
    const val OVER_LOORE = 6.0
    const val OVER_LOORE_STEP = 5.0 // more, each time its voice was taken for theirs
    const val OVER_LOORE_MOST = 21.0

    /** A level that stays the same is a machine, not a voice. */
    const val STEADY_MS = 1200.0
    const val STEADY = 4.0
    const val WINDOW_MS = 3000.0
    const val LEARN_UP = 12.0 // per second

    /**
     * A voice has a tone, a key, a knock or a step has none: of the last
     * TONE_WITHIN frames this many must have had one before a voice begins.
     */
    const val TONE = 0.7
    const val TONE_FRAMES = 5
    const val TONE_WITHIN = 12

    /** Without a tone for this long it has ended, however loud it is. */
    const val TONELESS_MS = 600.0

    /**
     * Somebody who whispers has no tone either: loud for this many of the last
     * WHISPER_WITHIN frames, they count all the same, but not over Loore's voice.
     */
    const val WHISPER_FRAMES = 54
    const val WHISPER_WITHIN = 60

    /** The lowest of a noise lies a little below its middle. */
    const val LOWEST = 2.0

    fun frames(ms: Double): Int = (ms / FRAME_MS).roundToInt()
}

/**
 * The level of a frame of 16-bit samples between 200 and 3800 Hz, in dB of
 * full scale (0 = as loud as it gets, silence about -90).
 */
class CallLevelMeter {
    /** A second-order filter (RBJ's formulas), Q 0.707. */
    private class Filter(above: Boolean, frequency: Double) {
        private val w = 2 * PI * frequency / CallVoice.RATE
        private val alpha = sin(w) / (2 * sqrt(0.5))
        private val a0 = 1 + alpha
        private val edge = if (above) (1 + cos(w)) / 2 else (1 - cos(w)) / 2
        private val middle = if (above) -(1 + cos(w)) else 1 - cos(w)
        private val twoCos = 2 * cos(w)
        private val back = 1 - alpha
        private var x1 = 0.0
        private var x2 = 0.0
        private var y1 = 0.0
        private var y2 = 0.0

        fun next(x: Double): Double {
            val y = (edge * x + middle * x1 + edge * x2 + twoCos * y1 - back * y2) / a0
            x2 = x1
            x1 = x
            y2 = y1
            y1 = y
            return y
        }
    }

    private val above = Filter(above = true, frequency = 200.0)
    private val below = Filter(above = false, frequency = 3800.0)

    fun level(samples: ShortArray): Double {
        var sum = 0.0
        for (sample in samples) {
            val y = below.next(above.next(sample / 32768.0))
            sum += y * y
        }
        return 10 * log10(sum / maxOf(1, samples.size) + 1e-9)
    }
}

/**
 * How much of a tone the sound has, from 0 to 1: how like itself it is one
 * period later, for the periods of voices (75 to 400 Hz), over the last 40 ms.
 * Speech has 0.9 and more in its vowels; keys, knocks, breath and water stay
 * below 0.6 but for moments. A rumble is like itself a moment later, too: only
 * what became unlike itself in between has a period.
 */
class CallToneMeter {
    private var kept = DoubleArray(SPAN)

    fun tone(samples: ShortArray): Double {
        val added = samples.size / STEP
        val next = DoubleArray(SPAN)
        kept.copyInto(next, 0, minOf(added, SPAN))
        for (i in 0 until added) {
            val at = i * STEP
            val to = SPAN - added + i
            // Kept as the web keeps it, in 32 bits.
            if (to >= 0) next[to] = ((samples[at].toDouble() + samples[at + 1] + samples[at + 2]) / 3).toFloat().toDouble()
        }
        kept = next
        val middle = next.sum() / SPAN
        val n = SPAN - LONGEST
        var own = 0.0
        for (i in 0 until n) own += (next[i] - middle) * (next[i] - middle)
        var best = 0.0
        var isUnlike = false
        for (later in 2 until LONGEST) {
            var both = 0.0
            var other = 0.0
            for (i in 0 until n) {
                val b = next[i + later] - middle
                both += (next[i] - middle) * b
                other += b * b
            }
            val like = both / sqrt(own * other + 1)
            isUnlike = isUnlike || like < UNLIKE
            if (isUnlike && later >= SHORTEST) best = maxOf(best, like)
        }
        return best
    }

    private companion object {
        const val STEP = 3 // compared at 8 kHz
        const val LONGEST = 107
        const val SHORTEST = 20
        const val UNLIKE = 0.3
        const val SPAN = 2 * CallVoice.FRAME / STEP
    }
}

class CallVoiceDetector {
    /** The voice began or ended; `since`: how long ago, in ms. */
    data class Change(val voice: Boolean, val since: Double)

    var room: Double? = null
        private set
    var voice = false
        private set
    private val recent = ArrayDeque<Double>() // the levels of the last WINDOW_MS, smoothed
    private val raw = ArrayDeque<Double>()
    private val above = ArrayDeque<Boolean>()
    private var quiet = 0
    private val louds = ArrayDeque<Boolean>() // whether each of the last WHISPER_WITHIN frames was loud
    private val tones = ArrayDeque<Boolean>() // and had a tone
    private var toneless = 0 // frames since the last tone
    private var whispers = false
    private var isLoore = false
    private var extra = 0.0

    private fun <T> ArrayDeque<T>.push(value: T, most: Int) {
        addLast(value)
        while (size > most) removeFirst()
    }

    private fun learn(level: Double): Double {
        val before = room ?: return level.coerceIn(-75.0, -45.0)
        val goal = (recent.minOrNull() ?: level) + CallVoice.LOWEST
        return if (goal < before) {
            before + (goal - before) * 0.2
        } else {
            before + minOf(goal - before, CallVoice.LEARN_UP * CallVoice.FRAME_MS / 1000)
        }
    }

    /** The same level for more than a second, well above the room. */
    private val isSteady: Boolean
        get() {
            val count = CallVoice.frames(CallVoice.STEADY_MS)
            if (recent.size < count) return false
            val levels = recent.takeLast(count)
            return levels.max() - levels.min() < CallVoice.STEADY
        }

    /** Since the first loud frame before which nothing was for 0.1 s. */
    private val framesSinceFirstLoud: Int
        get() {
            var since = 0
            var gap = 0
            while (since + gap < louds.size && gap < 5) {
                if (louds[louds.size - 1 - since - gap]) {
                    since += gap + 1
                    gap = 0
                } else {
                    gap += 1
                }
            }
            return since
        }

    /** One frame's level and tone. Answers null, or that the voice began or ended. */
    fun push(level: Double, tone: Double = 1.0): Change? {
        raw.push(level, 3)
        val smooth = raw.sum() / raw.size
        recent.push(smooth, CallVoice.frames(CallVoice.WINDOW_MS))
        val room = learn(smooth)
        this.room = room
        val more = if (isLoore) CallVoice.OVER_LOORE + extra else 0.0

        if (!voice) {
            val least = recent.takeLast(CallVoice.frames(CallVoice.RISE_MS)).min()
            val risen = smooth - least >= CallVoice.RISE
            val loud = smooth > room + CallVoice.ABOVE_ROOM + more && smooth > CallVoice.FAINTEST
            above.push(loud && (risen || above.any { it }), 5)
            val isLoud = above.count { it } >= CallVoice.BEGIN_FRAMES
            louds.push(loud, CallVoice.WHISPER_WITHIN)
            tones.push(tone >= CallVoice.TONE && smooth > room + CallVoice.STILL_ABOVE + more, CallVoice.TONE_WITHIN)
            whispers = !isLoore && louds.count { it } >= CallVoice.WHISPER_FRAMES
            val hasTone = tones.count { it } >= CallVoice.TONE_FRAMES
            if (!isLoud || !(hasTone || whispers)) return null
            voice = true
            quiet = 0
            toneless = 0
            val since = maxOf(CallVoice.BEGIN_FRAMES + 1, framesSinceFirstLoud)
            louds.clear()
            tones.clear()
            return Change(true, since * CallVoice.FRAME_MS)
        }
        if (isSteady) {
            this.room = smooth
            voice = false
            above.clear()
            return Change(false, CallVoice.STEADY_MS)
        }
        quiet = if (smooth < room + CallVoice.STILL_ABOVE + more) quiet + 1 else 0
        toneless = if (tone >= CallVoice.TONE || whispers) 0 else toneless + 1
        val isOver = quiet >= CallVoice.frames(CallVoice.END_MS)
        if (!isOver && toneless < CallVoice.frames(CallVoice.TONELESS_MS)) return null
        voice = false
        above.clear()
        return Change(false, if (isOver) CallVoice.END_MS else CallVoice.TONELESS_MS)
    }

    /** Loore's voice is heard in the room now. */
    fun loore(on: Boolean) {
        isLoore = on
    }

    fun lessSensitive() {
        extra = minOf(CallVoice.OVER_LOORE_MOST, extra + CallVoice.OVER_LOORE_STEP)
    }

    fun asSensitive() {
        extra = 0.0
    }

    /**
     * Muted: what comes after has nothing to do with what was before. The room
     * stays as it was learned, and it counts as quiet until now.
     */
    fun reset() {
        voice = false
        above.clear()
        raw.clear()
        quiet = 0
        louds.clear()
        tones.clear()
        recent.clear()
        room?.let { recent.addLast(it - CallVoice.LOWEST) }
    }

    /** For how long (ms) it has been quiet though the voice has not ended yet. */
    val dip: Double get() = if (voice) quiet * CallVoice.FRAME_MS else 0.0
}

/**
 * Which frames are sent: from 0.4 s before the voice began until 0.5 s after it,
 * or until the segment is closed. No silence is sent, and no frame twice. A voice
 * is known only a while after it began (a whisper more than a second), so that
 * much more is kept.
 * [after] counts from the detector's "ended", 200 ms after the voice.
 */
class CallGate<Frame>(private val before: Double = 400.0, private val after: Double = 300.0) {
    private val kept = ArrayDeque<Frame>()
    private var left = 0
    private val longest = CallVoice.frames(before) + CallVoice.WHISPER_WITHIN

    /** [since]: how long ago the voice began, with the frame that made it known. */
    fun push(frame: Frame, voice: Boolean, since: Double = 0.0): List<Frame> {
        if (voice) {
            val all = kept.takeLast(CallVoice.frames(before) + CallVoice.frames(since)) + frame
            kept.clear()
            left = CallVoice.frames(after)
            return all
        }
        if (left > 0) {
            left -= 1
            return listOf(frame)
        }
        kept.addLast(frame)
        if (kept.size > longest) kept.removeFirst()
        return emptyList()
    }

    fun close() {
        left = 0
    }

    fun reset() {
        left = 0
        kept.clear()
    }
}
