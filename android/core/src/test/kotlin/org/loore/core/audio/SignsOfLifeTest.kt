package org.loore.core.audio

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import java.io.IOException
import java.nio.file.Files
import java.time.Instant

/**
 * The signs of life a paused recording gives, and one whose audio isn't sent
 * yet (A.247; port of `SignsOfLifeTests`), in virtual time.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class SignsOfLifeTest {
    private val scope = TestScope()
    private val root = Files.createTempDirectory("uploads").toFile()
    private val inFront = MutableStateFlow(true)

    /** The server takes the recording's audio. */
    private var online = true
    private val uploader = ChunkUploader(root, "phone", scope.backgroundScope).apply {
        retryDelay = { 5_000L }
        now = { Instant.ofEpochMilli(scope.testScheduler.currentTime) }
        transport = {
            if (!online) throw IOException("no connection")
            ChunkUploader.UploadAnswer(202, "{}".toByteArray())
        }
    }

    /** What was said, in order: `s1`, `s1 resumed`, `s1 asleep`. */
    private val said = mutableListOf<String>()
    private val open = SignsOfLife.Answer(RecordingState.OPEN, null, againInMs = 60_000)
    private var answer: SignsOfLife.Answer? = open
    private val signs = SignsOfLife(uploader, scope.backgroundScope, inFront) { id, resumed, asleep ->
        said += id + (if (resumed) " resumed" else "") + (if (asleep) " asleep" else "")
        answer
    }

    @After
    fun tearDown() {
        root.deleteRecursively()
    }

    private fun test(block: suspend () -> Unit) = scope.runTest { block() }

    private fun begin(id: String = "s1") {
        uploader.open(id, ChunkUploader.chunkPath(id))
        signs.begin(id)
        scope.runCurrent()
    }

    private fun after(seconds: Long) {
        scope.advanceTimeBy(seconds * 1000)
        scope.runCurrent()
    }

    private fun records(number: Int, id: String = "s1") {
        uploader.enqueue(id, RecordedChunk(number, ByteArray(20) { number.toByte() }, 15.0))
        scope.runCurrent()
    }

    @Test
    fun aPausedRecordingGivesOneAtOnceAndThenEveryMinute() = test {
        begin()
        after(300)
        assertEquals("it records", emptyList<String>(), said)
        signs.paused()
        after(0)
        assertEquals(listOf("s1"), said)
        after(59)
        assertEquals(1, said.size)
        after(1)
        assertEquals(2, said.size)
        // Without a connection it stays paused, and so do its signs.
        answer = null
        after(120)
        assertEquals(4, said.size)
    }

    @Test
    fun resumeGivesOneAndEndsThem() = test {
        begin()
        signs.paused()
        after(1)
        signs.resumed()
        after(0)
        assertEquals(listOf("s1", "s1 resumed"), said)
        after(600)
        assertEquals(2, said.size)
    }

    @Test
    fun audioThatWaitsGivesThemAfterAMinuteWithoutAConfirmedPiece() = test {
        begin()
        after(30)
        records(0)
        online = false
        records(1)
        after(59)
        assertEquals("a minute after the last piece at the earliest", emptyList<String>(), said)
        after(61)
        assertEquals(listOf("s1"), said)
        after(60)
        assertEquals(2, said.size)
        online = true
        after(60)
        assertFalse("the answer to one shows that there is a connection", uploader.hasUnsent("s1"))
        assertEquals(3, said.size)
        after(600)
        assertEquals("all of it is sent", 3, said.size)
    }

    /** `again_in: null`: none until the next piece or Resume. */
    @Test
    fun noneIsGivenOnceTheServerWantsNoMore() = test {
        val heard = mutableListOf<String>()
        uploader.onElsewhere = { id, message -> heard += "$id $message" }
        answer = SignsOfLife.Answer(RecordingState.OPEN, null, againInMs = null)
        begin()
        signs.paused()
        after(600)
        assertEquals(listOf("s1"), said)
        answer = open
        records(0)
        after(60)
        assertEquals("another piece came", 2, said.size)

        answer = SignsOfLife.Answer(RecordingState.ENDED, "It ended.", againInMs = null)
        after(600)
        assertEquals(3, said.size)
        assertEquals("and the recorder is told", listOf("s1 It ended."), heard)
    }

    /** The phone may suspend the app: one word for as long as it is away, since none may be possible later. */
    @Test
    fun whileTheAppIsNotOnTheScreenOneIsEnough() = test {
        begin()
        inFront.value = false
        after(0)
        assertEquals("a phone in a pocket may lose its connection", listOf("s1 asleep"), said)
        after(600)
        assertEquals(1, said.size)
        // A call takes the microphone while the app is away.
        records(0)
        signs.paused()
        after(600)
        assertEquals(listOf("s1 asleep", "s1 asleep"), said)
        // Back, a paused recording asks at once: it may have gone on elsewhere.
        inFront.value = true
        after(0)
        assertEquals(listOf("s1 asleep", "s1 asleep", "s1"), said)
        after(60)
        assertEquals(4, said.size)
    }

    @Test
    fun aRecordingThatIsOverGivesNone() = test {
        begin()
        signs.paused()
        after(0)
        signs.end()
        after(600)
        signs.paused()
        signs.resumed()
        after(600)
        assertEquals(listOf("s1"), said)

        // The next one starts afresh.
        begin("s2")
        after(600)
        assertEquals(1, said.size)
        signs.paused()
        after(0)
        assertEquals(listOf("s1", "s2"), said)
    }
}
