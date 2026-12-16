package org.loore.core.audio

/** One chapter of the queue (web `AudioContext` chapters: `{title, start_time, chunk_index}`). */
data class QueueChapter(
    val title: String,
    /** Chunk the chapter starts at (null for a merged single file). */
    val chunkIndex: Int?,
    /** Fallback start in seconds (single-file chapters from `/tts-chapters`). */
    val startTime: Double,
)

/** Where a cumulative time falls in the queue. */
data class QueueSpot(val index: Int, val offset: Double, val atEnd: Boolean)

/**
 * The queue's time maths (web `seekToCumulativeTime`, `chapterStartTime`;
 * port of the iPhone's `ChunkQueueMath`), pure so it is unit-tested.
 */
data class ChunkQueueMath(val durations: List<Double>) {
    val total: Double get() = durations.sum()

    /** Cumulative start of chunk [index]. */
    fun start(index: Int): Double = durations.take(index.coerceIn(0, durations.size)).sum()

    /** Cumulative position of [offset] seconds into chunk [index]. */
    fun cumulative(index: Int, offset: Double): Double = start(index) + maxOf(0.0, offset)

    /**
     * Where cumulative time [t] falls: the chunk and the offset inside it.
     * Times past the end, or within 0.1 s of it, land at the end of the last
     * chunk with [QueueSpot.atEnd] (the web then only shows the end).
     */
    fun locate(t: Double): QueueSpot? {
        if (durations.isEmpty()) return null
        val clamped = maxOf(0.0, t)
        val last = durations.size - 1
        if (clamped >= total - 0.1) return QueueSpot(last, durations[last], true)
        var acc = 0.0
        for ((i, d) in durations.withIndex()) {
            if (clamped < acc + d) return QueueSpot(i, clamped - acc, false)
            acc += d
        }
        return QueueSpot(last, durations[last], true)
    }

    /** Start of a chapter: its chunk's live cumulative start when it has one, else its stored start. */
    fun chapterStart(chapter: QueueChapter): Double {
        val index = chapter.chunkIndex
        return if (index != null && index < durations.size) start(index) else chapter.startTime
    }

    /** Index of the chapter playing at [t] (the last one starting at or before it). */
    fun chapterIndex(t: Double, chapters: List<QueueChapter>): Int? {
        if (chapters.isEmpty()) return null
        var found: Int? = null
        for ((i, c) in chapters.withIndex()) if (chapterStart(c) <= t + 0.01) found = i
        return found ?: 0
    }
}

/** `m:ss` (web `formatTime`); `00:00` for the recording timer (web `formatDuration`). */
object AudioTimeFormat {
    fun clock(seconds: Double): String {
        if (!seconds.isFinite() || seconds < 0) return "0:00"
        val s = seconds.toInt()
        return "${s / 60}:${"%02d".format(s % 60)}"
    }

    fun recording(seconds: Double): String {
        if (!seconds.isFinite() || seconds < 0) return "00:00"
        val s = seconds.toInt()
        return "%02d:%02d".format(s / 60, s % 60)
    }
}
