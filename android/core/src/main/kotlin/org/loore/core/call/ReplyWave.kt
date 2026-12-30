package org.loore.core.call

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlin.math.abs
import kotlin.math.floor

/**
 * The line of a reply that is played from files on the Voice screen, on an account that
 * speaks live (docs/LIVE-CALL.md, "Android"). The sound itself is never led through
 * here. Each file is read a second time into the points that the live line has, when it
 * plays, and they are drawn by the player's own place in the file. Nothing is drawn here
 * (`CallLine`).
 */
class ReplyWave(
    private val time: CallTime,
    /** The player's files, in their order. */
    private val files: () -> List<String>,
    /** The account speaks live: replies have this line in place of the pulse. */
    val isOn: () -> Boolean = { true },
    /** The sound comes first: whether the player has all of the file it plays, and that is this one. */
    private val hasAll: (index: Int) -> Boolean = { true },
    /** What sounds now, also for the line; null: nothing does. */
    private val sounding: () -> Sounding?,
    /** Reads a file once more: its points ([pointsOf]), or null when they can't be had. The answer breaks it off. */
    private val read: (file: String, done: (FloatArray?) -> Unit) -> () -> Unit,
) : LineSound {
    /** The file [index] at [ms] of it, played [rate] times as fast. */
    data class Sounding(val index: Int, val ms: Double, val rate: Float = 1f)

    private val points = HashMap<String, FloatArray>()
    private val asked = HashSet<String>()

    private class Reading(val file: String) {
        var breakOff: () -> Unit = {}
    }

    private var reading: Reading? = null

    // For how long the file that plays has sounded without its points, in ms.
    private var unread: String? = null
    private var unreadFor = 0.0
    private var lookedAt = 0.0

    /** Grows when [needsPulse] may answer anew. */
    val known: StateFlow<Int> get() = _known.asStateFlow()
    private val _known = MutableStateFlow(0)

    private val values = FloatArray(CallWave.POINTS)
    private val valueAt = LongArray(CallWave.POINTS) { -1 }
    private val taken = LongArray(2) { Long.MIN_VALUE / 2 } // the newest high and low point that is written
    private var drawn: Long? = null
    private var shown: Double? = null

    override val now: Double get() = time.now

    /**
     * Reads the file [index] that plays, once the player has all of it, and none ahead: on
     * a slow connection that would keep Loore silent between two pieces. What is still
     * being read when the player needs the connection again, or has gone on, is broken
     * off. Asked again and again while the reply is on the screen.
     */
    fun prepare(index: Int) {
        val files = files()
        points.keys.retainAll(files.toSet())
        asked.retainAll(files.toSet())
        val file = files.getOrNull(index)
        count(file, index)
        val mayRead = file != null && hasAll(index)
        reading?.let {
            if (mayRead && it.file == file) return
            it.breakOff()
            asked -= it.file
            reading = null
        }
        if (file == null || !mayRead || !asked.add(file)) return
        val mine = Reading(file)
        reading = mine
        mine.breakOff = read(file) { of ->
            if (reading === mine) {
                reading = null
                if (of != null && of.isNotEmpty()) points[file] = of
                _known.value += 1
            }
        }
    }

    private fun count(file: String?, index: Int) {
        val now = time.now
        val passed = minOf(now - lookedAt, LONGEST_LOOK_MS)
        lookedAt = now
        if (file != unread) {
            unread = file
            unreadFor = 0.0
        }
        if (file == null || file in points || sounding()?.index != index) return
        val before = takesLong
        unreadFor += passed
        if (takesLong != before) _known.value += 1
    }

    private val takesLong: Boolean get() = unreadFor >= if (isKnown) LATER_REST_MS else FIRST_REST_MS

    /** Something of this reply is read. */
    private val isKnown: Boolean get() = files().any(points::containsKey)

    /**
     * Whether the pulse has to stand where the line would lie flat while Loore speaks: the
     * file [index] can't be read, or has sounded for too long without its points.
     */
    fun needsPulse(index: Int): Boolean {
        val file = files().getOrNull(index) ?: return false
        if (file in points) return false
        return (file in asked && reading?.file != file) || (file == unread && takesLong)
    }

    /** The line takes the pulse's place now, and the pulse goes out ahead of it. */
    fun begin() {
        shown = time.now
        drawn = moment(time.now) - 1
        valueAt.fill(-1)
        taken.fill(Long.MIN_VALUE / 2)
    }

    fun forget() {
        reading?.breakOff?.invoke()
        reading = null
        points.clear()
        asked.clear()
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
        // INTRODUCED HEURISTICS (the web's): so long of its sound a piece may lie flat while
        // it isn't read, the first one of a reply and a later one.
        const val FIRST_REST_MS = 700.0
        const val LATER_REST_MS = 3000.0

        /** Between two looks no more than this counts: the screen was off. */
        private const val LONGEST_LOOK_MS = 500.0

        fun pointsOf(samples: FloatArray, rate: Int = CallVoice.RATE): FloatArray = Points(rate).apply { add(samples) }.all()
    }
}
