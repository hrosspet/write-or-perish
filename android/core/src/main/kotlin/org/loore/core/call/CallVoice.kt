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
 * voice) is compared with the room's own level, which is learned while Loore is silent;
 * while Loore speaks it can only be lower than that.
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

    /** While Loore speaks the person has to be louder than usual. */
    const val OVER_LOORE = 6.0

    /**
     * Loore's own voice reaches the microphone in spite of the echo cancellation (measured
     * on an iPhone 11, 29 December 2026; not on an Android phone yet): the microphone is
     * turned far below the quiet room meanwhile (from -75 to -96 dB), and what leaks of the
     * voice comes in bursts between (-40 to -55 over a second; the person's voice -22 to
     * -33). So what is learned of the room stays as it is then, and until the microphone is
     * itself again,
     */
    const val RECOVER_MS = 500.0

    /**
     * and the leak is: its loudest part, at first where the loudspeaker is known to leak.
     * More than LEAK_MOST is not believed: a person must still be able to be louder.
     */
    const val LEAK_AT_FIRST = -35.0
    const val LEAK_MOST = -30.0
    const val LEARN_LEAK = 5.0 // dB per second of Loore's voice, up
    const val FORGET_LEAK = 0.3 // and down
    const val OVER_LOORE_STEP = 5.0 // up, each time its voice was taken for theirs

    /**
     * A voice that is sure is this far above the leak for this many of the frames with its
     * tone, and lasts while it is STILL_OVER_LEAK above it.
     */
    const val OVER_LEAK = 7.0
    const val OVER_LEAK_FRAMES = 3
    const val STILL_OVER_LEAK = 3.0

    /** A level that stays the same is a machine, not a voice. */
    const val STEADY_MS = 1200.0
    const val STEADY = 4.0
    const val WINDOW_MS = 3000.0
    const val LEARN_UP = 12.0 // per second

    /**
     * A voice has a tone, a key, a knock or a step has none: of the last
     * TONE_WITHIN frames this many must have had one before a voice begins.
     * Three are enough for the short vowel of "Stop.".
     */
    const val TONE = 0.7
    const val TONE_FRAMES = 3
    const val TONE_WITHIN = 12

    /**
     * What rings after a knock fades away, a voice's tone is its loudest part: a
     * tone counts while it is at most this far below the loudest of them.
     */
    const val TONE_BELOW = 15.0

    /**
     * Over Loore's voice any tone and any whisper is sent, because a word that is
     * missed there can't stop it, and an "okay" that the transcription makes of a
     * knock lets it go on. Only a voice that is sure, with this many tones that
     * count, makes it quieter, or wait.
     */
    const val SURE_FRAMES = 5

    /** Without a tone for this long it has ended, however loud it is. */
    const val TONELESS_MS = 600.0

    /**
     * Somebody who whispers has no tone either: loud for this many of the last
     * WHISPER_WITHIN frames, they count all the same (over Loore's voice as one
     * that is not sure).
     */
    const val WHISPER_FRAMES = 42
    const val WHISPER_WITHIN = 60

    /**
     * A whisper that is known is sent from its first sound, a few words that were
     * too short to be known included, but at most from so long ago.
     */
    const val WHISPER_KEPT_MS = 4000.0

    /** The lowest of a noise lies a little below its middle. */
    const val LOWEST = 2.0

    /** As quiet as nothing. */
    const val NOTHING = -100.0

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
 * period later, for the periods of voices. Speech has 0.9 and more in its vowels;
 * keys, knocks, breath and water stay below 0.6 but for moments. A rumble is like
 * itself a moment later, too: only what became unlike itself in between has a
 * period. Voices from 75 to 400 Hz are looked for in the last 40 ms, so that a
 * short vowel is enough, deeper ones down to 45 Hz in 60 ms.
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
        return maxOf(toneIn(2 * CallVoice.FRAME / STEP, 20, 107), toneIn(SPAN, 107, 178))
    }

    /** In the newest [within] of the kept samples, for periods [from] to [to]. */
    private fun toneIn(within: Int, from: Int, to: Int): Double {
        val start = SPAN - within
        var sum = 0.0
        for (i in start until SPAN) sum += kept[i]
        val middle = sum / within
        val n = within - to
        var own = 0.0
        for (i in start until start + n) own += (kept[i] - middle) * (kept[i] - middle)
        var best = 0.0
        var isUnlike = false
        for (later in 2 until to) {
            var both = 0.0
            var other = 0.0
            for (i in start until start + n) {
                val b = kept[i + later] - middle
                both += (kept[i] - middle) * b
                other += b * b
            }
            val like = both / sqrt(own * other + 1)
            isUnlike = isUnlike || like < UNLIKE
            if (isUnlike && later >= from) best = maxOf(best, like)
        }
        return best
    }

    private companion object {
        const val STEP = 3 // compared at 8 kHz
        const val UNLIKE = 0.3
        const val SPAN = 3 * CallVoice.FRAME / STEP
    }
}

class CallVoiceDetector {
    /**
     * The voice began or ended; `since`: how long ago, in ms. When it began, also
     * `from`: how long ago the sound did that it began with, for what is sent (an
     * "s", or the keys before it); and whether it is `sure`. A voice that becomes
     * sure later is said once more.
     */
    data class Change(val voice: Boolean, val since: Double, val from: Double = 0.0, val sure: Boolean = false)

    var room: Double? = null
        private set
    var voice = false
        private set

    /** The loudest part of Loore's own voice in the microphone, slowly forgotten. */
    var leak = CallVoice.NOTHING
        private set

    /** Of the last voice that was sure over Loore's. */
    var loudest = CallVoice.NOTHING
        private set
    private val alone = ArrayDeque<Double>() // as `recent`, but none from while Loore spoke
    private var sinceLoore = Int.MAX_VALUE // frames
    private val strong = ArrayDeque<Boolean>() // whether each of `tones` was above the leak
    private val recent = ArrayDeque<Double>() // the levels of the last WINDOW_MS, smoothed
    private val raw = ArrayDeque<Double>()
    private val above = ArrayDeque<Boolean>()
    private var quiet = 0
    private val louds = ArrayDeque<Boolean>() // whether each frame since the last voice was loud
    private val levels = ArrayDeque<Double>() // the level of each of the last TONE_WITHIN frames
    private val tones = ArrayDeque<Int>() // 0: no tone, 1: what may ring after a knock, 2: a clear one
    private var toneless = 0 // frames since the last tone
    private var whispers = false
    private var isSure = false
    private var isLoore = false

    private fun <T> ArrayDeque<T>.push(value: T, most: Int) {
        addLast(value)
        while (size > most) removeFirst()
    }

    private fun learn(level: Double): Double {
        val before = room
        if (before == null) {
            alone.addLast(level)
            return level.coerceIn(-75.0, -45.0)
        }
        sinceLoore = if (isLoore) 0 else minOf(sinceLoore, Int.MAX_VALUE - 1) + 1
        if (sinceLoore <= CallVoice.frames(CallVoice.RECOVER_MS)) return before
        alone.push(level, CallVoice.frames(CallVoice.WINDOW_MS))
        val goal = alone.min() + CallVoice.LOWEST
        return if (goal < before) {
            before + (goal - before) * 0.2
        } else {
            before + minOf(goal - before, CallVoice.LEARN_UP * CallVoice.FRAME_MS / 1000)
        }
    }

    /**
     * What a voice has to stand out from now. While Loore speaks the learned room can't come
     * down, though a fan may have stopped or the microphone may be turned down: the quietest
     * of the last seconds counts then, or words would not be sent before Loore has finished.
     * (That a leak stands out from it, too, is what the leak is learned for.)
     */
    private val floor: Double
        get() {
            val room = room ?: return CallVoice.NOTHING
            if (sinceLoore > CallVoice.frames(CallVoice.RECOVER_MS)) return room
            return minOf(room, (recent.minOrNull() ?: room) + CallVoice.LOWEST)
        }

    /** Over Loore's voice, a voice that is sure is this loud. */
    val needed: Double
        get() = if (isLoore) {
            maxOf(floor + CallVoice.ABOVE_ROOM + CallVoice.OVER_LOORE, leak + CallVoice.OVER_LEAK)
        } else {
            CallVoice.NOTHING
        }

    private fun learnLeak(level: Double) {
        if (!isLoore) return
        if (level <= leak) {
            leak = maxOf(CallVoice.NOTHING, leak - CallVoice.FORGET_LEAK * CallVoice.FRAME_MS / 1000)
        } else if (level < needed) {
            // Louder than that is somebody else, or [lessSensitive] says so. Slowly: a
            // person's syllables pass here, too, on their way up.
            leak = minOf(CallVoice.LEAK_MOST, level, leak + CallVoice.LEARN_LEAK * CallVoice.FRAME_MS / 1000)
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

    /** Since the first loud frame before which nothing was for 0.1 s; a whisper has longer gaps. */
    private fun framesSinceFirstLoud(isWhisper: Boolean): Int {
        var since = 0
        var gap = 0
        while (since + gap < louds.size && (gap < 5 || isWhisper)) {
            if (louds[louds.size - 1 - since - gap]) {
                since += gap + 1
                gap = 0
            } else {
                gap += 1
            }
        }
        return since
    }

    private fun takeTone(level: Double, isTone: Boolean, isStrong: Boolean) {
        strong.push(isStrong, CallVoice.TONE_WITHIN)
        levels.push(level, CallVoice.TONE_WITHIN)
        val isClear = level >= levels.max() - CallVoice.TONE_BELOW
        tones.push(if (!isTone) 0 else if (isClear) 2 else 1, CallVoice.TONE_WITHIN)
    }

    private fun countTones(least: Int) = tones.count { it >= least }
    private val isLouderThanLeak: Boolean
        get() = tones.indices.count { tones[it] == 2 && strong[it] } >= CallVoice.OVER_LEAK_FRAMES
    private val framesSinceTone: Int get() = tones.size - tones.indexOfFirst { it > 0 }

    private fun end() {
        voice = false
        above.clear()
        levels.clear()
        tones.clear()
        strong.clear()
    }

    /** One frame's level and tone. Answers null, or that the voice began, became sure, or ended. */
    fun push(level: Double, tone: Double = 1.0): Change? {
        raw.push(level, 3)
        val smooth = raw.sum() / raw.size
        recent.push(smooth, CallVoice.frames(CallVoice.WINDOW_MS))
        val room = learn(smooth)
        this.room = room
        val floor = floor
        // What is sent for its words does not depend on the leak: a soft word over Loore's
        // voice still counts by what it says.
        val more = if (isLoore) CallVoice.OVER_LOORE else 0.0
        takeTone(
            level, tone >= CallVoice.TONE && smooth > floor + CallVoice.STILL_ABOVE + more, isStrong = smooth >= needed,
        )
        val hasSureTone = countTones(2) >= CallVoice.SURE_FRAMES && isLouderThanLeak
        learnLeak(smooth)
        if (voice && isSure && isLoore) loudest = maxOf(loudest, smooth)

        if (!voice) {
            val least = recent.takeLast(CallVoice.frames(CallVoice.RISE_MS)).min()
            val risen = smooth - least >= CallVoice.RISE
            fun isOver(x: Double) = x > floor + CallVoice.ABOVE_ROOM + more && x > CallVoice.FAINTEST
            val loud = isOver(smooth)
            above.push(loud && (risen || above.any { it }), 5)
            val isLoud = above.count { it } >= CallVoice.BEGIN_FRAMES
            // Not smoothed: that would make a key longer.
            louds.push(isOver(level), CallVoice.frames(CallVoice.WHISPER_KEPT_MS))
            val hasTone = countTones(if (isLoore) 1 else 2) >= CallVoice.TONE_FRAMES
            val lately = louds.takeLast(CallVoice.WHISPER_WITHIN)
            val isWhisper = !hasTone && lately.count { it } >= CallVoice.WHISPER_FRAMES
            if (!isLoud || !(hasTone || isWhisper)) return null
            voice = true
            whispers = isWhisper
            isSure = !isLoore || hasSureTone
            if (isSure && isLoore) loudest = smooth
            quiet = 0
            toneless = 0
            val from = framesSinceFirstLoud(isWhisper)
            louds.clear()
            val since = if (isWhisper) lately.size - lately.indexOf(true) else framesSinceTone
            return Change(true, long(since), long(from), isSure)
        }
        if (!isSure && hasSureTone) {
            isSure = true
            if (isLoore) loudest = smooth
            return Change(true, framesSinceTone * CallVoice.FRAME_MS, 0.0, true)
        }
        if (isSteady) {
            this.room = smooth
            end()
            return Change(false, CallVoice.STEADY_MS)
        }
        // One that is sure ends with what is above the leak, or the leak would keep it on.
        val lasts = maxOf(
            floor + CallVoice.STILL_ABOVE + more, if (isSure && isLoore) leak + CallVoice.STILL_OVER_LEAK else CallVoice.NOTHING,
        )
        quiet = if (smooth < lasts) quiet + 1 else 0
        toneless = if (tone >= CallVoice.TONE || whispers) 0 else toneless + 1
        val isOver = quiet >= CallVoice.frames(CallVoice.END_MS)
        if (!isOver && toneless < CallVoice.frames(CallVoice.TONELESS_MS)) return null
        end()
        return Change(false, if (isOver) CallVoice.END_MS else CallVoice.TONELESS_MS)
    }

    private fun long(frames: Int) = maxOf(CallVoice.BEGIN_FRAMES + 1, frames) * CallVoice.FRAME_MS

    /** Loore's voice is heard in the room now. */
    fun loore(on: Boolean) {
        isLoore = on
    }

    /**
     * Whether that is from a loudspeaker that is known to leak. To be said when the
     * conversation begins and when the place changes, not in between: what was learned of
     * the leak is forgotten each time.
     */
    fun leaks(on: Boolean) {
        leak = if (on) CallVoice.LEAK_AT_FIRST else CallVoice.NOTHING
        loudest = CallVoice.NOTHING
    }

    /** Its own voice, or a noise, was taken for the person's. */
    fun lessSensitive() {
        if (loudest > leak) leak = minOf(CallVoice.LEAK_MOST, loudest, leak + CallVoice.OVER_LOORE_STEP)
        loudest = CallVoice.NOTHING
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
        levels.clear()
        tones.clear()
        strong.clear()
        recent.clear()
        room?.let { recent.addLast(it - CallVoice.LOWEST) }
        alone.clear()
        alone.addAll(recent)
    }

    /** That it is a voice: over Loore's it may be a key or a whisper, too. */
    val sure: Boolean get() = voice && isSure

    /** For how long (ms) it has been quiet though the voice has not ended yet. */
    val dip: Double get() = if (voice) quiet * CallVoice.FRAME_MS else 0.0
}

/**
 * Which frames are sent: from 0.4 s before the voice began until 0.5 s after it,
 * or until the segment is closed. No silence is sent, and no frame twice. A voice
 * is known only a while after it began (the detector's `from`; a whisper more
 * than a second), so that much more is kept.
 * [after] counts from the detector's "ended", 200 ms after the voice.
 */
class CallGate<Frame>(private val before: Double = 400.0, private val after: Double = 300.0) {
    private val kept = ArrayDeque<Frame>()
    private var left = 0
    private val longest = CallVoice.frames(before + CallVoice.WHISPER_KEPT_MS)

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
