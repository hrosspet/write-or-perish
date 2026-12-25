package org.loore.core.audio

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.Executors

/**
 * The recorder (port of the iPhone's `RecordingLeaveTests` and the
 * recorder-numbering cases of `ChunkUploaderTests`), with a source the test
 * feeds and an encoder that makes one stand-in frame per 1024 samples.
 */
class VoiceRecorderTest {
    private val thread = Executors.newSingleThreadExecutor()
    private val main = thread.asCoroutineDispatcher()
    private val scope = CoroutineScope(SupervisorJob() + main)
    private val root: File = Files.createTempDirectory("rec").toFile()

    @After
    fun tearDown() {
        scope.cancel()
        thread.shutdownNow()
        root.deleteRecursively()
    }

    private class FeedSource : PcmSource {
        override var onBuffer: ((ShortArray, Int) -> Unit)? = null
        override var onEnd: (() -> Unit)? = null
        override var onFailure: ((String) -> Unit)? = null
        var running = false
        var paused = false
        override fun start() { running = true }
        override fun pause() { paused = true }
        override fun resume() { paused = false }
        override fun stop() { running = false }

        /** [seconds] of samples, in 20 ms buffers. */
        fun feed(seconds: Double) {
            val buffer = ShortArray(960) { 1000 }
            repeat((seconds * 50).toInt()) { onBuffer?.invoke(buffer, buffer.size) }
        }
    }

    private class FrameEncoder : AacEncoder {
        private var held = 0
        override var failed = false
        override fun encode(pcm: ShortArray, count: Int): List<ByteArray> {
            held += count
            val out = mutableListOf<ByteArray>()
            while (held >= 1024) {
                held -= 1024
                out += ByteArray(100) { 7 }
            }
            return out
        }
        override fun drain(): List<ByteArray> = if (held > 0) listOf(ByteArray(50)).also { held = 0 } else emptyList()
        override fun release() = Unit
    }

    private val sources = mutableListOf<FeedSource>()
    private val encoders = mutableListOf<FrameEncoder>()
    private val sent = mutableListOf<Pair<Int, Boolean>>() // index, starts with ftyp
    private val released = mutableListOf<String>()

    private fun setup(online: Boolean = true): Pair<ChunkUploader, VoiceRecorder> {
        val uploader = ChunkUploader(root, "KEY", scope).apply {
            retryDelay = { 1L }
            release = { released += it; true }
        }
        uploader.transport = { r ->
            val body = r.body
            val text = body.toString(Charsets.ISO_8859_1)
            val marker = "name=\"chunk_index\"\r\n\r\n"
            val index = text.substring(text.indexOf(marker) + marker.length).takeWhile { it.isDigit() }.toInt()
            val start = text.indexOf("\r\n\r\n") + 4
            if (!online) throw java.io.IOException("offline")
            sent += index to (text.substring(start + 4, start + 8) == "ftyp")
            ChunkUploader.UploadAnswer(202, "{}".toByteArray())
        }
        val recorder = VoiceRecorder(uploader, scope, { FeedSource().also { sources += it } }, { FrameEncoder().also { encoders += it } }, segmentSeconds = 1.0)
        return uploader to recorder
    }

    private fun test(block: suspend () -> Unit) = runBlocking(main) { block() }

    @Test
    fun stopUploadsEverySegmentInOrderWithTheInitFirst() = test {
        val (_, recorder) = setup()
        recorder.start("s1", "http://x/c", firstChunkIndex = 0, elapsedOffset = 0.0)
        sources.last().feed(2.5)
        val outcome = recorder.stop()
        assertEquals(listOf(0 to true, 1 to false, 2 to false), sent)
        assertEquals(3, outcome.stored)
        assertEquals(3, outcome.totalForFinalize)
        assertFalse(recorder.isRecording)
    }

    /** Review 4, finding 2: full storage stops the recording as the recording's limit does, with its own words. */
    @Test
    fun fullStorageStopsTheRecordingWithItsWords() = test {
        val (uploader, recorder) = setup()
        val limits = mutableListOf<String>()
        recorder.onLimit = { limits += it }
        recorder.start("s7", "http://x/c", 0, 0.0)
        uploader.onStorageFull!!.invoke("another")
        assertTrue("another session's storage says nothing here", limits.isEmpty())
        uploader.onStorageFull!!.invoke("s7")
        assertEquals(listOf(ChunkUploader.STORAGE_FULL_MESSAGE), limits)
        recorder.stop()
    }

    /** #755: the server refuses the first piece. The recorder hears it at once, and Stop has the server's words. */
    @Test
    fun aRefusedFirstPieceIsHeardAtOnceAndStaysOnThePhone() = test {
        val words = "You have several recordings that are not finished."
        val (uploader, recorder) = setup()
        uploader.transport = { ChunkUploader.UploadAnswer(429, """{"error":"$words","code":"too_many_recordings"}""".toByteArray()) }
        val toasts = mutableListOf<String>()
        uploader.onRefused = { _, m -> toasts += m }
        var refused = 0
        recorder.onRefused = { refused += 1 }
        recorder.start("s8", "http://x/c", 0, 0.0)
        sources.last().feed(1.5)
        repeat(200) { if (refused == 0) kotlinx.coroutines.delay(5) }
        assertEquals("heard while it still records", 1, refused)
        assertTrue(recorder.isRecording)

        val outcome = recorder.stop()

        // The server's words name only the reason; the audio is kept.
        assertEquals("$words What you recorded is kept on this phone, and Loore tries again later.", outcome.refusal)
        assertEquals(listOf(0, 1), outcome.failed)
        assertEquals("the recording's screen says it, once", emptyList<String>(), toasts)
        assertEquals(1, refused)
        assertTrue(uploader.holdsUnsentAudio(null))
    }

    @Test
    fun aPauseDropsTheSamplesAndKeepsTheMicrophoneOn() = test {
        val (_, recorder) = setup()
        recorder.start("s2", "http://x/c", 0, 0.0)
        sources.last().feed(0.5)
        recorder.pause()
        sources.last().feed(3.0) // dropped
        assertTrue(sources.last().running)
        assertFalse("the microphone is not paused, only its samples dropped", sources.last().paused)
        recorder.resume()
        sources.last().feed(0.5)
        val outcome = recorder.stop()
        assertEquals("the pause cut a segment; nothing of the paused 3 s", 2, outcome.produced)
        assertTrue(recorder.elapsed < 1.5)
    }

    @Test
    fun theElapsedTimeIncludesAResumedSessionsOffset() = test {
        val (_, recorder) = setup()
        recorder.start("s3", "http://x/c", firstChunkIndex = 4, elapsedOffset = 60.0)
        sources.last().feed(1.0)
        assertEquals(61.0, recorder.elapsed, 0.1)
        recorder.stop()
        assertEquals(4, sent.first().first)
    }

    @Test
    fun aFailedEncoderMakesANewStreamOnResume() = test {
        val (_, recorder) = setup()
        recorder.start("s4", "http://x/c", 0, 0.0)
        sources.last().feed(1.2)
        recorder.interrupt()
        encoders.last().failed = true
        recorder.resume()
        assertEquals(2, encoders.size)
        sources.last().feed(0.5)
        recorder.stop()
        val indexes = sent.map { it.first }
        assertEquals(listOf(0, 1, 2), indexes)
        assertEquals("the new writer's first chunk opens a subsession", listOf(true, false, true), sent.map { it.second })
    }

    @Test
    fun aContinuedRecordingSendsNothingBeforeItsClaim() = test {
        val (_, recorder) = setup()
        recorder.startHoldingChunks("s5", "http://x/c", firstChunkIndex = 3, elapsedOffset = 45.0)
        sources.last().feed(2.2)
        delay(30)
        assertEquals("held until the claim answers", emptyList<Pair<Int, Boolean>>(), sent)
        recorder.releaseHeldChunks(firstChunkIndex = 5)
        sources.last().feed(0.3)
        val outcome = recorder.stop()
        assertEquals("renumbered from the claim's index", listOf(5, 6, 7), sent.map { it.first })
        assertEquals(5, outcome.prior)
        assertEquals(8, outcome.totalForFinalize)
    }

    @Test
    fun stoppingBeforeTheClaimAnsweredSendsNothing() = test {
        val (_, recorder) = setup()
        recorder.startHoldingChunks("s6", "http://x/c", firstChunkIndex = 2, elapsedOffset = 30.0)
        sources.last().feed(1.5)
        val outcome = recorder.stop()
        assertEquals(emptyList<Pair<Int, Boolean>>(), sent)
        assertEquals(VoiceRecorder.CLAIM_FAILED_MESSAGE, outcome.fatalMessage)
    }

    @Test
    fun leavingAnAccidentalTapDiscardsTheSession() = test {
        val (_, recorder) = setup()
        val discarded = mutableListOf<String>()
        recorder.start("s7", "http://x/c", 0, 0.0)
        sources.last().feed(0.6)
        val left = recorder.leave(discard = { discarded += it }).await()
        assertEquals(RecordingLeft.Empty("s7"), left)
        assertEquals(listOf("s7"), discarded)
        assertFalse(File(root, "s7").exists())
        assertTrue(released.isEmpty())
    }

    @Test
    fun leavingAfterSpeakingQueuesTheRestAndReleasesOnceStored() = test {
        val (_, recorder) = setup()
        recorder.start("s8", "http://x/c", 0, 0.0)
        sources.last().feed(2.4)
        val leaving = recorder.leave(discard = { error("not discarded") })
        assertFalse("free for a new recording at once", recorder.isRecording)
        assertEquals(RecordingLeft.Stored("s8"), leaving.await())
        assertEquals(listOf("s8"), released)
        assertEquals("the unfinished segment was queued too", listOf(0, 1, 2), sent.map { it.first })
        assertFalse("nothing of it stays here", File(root, "s8").exists())
    }

    @Test
    fun leavingOfflineKeepsTheChunksQueued() = test {
        val (_, recorder) = setup(online = false)
        recorder.start("s9", "http://x/c", 0, 0.0)
        sources.last().feed(2.4)
        val left = recorder.leave(discard = { error("not discarded") }).await()
        assertEquals(RecordingLeft.Pending("s9"), left)
        assertTrue(File(root, "s9/chunk_0.body").exists())
        assertTrue("released once they are sent", released.isEmpty())
    }

    @Test
    fun aSessionOpenedAgainWhileLeavingIsLeftAlone() = test {
        val (_, recorder) = setup()
        recorder.start("s10", "http://x/c", 0, 0.0)
        sources.last().feed(2.4)
        val leaving = recorder.leave(discard = { error("not discarded") })
        recorder.start("s10", "http://x/c", firstChunkIndex = 3, elapsedOffset = 45.0)
        assertEquals(RecordingLeft.Reopened("s10"), leaving.await())
        assertTrue("it is being recorded", released.isEmpty())
        recorder.cancel()
    }

    /** The next recording begins while the last one's Stop still sends: it is this recorder's as any other. */
    @Test
    fun aRecordingBegunWhileTheLastStopStillSendsIsNotTakenForThatOne() = test {
        val (uploader, recorder) = setup()
        val send = uploader.transport
        uploader.transport = { r -> if ("/a" in r.url) delay(60); send(r) }
        val refused = mutableListOf<String>()
        recorder.onRefused = { refused += "refused" }
        recorder.start("a", "http://x/a", 0, 0.0)
        sources.last().feed(0.4)
        val stopping = scope.async { recorder.stop() }
        delay(10)
        recorder.start("b", "http://x/b", 0, 0.0)
        sources.last().feed(1.4)
        assertEquals(1, stopping.await().stored)
        assertTrue(recorder.isRecording)
        assertEquals("its recorder says it", true, uploader.onRefusedRecording?.invoke("b"))
        assertEquals(1, refused.size)
        assertEquals(RecordingLeft.Stored("b"), recorder.leave(discard = { error("not discarded") }).await())
        assertEquals(listOf("b"), released)
    }

    /** A.247: the server is told that this phone still holds the recording, from its beginning to its end. */
    @Test
    fun aPauseAndAResumeAreSignsOfLife() = test {
        val (uploader, _) = setup()
        val said = mutableListOf<String>()
        val signs = SignsOfLife(uploader, scope, MutableStateFlow(true), everyMs = 60_000) { sid, resumed, asleep ->
            said += sid + (if (resumed) " resumed" else "") + (if (asleep) " asleep" else "")
            SignsOfLife.Answer(RecordingState.OPEN, null, 60_000)
        }
        val recorder = VoiceRecorder(uploader, scope, { FeedSource().also { sources += it } }, { FrameEncoder() }, segmentSeconds = 1.0, signs = signs)
        // Held until its claim is answered: till then it is not this phone's.
        recorder.startHoldingChunks("s14", "http://x/c", 2, 30.0)
        recorder.pause()
        delay(20)
        assertTrue(said.isEmpty())
        recorder.releaseHeldChunks(2)
        delay(20)
        assertEquals("it is paused", listOf("s14"), said)
        recorder.resume()
        delay(20)
        recorder.interrupt()
        delay(20)
        assertEquals(listOf("s14", "s14 resumed", "s14"), said)
        recorder.stop()
        signs.paused()
        delay(20)
        assertEquals("nothing more after Stop", 3, said.size)
    }

    @Test
    fun leavingWhileHeldForTheClaimSendsNothing() = test {
        val (_, recorder) = setup()
        recorder.startHoldingChunks("s11", "http://x/c", 2, 30.0)
        sources.last().feed(2.4)
        assertEquals(RecordingLeft.Nothing, recorder.leave(discard = { }).await())
        delay(30)
        assertEquals(emptyList<Pair<Int, Boolean>>(), sent)
    }

    @Test
    fun theRecorderNumbersAContinuationPastThePiecesStillOnThePhone() = test {
        val (uploader, recorder) = setup(online = false)
        recorder.start("s12", "http://x/c", 0, 0.0)
        sources.last().feed(2.4)
        recorder.stop() // three chunks left on the phone
        uploader.transport = { r ->
            val text = r.body.toString(Charsets.ISO_8859_1)
            val marker = "name=\"chunk_index\"\r\n\r\n"
            sent += text.substring(text.indexOf(marker) + marker.length).takeWhile { it.isDigit() }.toInt() to false
            ChunkUploader.UploadAnswer(202, "{}".toByteArray())
        }
        recorder.start("s12", "http://x/c", firstChunkIndex = 1, elapsedOffset = 15.0)
        sources.last().feed(0.4)
        val outcome = recorder.stop()
        assertEquals(listOf(0, 1, 2, 3), sent.map { it.first })
        assertEquals(4, outcome.totalForFinalize)
    }

    @Test
    fun theLevelFollowsTheInput() = test {
        val (_, recorder) = setup()
        val levels = mutableListOf<Float>()
        recorder.onLevel = { levels += it }
        recorder.start("s13", "http://x/c", 0, 0.0)
        sources.last().onBuffer?.invoke(ShortArray(960), 960)
        sources.last().onBuffer?.invoke(ShortArray(960) { 16000 }, 960)
        recorder.cancel()
        assertEquals(0f, levels[0], 0.001f)
        assertTrue(levels[1] > 0.8f)
    }
}
