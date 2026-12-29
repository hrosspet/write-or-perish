package org.loore.core.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The queue's rules (port of the iPhone's `ChunkQueuePlayer` behaviour and
 * `PlaybackFailureTests`), on an engine the test drives.
 */
class ChunkQueueTest {
    private class FakeEngine : QueueEngine {
        override var listener: QueueEngine.Listener? = null
        var urls = mutableListOf<String>()
        var index = 0
        var offset = 0.0
        var playing = false
        var speed = 1f
        val calls = mutableListOf<String>()

        override fun load(urls: List<String>, index: Int, offset: Double) {
            this.urls = urls.toMutableList(); this.index = index; this.offset = offset; calls += "load $index"
        }
        override fun add(url: String) { urls += url; calls += "add" }
        override fun removeAt(index: Int) { urls.removeAt(index); calls += "remove $index" }
        override fun seek(index: Int, offset: Double) { this.index = index; this.offset = offset; calls += "seek $index" }
        override fun play(rate: Float) { playing = true; speed = rate; calls += "play" }
        override fun pause() { playing = false }
        override fun setRate(rate: Float) { speed = rate }
        override fun clear() { urls.clear(); calls += "clear" }
        override fun position(): Pair<Int, Double>? = if (urls.isEmpty()) null else index to offset

        fun end(i: Int, played: Double) {
            index = i + 1
            offset = 0.0
            listener?.event(QueueEngineEvent.Ended(i, played))
        }
    }

    private val engine = FakeEngine()
    private val queue = ChunkQueue(engine)

    @Test
    fun loadPlaysFromTheStartAndFinishesAfterTheLastChunk() {
        var finished = 0
        queue.onFinished = { finished += 1 }
        queue.load(listOf("a", "b"), listOf(10.0, 5.0), title = "Voice", source = ChunkQueue.Source.Voice)
        assertTrue(queue.isPlaying)
        assertTrue(engine.playing)
        assertEquals(15.0, queue.totalDuration, 0.0)
        engine.end(0, 10.0)
        assertEquals(1, queue.currentIndex)
        assertEquals(10.0, queue.cumulativeTime, 0.0)
        engine.end(1, 5.0)
        assertEquals(1, finished)
        assertFalse(queue.isPlaying)
        assertTrue(queue.atEnd)
    }

    @Test
    fun aQueueThatRunsDryWhileGeneratingWaitsAndPlaysTheNextChunkAtOnce() {
        var drained = 0
        var resumed = 0
        queue.onDrained = { drained += 1 }
        queue.onResumedAfterDrain = { resumed += 1 }
        queue.load(listOf("a"), listOf(4.0), "Voice", ChunkQueue.Source.Voice)
        queue.generatingTTS = true
        engine.end(0, 4.0)
        assertTrue(queue.waitingForChunks)
        assertEquals(1, drained)
        assertTrue(queue.append("b", 3.0, chapterTitle = null))
        assertFalse(queue.waitingForChunks)
        assertEquals(1, resumed)
        assertEquals(1, queue.currentIndex)
        assertTrue(engine.playing)
        assertEquals(listOf("a", "b"), engine.urls)
    }

    @Test
    fun theEndOfGenerationWhileWaitingFinishesTheQueue() {
        var finished = 0
        queue.onFinished = { finished += 1 }
        queue.load(listOf("a"), listOf(4.0), "Voice", ChunkQueue.Source.Voice)
        queue.generatingTTS = true
        engine.end(0, 4.0)
        queue.generatingTTS = false
        assertEquals(1, finished)
        assertFalse(queue.waitingForChunks)
    }

    @Test
    fun aUrlIsNeverAddedTwice() {
        queue.load(listOf("a"), listOf(1.0), "x", null)
        assertFalse(queue.append("a", 1.0))
        assertEquals(1, queue.entries.size)
    }

    @Test
    fun chaptersFollowTheirChunks() {
        queue.load(listOf("a"), listOf(10.0), "Voice", ChunkQueue.Source.Voice, chapters = listOf(QueueChapter("First…", 0, 0.0)))
        queue.append("b", 5.0, chapterTitle = "Second…")
        queue.renameChapter(1, "Second chapter")
        assertEquals(listOf("First…", "Second chapter"), queue.chapters.map { it.title })
        queue.seek(12.0)
        assertEquals(1, queue.currentChapterIndex)
        assertEquals(1, engine.index)
        assertEquals(2.0, engine.offset, 1e-9)
    }

    @Test
    fun aSeekToTheEndShowsTheEndAndPlayAtTheEndReplays() {
        queue.load(listOf("a", "b"), listOf(10.0, 5.0), "x", null)
        queue.seek(14.95)
        assertEquals(15.0, queue.cumulativeTime, 0.0)
        assertTrue(engine.urls.isEmpty())
        queue.play()
        assertEquals("replays from 0", 0.0, queue.cumulativeTime, 0.0)
        assertTrue(engine.playing)
        assertEquals(listOf("a", "b"), engine.urls)
    }

    @Test
    fun skipMovesTenSecondsWithinTheQueue() {
        queue.load(listOf("a", "b"), listOf(10.0, 20.0), "x", null)
        queue.skip(10.0)
        assertEquals(10.0, queue.cumulativeTime, 0.0)
        queue.skip(-30.0)
        assertEquals(0.0, queue.cumulativeTime, 0.0)
    }

    @Test
    fun ratesCycle() {
        queue.load(listOf("a"), listOf(1.0), "x", null)
        val seen = (1..4).map { queue.cycleRate(); queue.rate }
        assertEquals(listOf(1.25f, 1.5f, 2f, 1f), seen)
    }

    @Test
    fun stopKeepsTheQueueAndCloseRemovesIt() {
        queue.load(listOf("a"), listOf(1.0), "Title", ChunkQueue.Source.Node(5))
        queue.stop()
        assertTrue(queue.isLoaded)
        assertFalse(queue.isPlaying)
        assertEquals(0.0, queue.cumulativeTime, 0.0)
        queue.close()
        assertFalse(queue.isLoaded)
        assertEquals(null, queue.source)
    }

    @Test
    fun anUnplayableChunkIsReportedOnceAndTheQueueGoesOn() {
        val messages = mutableListOf<String>()
        var finished = 0
        queue.onPlaybackError = { messages += it }
        queue.onFinished = { finished += 1 }
        queue.load(listOf("a", "b", "c"), listOf(2.0, 2.0, 2.0), "x", null)
        engine.listener?.event(QueueEngineEvent.Failed(0, network = true))
        assertEquals(1, queue.currentIndex)
        assertEquals("the engine is moved past the failed chunk", 1, engine.index)
        engine.listener?.event(QueueEngineEvent.Failed(1, network = false))
        engine.end(2, 2.0)
        assertEquals(listOf(ChunkQueue.NETWORK_MESSAGE), messages)
        assertEquals(1, finished)
        assertEquals(0.0, queue.entries[0].duration, 0.0)
    }

    @Test
    fun theMessagesFollowTheWeb() {
        assertEquals(ChunkQueue.WEBM_MESSAGE, ChunkQueue.playbackErrorMessage("https://x/a.webm?sig=1", network = true))
        assertEquals(ChunkQueue.WEBM_MESSAGE, ChunkQueue.playbackErrorMessage("https://x/a.webm.enc", network = false))
        assertEquals(ChunkQueue.NETWORK_MESSAGE, ChunkQueue.playbackErrorMessage("https://x/a.mp3", network = true))
        assertEquals(ChunkQueue.PLAYBACK_MESSAGE, ChunkQueue.playbackErrorMessage("https://x/a.mp3", network = false))
    }

    @Test
    fun durationsAreCorrectedFromTheEngine() {
        queue.load(listOf("a", "b"), listOf(null, 5.0), "x", null)
        engine.listener?.event(QueueEngineEvent.Duration(0, 7.5))
        engine.listener?.event(QueueEngineEvent.Duration(1, 5.4)) // within 1 s: kept
        assertEquals(listOf(7.5, 5.0), queue.entries.map { it.duration })
        engine.end(1, 6.2) // at the end, more than 0.5 s off: corrected
        assertEquals(6.2, queue.entries[1].duration, 0.0)
    }

    @Test
    fun aTrailingAnnouncementIsDroppedOrDroppedAfterItPlays() {
        queue.load(listOf("a", "announce"), listOf(3.0, 2.0), "Voice", ChunkQueue.Source.Voice)
        queue.dropTrailing("announce")
        assertEquals(listOf("a"), queue.entries.map { it.url })

        queue.load(listOf("a", "announce"), listOf(3.0, 2.0), "Voice", ChunkQueue.Source.Voice)
        engine.end(0, 3.0)
        queue.dropTrailing("announce") // playing it now: it finishes first
        assertEquals(2, queue.entries.size)
        engine.end(1, 2.0)
        assertEquals(listOf("a"), queue.entries.map { it.url })
    }

    /** Found on the emulator: the reply's chunks come as paths, which the player called malformed. */
    @Test
    fun serverPathsAreMadeAbsoluteAndCompareAsSuch() {
        val q = ChunkQueue(engine) { if (it.startsWith("/")) "http://10.0.2.2:5010$it" else it }
        q.load(listOf("/api/nodes/5/tts-chunk/0"), listOf(2.0), "Voice", ChunkQueue.Source.Voice)
        assertEquals(listOf("http://10.0.2.2:5010/api/nodes/5/tts-chunk/0"), engine.urls)
        assertFalse("the same chunk as a path is not added twice", q.append("/api/nodes/5/tts-chunk/0", 2.0))
        assertTrue(q.append("https://cdn.example/a.mp3", 1.0))
        q.dropTrailing("https://cdn.example/a.mp3")
        assertEquals(1, q.entries.size)
    }

    /** A live call has the sound: what plays rests, and what has loaded meanwhile waits. */
    @Test
    fun nothingBeginsToPlayDuringACall() {
        queue.load(listOf("a", "b"), listOf(10.0, 5.0), title = "An entry", source = null)
        engine.index = 0
        engine.offset = 4.0
        queue.tick()
        var isInCall = true
        queue.mayPlay = { !isInCall }
        queue.rest()
        assertFalse(queue.isPlaying)
        assertFalse(engine.playing)
        assertTrue("no button of a headset can start it", engine.urls.isEmpty())
        queue.play()
        assertFalse(engine.playing)
        isInCall = false
        queue.play()
        assertTrue(engine.playing)
        assertEquals("from where it was", 4.0, engine.offset, 0.0)

        queue.rest()
        isInCall = true
        queue.load(listOf("c"), title = "Another entry", source = null)
        assertTrue(queue.isLoaded)
        assertFalse(queue.isPlaying)
        assertFalse(engine.playing)
        assertTrue(engine.urls.isEmpty())
        isInCall = false
        queue.play()
        assertEquals(listOf("c"), engine.urls)
        assertTrue(engine.playing)
    }

    @Test
    fun theFirstPlayingCallbackRunsOnce() {
        var first = 0
        var started = 0
        queue.onStartedPlaying = { started += 1 }
        queue.load(listOf("a"), listOf(1.0), "x", null, onPlaying = { first += 1 })
        engine.listener?.event(QueueEngineEvent.StartedPlaying)
        engine.listener?.event(QueueEngineEvent.StartedPlaying)
        assertEquals(1, first)
        assertEquals(2, started)
    }
}
