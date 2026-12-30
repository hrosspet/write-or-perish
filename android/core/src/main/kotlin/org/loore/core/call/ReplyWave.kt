package org.loore.core.call

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlin.math.abs
import kotlin.math.floor

/**
 * The line of a reply that is played from files on the Voice screen, on an account that
 * speaks live (docs/LIVE-CALL.md, "Android"). The sound itself is never led through
 * here. Each file is read a second time into the points that the live line has, one
 * file at a time and only a little ahead, and they are drawn by the player's own place
 * in the file. Nothing is drawn here (`CallLine`).
 */
class ReplyWave(
    private val time: CallTime,
    /** The player's files, in their order. */
    private val files: () -> List<String>,
    /** The account speaks live: replies have this line in place of the pulse. */
    val isOn: () -> Boolean = { true },
    /** What sounds now, also for the line; null: nothing does. */
    private val sounding: () -> Sounding?,
    /** Reads a file once more; its points ([pointsOf]), or null when they can't be had. */
    private val read: (file: String, done: (FloatArray?) -> Unit) -> Unit,
) : LineSound {
    /** The file [index] at [ms] of it, played [rate] times as fast. */
    data class Sounding(val index: Int, val ms: Double, val rate: Float = 1f)

    private val points = HashMap<String, FloatArray>()
    private val asked = HashSet<String>()
    private var reading: String? = null

    /** Grows with every file that was read, or could not be: then [isKnown] and [hasFailed] may answer anew. */
    val known: StateFlow<Int> get() = _known.asStateFlow()
    private val _known = MutableStateFlow(0)

    private val values = FloatArray(CallWave.POINTS)
    private val valueAt = LongArray(CallWave.POINTS) { -1 }
    private val taken = LongArray(2) { Long.MIN_VALUE / 2 } // the newest high and low point that is written
    private var drawn: Long? = null
    private var shown: Double? = null

    override val now: Double get() = time.now

    /**
     * Reads what is needed next: the file [index] that plays, then those after it, up to
     * [AHEAD]. A long reply has many. Those that are gone are forgotten.
     */
    fun prepare(index: Int) {
        val files = files()
        points.keys.retainAll(files.toSet())
        asked.retainAll(files.toSet())
        if (reading in files) return
        val next = files.drop(index).take(1 + AHEAD).firstOrNull { it !in asked } ?: return
        asked += next
        reading = next
        read(next) { of ->
            if (reading == next) reading = null
            if (of != null && of.isNotEmpty() && next in asked) points[next] = of
            _known.value += 1
        }
    }

    /** Whether something of this reply is read. */
    fun isKnown(): Boolean = files().any(points::containsKey)

    /** The file [index] can't be read: a line would lie flat while Loore speaks. */
    fun hasFailed(index: Int): Boolean =
        files().getOrNull(index)?.let { it in asked && it != reading && it !in points } == true

    /** The line takes the pulse's place now, and the pulse goes out ahead of it. */
    fun begin() {
        shown = time.now
        drawn = moment(time.now) - 1
        valueAt.fill(-1)
        taken.fill(Long.MIN_VALUE / 2)
    }

    fun forget() {
        points.clear()
        asked.clear()
        reading = null
    }

    private fun moment(time: Double): Long = floor(time / CallWave.POINT_MS).toLong()

    override fun shownAt(): Double = shown ?: time.now.also { shown = it }

    override fun look(): Long {
        val now = moment(time.now)
        val from = maxOf(drawn?.let { it + 1 } ?: now, now - CallWave.POINTS + 1)
        if (from <= now) {
            val sounds = sounding()
            val files = files()
            for (at in from..now) {
                val slot = Math.floorMod(at, CallWave.POINTS)
                values[slot] = sounds?.let { value(it, files, at, time.now - at * CallWave.POINT_MS) } ?: 0f
                valueAt[slot] = at
            }
        }
        drawn = now
        return now
    }

    /**
     * What sounded [ago] ms ago, for the moment [at]: high and low take turns by the
     * moment, wherever in the file it is. Played faster, a moment covers several points,
     * and the highest of them counts.
     */
    private fun value(sounds: Sounding, files: List<String>, at: Long, ago: Double): Float {
        val turn = Math.floorMod(at, 2)
        val last = floor((sounds.ms - ago * sounds.rate) / CallWave.POINT_MS).toLong()
        val newest = last - Math.floorMod(last - turn, 2)
        // From the last one of this turn on, so that none is left out; not when it was moved.
        val from = (taken[turn] + 2).takeIf { it <= newest && newest - it <= 2 * sounds.rate } ?: newest
        taken[turn] = newest
        var value = 0f
        for (i in from..newest step 2) {
            val point = pointOf(files, sounds.index, i)
            if (abs(point) > abs(value)) value = point
        }
        return value
    }

    /** Before a file's first point stands the end of the file before it. */
    private fun pointOf(files: List<String>, index: Int, i: Long): Float {
        val of = files.getOrNull(if (i < 0) index - 1 else index)?.let(points::get) ?: return 0f
        val at = if (i < 0) of.size + i else i
        return if (at in of.indices) of[at.toInt()] else 0f
    }

    override fun point(moment: Long): CallWave.Point {
        val slot = Math.floorMod(moment, CallWave.POINTS)
        val value = if (valueAt[slot] == moment) values[slot] else 0f
        return if (abs(value) > CallWave.SILENT) CallWave.Point(CallWave.Who.LOORE, value) else CallWave.Point(null, 0f)
    }

    /**
     * A file's points: for each [CallWave.POINT_MS] of its sound by turns the highest and
     * the lowest sample. The sound comes in pieces and is let go of at once: a long reply is
     * minutes long.
     */
    class Points(rate: Int) {
        private val each = rate * CallWave.POINT_MS / 1000
        private var samples = 0L
        private var values = FloatArray(512)
        private var count = 0

        fun add(piece: FloatArray) {
            for (sample in piece) {
                val i = (samples++ / each).toInt()
                if (i == values.size) values = values.copyOf(2 * i)
                count = i + 1
                if (if (i % 2 == 0) sample > values[i] else sample < values[i]) values[i] = sample
            }
        }

        fun all(): FloatArray = values.copyOf(count)
    }

    companion object {
        /** So many files after the one that plays are read ahead (as on the web). A piece is some seconds long. */
        const val AHEAD = 1

        fun pointsOf(samples: FloatArray, rate: Int = CallVoice.RATE): FloatArray = Points(rate).apply { add(samples) }.all()
    }
}
