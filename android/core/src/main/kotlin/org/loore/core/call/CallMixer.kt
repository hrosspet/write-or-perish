package org.loore.core.call

import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Loore's voice as samples: the parts of a reply one after the other without a
 * gap, quieter, waiting and silent within 40 ms, and exact to the sample about
 * how much of it was heard. The phone's audio thread takes from it ([render]),
 * or in tests and the emulator a clock does. While nobody takes (a phone call, a
 * new place for the sound) nothing passes, so the voice goes on where it stopped.
 *
 * [uptime]: seconds that never go back.
 */
class CallMixer(private val uptime: () -> Double = { System.nanoTime() / 1e9 }) {
    private class Part(val samples: FloatArray) {
        /** On the mixer's own time line: when its first sample went out. */
        var startsAt: Long? = null
    }

    private class Place(val part: Int, val at: Int)

    private class Voice(val parts: ArrayList<Part> = ArrayList()) {
        var part = 0
        var at = 0
        var gain = 1f
        var target = 1f
        var isBegun = false

        /** When its last sound went out. */
        var lastAt: Long? = null

        /** Where it waits: the part, and the sample of it that was heard last. */
        var held: Place? = null

        /** The same voice, going its own way from here. */
        fun copy(): Voice {
            val from = this
            return Voice(ArrayList(parts)).apply {
                part = from.part
                at = from.at
                gain = from.gain
                target = from.target
                isBegun = from.isBegun
                lastAt = from.lastAt
            }
        }
    }

    private val lock = Any()
    private var current = Voice()
    private val leaving = ArrayList<Voice>() // silenced, on their way to nothing
    private var time = 0L // samples that went out, silence too
    private var takenAt = 0.0 // the phone's time then
    private val ring = FloatArray(1 shl 15)
    private var latencySeconds = 0.0

    /** From leaving here to being heard, in seconds. */
    var latency: Double
        get() = synchronized(lock) { latencySeconds }
        set(value) = synchronized(lock) { latencySeconds = value.coerceIn(0.0, 1.0) }

    // Filling it

    /** The next part of the reply. Empty: one that could not be loaded. */
    fun add(samples: FloatArray) = synchronized(lock) { current.parts += Part(samples) }

    fun begin() = synchronized(lock) { current.isBegun = true }

    fun fade(gain: Float) = synchronized(lock) { current.target = gain }

    /** The voice stops, and what is added next is another one. */
    fun silence() = synchronized(lock) {
        fadeOut()
        current = Voice()
    }

    /** What still sounds goes on for the 40 ms of its way to nothing. */
    private fun fadeOut() {
        if (current.held != null || current.lastAt == null || current.part >= current.parts.size) return
        leaving += current.copy().apply { target = 0f }
    }

    /** The voice waits where it is. Nothing happens when nothing of it was heard. */
    fun hold() = synchronized(lock) {
        if (current.held != null) return@synchronized
        val place = place() ?: return@synchronized
        fadeOut()
        current.held = place
    }

    val isHeld: Boolean get() = synchronized(lock) { current.held != null }

    /** The voice that waited goes on, from the last pause between two words. */
    fun goOn() = synchronized(lock) {
        val held = current.held ?: return@synchronized
        val samples = current.parts[held.part].samples
        val at = if (held.at < samples.size) goOnFrom(samples, held.at) else samples.size
        current.held = null
        current.part = held.part
        current.at = at
        current.gain = 1f
        current.target = 1f
        // As if it had been played from its beginning without a break. New
        // objects: the voice that is on its way to nothing keeps the old ones.
        current.parts[held.part] = Part(samples).apply { startsAt = time - at }
        for (later in held.part + 1 until current.parts.size) {
            current.parts[later] = Part(current.parts[later].samples)
        }
    }

    // How far it has come

    /** The place on the time line that is heard now. */
    private fun heardNow(): Double {
        // Between two takings time goes on, but not beyond the next one.
        val since = (uptime() - takenAt).coerceIn(0.0, BETWEEN)
        return time + (since - latencySeconds) * RATE
    }

    fun position(): CallPosition? = synchronized(lock) {
        val place = current.held ?: place() ?: return@synchronized null
        val count = current.parts[place.part].samples.size
        CallPosition(place.part, if (count == 0) 1.0 else place.at.toDouble() / count)
    }

    /** The part that is heard now, and the sample of it. */
    private fun place(): Place? {
        if (!current.isBegun) return null
        val at = heardNow()
        val part = current.parts.indexOfLast { part -> part.startsAt?.let { it <= at } ?: false }
        if (part < 0) return null
        val startsAt = current.parts[part].startsAt ?: return null
        return Place(part, minOf(current.parts[part].samples.size, (at.toLong() - startsAt).toInt()))
    }

    /** Whether its sound is in the room now (and shortly after). */
    val isSounding: Boolean
        get() = synchronized(lock) { current.lastAt?.let { heardNow() < it + AFTER * RATE } ?: false }

    /** Whether something of it was heard. */
    val isOut: Boolean
        get() = synchronized(lock) {
            val at = heardNow()
            current.parts.any { part -> part.samples.isNotEmpty() && (part.startsAt?.let { it <= at } ?: false) }
        }

    /** How many parts were heard to their end. */
    val partsHeard: Int
        get() = synchronized(lock) {
            val at = heardNow()
            // While it waits the time goes on, but not the part it waits in.
            current.parts.take(current.held?.part ?: current.parts.size)
                .takeWhile { part -> part.startsAt?.let { it + part.samples.size <= at } ?: false }.size
        }

    /** The last `count` samples that were heard. Nothing when nobody takes them. */
    fun latest(count: Int): FloatArray = synchronized(lock) {
        if (uptime() - takenAt >= 0.2) return@synchronized FloatArray(count)
        val end = heardNow().toLong()
        FloatArray(count) { i ->
            val at = end - count + i
            if (at < 0 || at >= time || at < time - ring.size) 0f else ring[(at and (ring.size - 1L)).toInt()]
        }
    }

    // Taking from it (the audio thread)

    /** The next `count` samples to be heard, into the beginning of `out`. */
    fun render(out: FloatArray, count: Int = out.size) = synchronized(lock) {
        out.fill(0f, 0, count)
        if (current.isBegun && current.held == null) play(current, out, count)
        if (leaving.isNotEmpty()) {
            leaving.forEach { play(it, out, count) }
            leaving.removeAll { it.gain == 0f || it.part >= it.parts.size }
        }
        for (i in 0 until count) ring[((time + i) and (ring.size - 1L)).toInt()] = out[i]
        time += count
        takenAt = uptime()
    }

    private fun play(voice: Voice, out: FloatArray, count: Int) {
        val step = (1 / (FADE_SECONDS * RATE)).toFloat()
        var i = 0
        while (voice.part < voice.parts.size) {
            val part = voice.parts[voice.part]
            if (part.startsAt == null) part.startsAt = time + i
            val samples = part.samples
            while (i < count && voice.at < samples.size) {
                if (voice.gain != voice.target) {
                    voice.gain = if (voice.gain < voice.target) {
                        minOf(voice.target, voice.gain + step)
                    } else {
                        maxOf(voice.target, voice.gain - step)
                    }
                }
                out[i] += samples[voice.at] * voice.gain
                voice.at += 1
                i += 1
            }
            if (samples.isNotEmpty()) voice.lastAt = time + i
            if (voice.at < samples.size) return
            voice.part += 1
            voice.at = 0
            // The next part goes on at once, so that no gap is heard between them.
        }
    }

    companion object {
        const val RATE = CallVoice.RATE.toDouble()

        /** 40 ms: a voice that is cut at once clicks. */
        const val FADE_SECONDS = 0.04

        /** How loud it is while the person makes a sound (INTRODUCED HEURISTIC, the web's). */
        const val QUIET = 0.22f

        /** Sound is still in the room for a moment. */
        const val AFTER = 0.3
        private const val BETWEEN = 0.03

        // INTRODUCED HEURISTICS (the web's): after it was held the voice begins again
        // at the shortest pause between two words that it finds this far back.
        const val BACK_SECONDS = 1.2
        const val BACK_LEAST = 0.1
        const val GAP_SECONDS = 0.04

        /**
         * Where to begin again after the voice was held at `at` (a sample): at
         * the quietest moment shortly before.
         */
        fun goOnFrom(samples: FloatArray, at: Int): Int {
            val size = (GAP_SECONDS * RATE).roundToInt()
            val last = at - (BACK_LEAST * RATE).toInt() - size
            var from = maxOf(0, at - (BACK_SECONDS * RATE).toInt())
            if (last <= from) return from
            var least = Float.POSITIVE_INFINITY
            for (i in from..last step size / 2) {
                var sum = 0f
                for (k in i until minOf(i + size, samples.size)) sum += abs(samples[k])
                if (sum <= least) {
                    least = sum
                    from = i
                }
            }
            return from + size / 2
        }

        // INTRODUCED HEURISTICS (the web's): -48 dB is silence; so much stays before
        // the first sound.
        const val SILENT_BELOW = 0.004f
        const val KEEP_BEFORE = 0.03

        /**
         * The samples of silence before the first sound, less a little: speech
         * files begin with up to a third of a second of it.
         */
        fun silenceBefore(samples: FloatArray): Int {
            for (i in 0 until minOf(samples.size, CallVoice.RATE)) {
                if (abs(samples[i]) > SILENT_BELOW) return maxOf(0, i - (KEEP_BEFORE * RATE).toInt())
            }
            return 0
        }
    }
}
