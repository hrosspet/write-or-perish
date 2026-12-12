package org.loore.core.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The queue's time maths (port of the iPhone's `ChunkQueueMathTests`). */
class ChunkQueueMathTest {
    private val math = ChunkQueueMath(listOf(10.0, 5.0, 20.0))

    @Test
    fun cumulativeStartsAndTotal() {
        assertEquals(35.0, math.total, 0.0)
        assertEquals(0.0, math.start(0), 0.0)
        assertEquals(10.0, math.start(1), 0.0)
        assertEquals(15.0, math.start(2), 0.0)
        assertEquals(35.0, math.start(3), 0.0)
        assertEquals(19.5, math.cumulative(2, 4.5), 0.0)
    }

    @Test
    fun locateAcrossChunks() {
        var spot = math.locate(0.0)!!
        assertEquals(0, spot.index); assertEquals(0.0, spot.offset, 0.0); assertFalse(spot.atEnd)
        spot = math.locate(12.0)!!
        assertEquals(1, spot.index); assertEquals(2.0, spot.offset, 1e-9)
        spot = math.locate(15.0)!!
        assertEquals(2, spot.index); assertEquals(0.0, spot.offset, 1e-9)
        spot = math.locate(-3.0)!!
        assertEquals(0, spot.index); assertEquals(0.0, spot.offset, 0.0)
        // Within 0.1 s of the end, or past it: the end.
        spot = math.locate(34.95)!!
        assertTrue(spot.atEnd); assertEquals(2, spot.index)
        assertTrue(math.locate(99.0)!!.atEnd)
        assertNull(ChunkQueueMath(emptyList()).locate(1.0))
    }

    @Test
    fun chapterStartsFollowLiveDurations() {
        val chapters = listOf(QueueChapter("I", 0, 0.0), QueueChapter("II", 2, 99.0), QueueChapter("file", null, 7.0))
        assertEquals("chunk-anchored: the live cumulative start", 15.0, math.chapterStart(chapters[1]), 0.0)
        assertEquals("single-file chapter: its stored start", 7.0, math.chapterStart(chapters[2]), 0.0)
        assertEquals(0, math.chapterIndex(3.0, chapters.take(2)))
        assertEquals(1, math.chapterIndex(15.0, chapters.take(2)))
        assertEquals(1, math.chapterIndex(30.0, chapters.take(2)))
        assertNull(math.chapterIndex(3.0, emptyList()))
    }

    @Test
    fun timeFormats() {
        assertEquals("0:00", AudioTimeFormat.clock(0.0))
        assertEquals("1:05", AudioTimeFormat.clock(65.9))
        assertEquals("0:00", AudioTimeFormat.clock(Double.NaN))
        assertEquals("59:59", AudioTimeFormat.recording(3599.0))
        assertEquals("00:07", AudioTimeFormat.recording(7.0))
    }
}
