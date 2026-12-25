package org.loore.core.audio

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.DeletedAccount
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.Duration
import java.time.Instant
import java.util.concurrent.Executors

/** The upload queue (design §3.12; port of `ChunkUploaderTests`). */
class ChunkUploaderTest {
    private val thread = Executors.newSingleThreadExecutor()
    private val main = thread.asCoroutineDispatcher()
    private val scope = CoroutineScope(SupervisorJob() + main)
    private val root: File = Files.createTempDirectory("uploads").toFile()
    private val key = "DEVICE-KEY-1"

    @After
    fun tearDown() {
        scope.cancel()
        thread.shutdownNow()
        root.deleteRecursively()
    }

    private fun uploader(): ChunkUploader = ChunkUploader(root, key, scope).apply { retryDelay = { 1L } }

    private fun chunk(i: Int) = RecordedChunk(i, ByteArray(32) { i.toByte() }, 15.0)

    private fun indexOf(request: ChunkUploader.UploadRequest): Int {
        val body = request.readBody().toString(Charsets.ISO_8859_1)
        val marker = "name=\"chunk_index\"\r\n\r\n"
        val at = body.indexOf(marker)
        if (at < 0) return -1
        return body.substring(at + marker.length).takeWhile { it.isDigit() }.toInt()
    }

    private fun answer(status: Int, body: String = "{}") = ChunkUploader.UploadAnswer(status, body.toByteArray())

    private fun test(block: suspend () -> Unit) = runBlocking(main) { block() }

    private suspend fun waitFor(condition: () -> Boolean) {
        repeat(600) {
            if (condition()) return
            delay(5)
        }
    }

    private fun files(sid: String) = File(root, sid).list()?.sorted() ?: emptyList()

    @Test
    fun uploadsInOrderWithTheMultipartFields() = test {
        val u = uploader()
        val requests = mutableListOf<ChunkUploader.UploadRequest>()
        val sent = mutableListOf<Int>()
        val bodies = mutableListOf<String>()
        u.transport = { r ->
            requests += r
            sent += indexOf(r)
            bodies += r.body.readBytes().toString(Charsets.ISO_8859_1)
            answer(202)
        }
        val url = "http://10.0.2.2:5010/api/drafts/streaming/s1/audio-chunk"
        u.open("s1", url)
        repeat(3) { u.enqueue("s1", chunk(it)) }
        val outcome = u.settle("s1")
        assertEquals(listOf(0, 1, 2), sent)
        assertEquals(UploadOutcome(produced = 3, stored = 3, failed = emptyList()), outcome)
        assertEquals(3, outcome.totalForFinalize)
        assertTrue(requests.first().contentType.startsWith("multipart/form-data; boundary="))
        assertEquals(url, requests.first().url)
        val first = bodies.first()
        assertTrue(first.contains("name=\"chunk\"; filename=\"chunk_0.mp4\"\r\nContent-Type: audio/mp4"))
        assertTrue(first.contains("name=\"mime_type\"\r\n\r\naudio/mp4"))
        assertTrue("every chunk carries this phone's key", first.contains("name=\"device_key\"\r\n\r\n$key"))
        assertEquals("stored chunks leave no files behind", listOf("manifest.json"), files("s1"))
        u.forget("s1")
        assertFalse(File(root, "s1").exists())
    }

    @Test
    fun aChunkPastTheRecordingsLimitEndsItsUploadsForGood() = test {
        val words = ChunkUploader.LONGEST_RECORDING_MESSAGE
        val u = uploader()
        val sent = mutableListOf<Int>()
        u.transport = { r ->
            val i = indexOf(r)
            sent += i
            if (i >= 3) answer(400, """{"error":"$words","code":"chunk_index_out_of_range"}""") else answer(202)
        }
        val said = mutableListOf<String>()
        u.onLimit = { sid, m -> said += "$sid: $m" }
        u.onRefused = { _, _ -> error("not a refusal to retry later") }
        u.open("s20", "http://x/c")
        repeat(5) { u.enqueue("s20", chunk(it)) }
        waitFor { said.isNotEmpty() }
        // A chunk the recorder hands over after the refusal is not sent either.
        u.enqueue("s20", chunk(5))
        val outcome = u.settle("s20")

        assertEquals(listOf("s20: $words"), said)
        assertEquals("nothing after the refused chunk, and no retry at Stop", listOf(0, 1, 2, 3), sent)
        assertEquals(3, outcome.stored)
        assertEquals(emptyList<Int>(), outcome.failed)
        assertEquals(3, outcome.beyond)
        assertEquals(6, outcome.produced)
        assertEquals("the chunks the server holds, not the ones recorded", 3, outcome.totalForFinalize)
        assertEquals("the refused chunks are not kept for another try", listOf("manifest.json"), files("s20"))

        // A relaunch sends nothing of it.
        val relaunched = uploader()
        val resent = mutableListOf<Int>()
        relaunched.transport = { r -> resent += indexOf(r); answer(202) }
        relaunched.resumePending()
        relaunched.settle("s20")
        assertEquals(emptyList<Int>(), resent)
    }

    @Test
    fun theRecordingsByteLimitEndsItsUploadsTooAndOtherRefusalsDoNot() = test {
        val u = uploader()
        u.transport = { r -> if (indexOf(r) == 1) answer(413, """{"code":"recording_too_large"}""") else answer(202) }
        val said = mutableListOf<String>()
        u.onLimit = { _, m -> said += m }
        u.open("s21", "http://x/c")
        repeat(3) { u.enqueue("s21", chunk(it)) }
        val outcome = u.settle("s21")
        assertEquals(listOf(ChunkUploader.LIMIT_MESSAGE), said)
        assertEquals(1, outcome.stored)
        assertEquals(emptyList<Int>(), outcome.failed)
        assertEquals(1, outcome.totalForFinalize)

        // Any other 400 is still a chunk the server does not have (not finalized).
        val other = uploader()
        other.transport = { answer(400, """{"error":"Missing chunk_index"}""") }
        val otherSaid = mutableListOf<String>()
        other.onLimit = { _, m -> otherSaid += m }
        other.open("s22", "http://x/c")
        other.enqueue("s22", chunk(0))
        val failed = other.settle("s22")
        assertEquals(emptyList<String>(), otherSaid)
        assertEquals(listOf(0), failed.failed)
        assertEquals(0, failed.beyond)
    }

    @Test
    fun aChunkAfterTheFinalizeIsDroppedQuietlyNotTheBound() = test {
        val u = uploader()
        val sent = mutableListOf<Int>()
        u.transport = { r ->
            val i = indexOf(r)
            sent += i
            if (i == 1) {
                answer(400, """{"error":"This recording was already finished, so this part was not added to it.","code":"chunk_not_announced"}""")
            } else {
                answer(202)
            }
        }
        val said = mutableListOf<String>()
        u.onLimit = { _, m -> said += m }
        u.onRefused = { _, m -> said += m }
        u.open("s23", "http://x/c")
        repeat(2) { u.enqueue("s23", chunk(it)) }
        waitFor { u.outcome("s23").beyond > 0 }
        u.enqueue("s23", chunk(2))
        val outcome = u.settle("s23")
        assertEquals(emptyList<String>(), said)
        assertEquals("sent once, not again at Stop; later chunks go", listOf(0, 1, 2), sent)
        assertEquals(2, outcome.stored)
        assertEquals(emptyList<Int>(), outcome.failed)
    }

    /**
     * #768: the person logs out with the connection back during the 16 s before
     * the next attempt. The running recording's piece and an earlier recording's
     * go at once, and one that was given up before is tried again.
     */
    @Test
    fun sendNowEndsTheRetryPausesAndTriesWhatWaits() = test {
        val u = uploader()
        val offline: suspend (ChunkUploader.UploadRequest) -> ChunkUploader.UploadAnswer = { throw IOException("offline") }
        u.transport = offline
        u.resumePending(account = 5)
        u.open("given-up", "http://x/given-up/c")
        u.enqueue("given-up", chunk(0))
        assertEquals(listOf(0), u.settle("given-up").failed)

        var attempts = 0
        u.transport = { attempts += 1; throw IOException("offline") }
        u.retryDelay = { 16_000L }
        u.open("earlier", "http://x/earlier/c")
        u.enqueue("earlier", chunk(0))
        u.close("earlier")
        u.open("running", "http://x/running/c")
        u.enqueue("running", chunk(0))
        waitFor { attempts == 2 }
        val sent = mutableListOf<String>()
        u.transport = { r -> sent += r.url.split("/")[3]; answer(202) }

        val stopped = scope.async { u.settle("running") } // as the recorder does when it is left
        withTimeout(4_000) {
            u.sendNow().joinAll()
            assertEquals(emptyList<Int>(), stopped.await().failed)
        }

        assertEquals(setOf("given-up", "earlier", "running"), sent.toSet())
        assertFalse(u.holdsUnsentAudio(5))
    }

    /** A recording still being written is its recorder's: [ChunkUploader.sendNow] does not close it. */
    @Test
    fun sendNowLeavesARecordingBeingWrittenOpen() = test {
        val u = uploader()
        u.transport = { answer(202) }
        u.open("running", "http://x/c")
        u.enqueue("running", chunk(0))
        assertEquals(0, u.sendNow().size)
        u.enqueue("running", chunk(1))
        assertEquals(2, u.settle("running").stored)
    }

    @Test
    fun retriesThenGivesUpAndReportsTheStoredCount() = test {
        val u = uploader()
        val attempts = mutableMapOf<Int, Int>()
        val copies = mutableListOf<String>()
        u.onBackgroundCopy = { copies += it }
        u.transport = { r ->
            val i = indexOf(r)
            attempts[i] = (attempts[i] ?: 0) + 1
            answer(if (i == 1) 503 else 202)
        }
        u.open("s2", "http://x/c")
        repeat(3) { u.enqueue("s2", chunk(it)) }
        val outcome = u.settle("s2")
        assertEquals("4 retries = 5 attempts, plus one more at Stop", 6, attempts[1])
        assertEquals(1, attempts[0])
        assertEquals(listOf(1), outcome.failed)
        assertEquals(2, outcome.stored)
        assertEquals("the given-up chunk gets a background copy", listOf("s2"), copies)
    }

    @Test
    fun anOfflineStopDoesNotRetryEveryChunkInFull() = test {
        val u = uploader()
        val attempts = mutableMapOf<Int, Int>()
        u.transport = { r ->
            val i = indexOf(r)
            attempts[i] = (attempts[i] ?: 0) + 1
            if (i == 0) answer(202) else throw IOException("offline")
        }
        u.open("s7", "http://x/c")
        repeat(4) { u.enqueue("s7", chunk(it)) }
        val outcome = u.settle("s7")
        assertEquals("5 attempts, then one more at Stop", 6, attempts[1])
        assertEquals("one attempt once the network is known down, one more at Stop", 2, attempts[2])
        assertEquals(2, attempts[3])
        assertEquals(listOf(1, 2, 3), outcome.failed)
    }

    @Test
    fun chunkZeroIsNeverOvertakenOrGivenUpWhileRecording() = test {
        val u = uploader()
        val order = mutableListOf<Int>()
        u.transport = { r ->
            val i = indexOf(r)
            order += i
            val failing = i == 0 && order.count { it == 0 } <= 7
            answer(if (failing) 503 else 202)
        }
        u.open("s8", "http://x/c")
        u.enqueue("s8", chunk(0))
        u.enqueue("s8", chunk(1))
        waitFor { u.outcome("s8").stored == 2 }
        val outcome = u.settle("s8")
        assertEquals("chunk 0 retried past the 5 attempts; chunk 1 waited", List(8) { 0 } + 1, order)
        assertEquals(2, outcome.stored)
        assertEquals(emptyList<Int>(), outcome.failed)
    }

    @Test
    fun chunkZeroFailingAtStopHoldsBackLaterChunksAndKeepsThem() = test {
        val u = uploader()
        val attempts = mutableMapOf<Int, Int>()
        u.transport = { r ->
            val i = indexOf(r)
            attempts[i] = (attempts[i] ?: 0) + 1
            answer(if (i == 0) 503 else 202)
        }
        u.open("s9", "http://x/c")
        u.enqueue("s9", chunk(0))
        u.enqueue("s9", chunk(1))
        val outcome = u.settle("s9")
        assertEquals("5 attempts, then one more at Stop", 6, attempts[0])
        assertEquals("never sent before chunk 0", null, attempts[1])
        assertEquals(0, outcome.stored)
        assertEquals("missing: the caller must not finalize", listOf(0, 1), outcome.failed)
        assertEquals(listOf("chunk_0.body", "chunk_1.body", "manifest.json"), files("s9"))

        val relaunched = uploader()
        val sent = mutableListOf<Int>()
        relaunched.transport = { r -> sent += indexOf(r); answer(202) }
        relaunched.resumePending()
        val resumed = relaunched.settle("s9")
        assertEquals(listOf(0, 1), sent)
        assertEquals(2, resumed.stored)
        assertEquals(emptyList<Int>(), resumed.failed)
    }

    @Test
    fun transportErrorsAreRetried() = test {
        val u = uploader()
        var calls = 0
        u.transport = {
            calls += 1
            if (calls < 3) throw IOException("lost")
            answer(202)
        }
        u.open("s3", "http://x/c")
        u.enqueue("s3", chunk(0))
        val outcome = u.settle("s3")
        assertEquals(3, calls)
        assertEquals(1, outcome.stored)
    }

    @Test
    fun initParseFailedIsFatalAndStopsTheSession() = test {
        val u = uploader()
        var fatal: String? = null
        u.onFatal = { _, m -> fatal = m }
        var calls = 0
        u.transport = {
            calls += 1
            answer(400, """{"error":"Could not parse init segment from first chunk","detail":"No moof/mdat","code":"init_parse_failed"}""")
        }
        u.open("s4", "http://x/c")
        u.enqueue("s4", chunk(0))
        u.enqueue("s4", chunk(1))
        val outcome = u.settle("s4")
        assertEquals("no retry, and chunk 1 is not sent into a dead session", 1, calls)
        assertEquals("Your audio recording could not be processed. Please try recording again. (No moof/mdat)", fatal)
        assertNotNull(outcome.fatalMessage)
        assertEquals("a dead session keeps no audio", listOf("manifest.json"), files("s4"))

        // Not resumed after a relaunch.
        val relaunched = uploader()
        var resent = 0
        relaunched.transport = { resent += 1; answer(202) }
        relaunched.resumePending()
        relaunched.settle("s4")
        assertEquals(0, resent)
        assertFalse(File(root, "s4").exists())
    }

    @Test
    fun takenOverIsFatalAndSaysTheRecordingContinuedElsewhere() = test {
        val u = uploader()
        var fatal: String? = null
        u.onFatal = { _, m -> fatal = m }
        var calls = 0
        u.transport = {
            calls += 1
            answer(409, """{"error":"This recording was continued in another tab or on another device.","code":"session_taken_over"}""")
        }
        u.open("s5", "http://x/c")
        u.enqueue("s5", chunk(0))
        u.enqueue("s5", chunk(1))
        val outcome = u.settle("s5")
        assertEquals(1, calls)
        assertEquals(RecordingDevice.TAKEN_OVER_MESSAGE, fatal)
        assertEquals(RecordingDevice.TAKEN_OVER_MESSAGE, outcome.fatalMessage)
    }

    @Test
    fun aSessionClaimedBackAfterATakeoverUploadsAgain() = test {
        val u = uploader()
        var takenOver = true
        val sent = mutableListOf<Int>()
        u.transport = { r ->
            sent += indexOf(r)
            if (takenOver) answer(409, """{"code":"session_taken_over"}""") else answer(202)
        }
        u.open("s6", "http://x/c")
        u.enqueue("s6", chunk(0))
        u.settle("s6")
        takenOver = false
        val first = u.open("s6", "http://x/c", firstIndex = 3)
        assertEquals(3, first)
        u.enqueue("s6", chunk(3))
        val outcome = u.settle("s6")
        assertEquals(listOf(0, 3), sent)
        assertEquals(1, outcome.stored)
        assertEquals(null, outcome.fatalMessage)
    }

    /** Found on the emulator: a URL the client could not parse threw out of the worker and ended the app. */
    @Test
    fun aFailureThatIsNotTheNetworksGivesUpWithoutEndingTheApp() = test {
        val u = uploader()
        u.transport = { throw IllegalArgumentException("Expected URL scheme 'http' or 'https'") }
        u.open("s29", "/api/drafts/streaming/s29/audio-chunk")
        u.enqueue("s29", chunk(0))
        val outcome = u.settle("s29")
        assertEquals(listOf(0), outcome.failed)
        assertTrue("kept for a later try", File(root, "s29/chunk_0.body").exists())
    }

    @Test
    fun aDuplicateAnswerCountsAsStored() = test {
        val u = uploader()
        u.transport = { answer(200, """{"message":"Chunk already uploaded"}""") }
        u.open("s10", "http://x/c")
        u.enqueue("s10", chunk(0))
        assertEquals(1, u.settle("s10").stored)
    }

    @Test
    fun logoutDeletesTheAudioOfTheAccountThatLogsOutOnly() = test {
        val u = uploader()
        u.transport = { throw IOException("offline") }
        u.resumePending(account = 5)
        u.open("mine", "http://x/c")
        u.enqueue("mine", chunk(0))
        u.settle("mine")
        // Another account's queue on the same phone.
        val other = uploader()
        other.transport = { throw IOException("offline") }
        other.resumePending(account = 9)
        other.open("theirs", "http://x/c")
        other.enqueue("theirs", chunk(0))
        other.settle("theirs")

        assertTrue(u.holdsUnsentAudio(5))
        u.reset(owner = 5)
        assertFalse(File(root, "mine").exists())
        assertTrue("another account's audio stays for it", File(root, "theirs").exists())
        assertFalse(u.holdsUnsentAudio(5))
        assertTrue(u.holdsUnsentAudio(9))

        // The next account sends nothing of the deleted queue.
        val next = uploader()
        val sent = mutableListOf<Int>()
        next.transport = { r -> sent += indexOf(r); answer(202) }
        next.resumePending(account = 5)
        next.settle("mine")
        assertEquals(emptyList<Int>(), sent)
    }

    @Test
    fun aSignOutTheServerCausedKeepsTheAudioForTheSameAccount() = test {
        val u = uploader()
        var online = false
        val sent = mutableListOf<Int>()
        u.transport = { r -> if (!online) throw IOException("offline") else { sent += indexOf(r); answer(202) } }
        u.resumePending(account = 5)
        u.open("s11", "http://x/c")
        u.enqueue("s11", chunk(0))
        u.settle("s11")
        u.hold()
        online = true
        // Held: nothing goes, even when a chunk is handed over.
        u.enqueue("s11", chunk(1))
        delay(50)
        assertEquals(emptyList<Int>(), sent)
        // Another account signs in: still nothing of it.
        u.resumePending(account = 9)
        delay(50)
        assertEquals(emptyList<Int>(), sent)
        assertTrue(File(root, "s11/chunk_0.body").exists())
        // The account that recorded it signs in again: it goes.
        u.hold()
        u.resumePending(account = 5)
        waitFor { sent.isNotEmpty() }
        u.settle("s11")
        assertEquals("the chunk handed over while held is kept and goes too", listOf(0, 1), sent)
    }

    @Test
    fun aQueueFromAnEarlierBuildGoesToTheFirstAccountThatSignsIn() = test {
        val u = uploader()
        u.transport = { throw IOException("offline") }
        u.open("s12", "http://x/c") // no account signed in: like an earlier build's manifest
        u.enqueue("s12", chunk(0))
        u.settle("s12")
        val relaunched = uploader()
        val sent = mutableListOf<Int>()
        relaunched.transport = { r -> sent += indexOf(r); answer(404, """{"code":"session_not_found"}""") }
        relaunched.resumePending(account = 5)
        relaunched.settle("s12")
        assertEquals(listOf(0, 0), sent)
        assertTrue("an adopted queue may be another account's: a not-found deletes nothing", File(root, "s12/chunk_0.body").exists())
    }

    @Test
    fun aRecordingTheServerNoLongerHasLeavesThePhone() = test {
        val u = uploader()
        var fatal: String? = null
        u.onFatal = { _, m -> fatal = m }
        u.transport = { answer(404, """{"error":"Session not found","code":"session_not_found"}""") }
        u.resumePending(account = 5)
        u.open("s13", "http://x/c")
        u.enqueue("s13", chunk(0))
        u.enqueue("s13", chunk(1))
        val outcome = u.settle("s13")
        assertEquals(ChunkUploader.SESSION_NOT_FOUND_MESSAGE, fatal)
        assertNotNull(outcome.fatalMessage)
        assertFalse(u.holdsUnsentAudio(5))
        // A 404 without the code is not the recording being gone.
        val other = uploader()
        other.transport = { answer(404, "<html>") }
        other.resumePending(account = 5)
        other.open("s14", "http://x/c")
        other.enqueue("s14", chunk(0))
        assertEquals(listOf(0), other.settle("s14").failed)
        assertTrue(File(root, "s14/chunk_0.body").exists())
    }

    @Test
    fun aDeletedAccountsAudioStaysUntilItsDateThenLeavesThePhone() = test {
        var clock = Instant.parse("2026-12-01T10:00:00Z")
        val u = uploader().apply { now = { clock } }
        u.transport = { throw IOException("offline") }
        u.resumePending(account = 5)
        u.open("s15", "http://x/c")
        u.enqueue("s15", chunk(0))
        u.settle("s15")
        u.hold()
        u.accountDeleted(DeletedAccount(5, Instant.parse("2026-12-31T10:00:00Z"), restorable = true))
        assertTrue("kept while the account can be restored", File(root, "s15/chunk_0.body").exists())
        clock = Instant.parse("2027-01-01T10:00:00Z")
        u.removeEnded()
        assertFalse(File(root, "s15").exists())

        // An account that cannot come back: at once.
        val v = uploader()
        v.transport = { throw IOException("offline") }
        v.resumePending(account = 6)
        v.open("s16", "http://x/c")
        v.enqueue("s16", chunk(0))
        v.settle("s16")
        v.hold()
        v.accountDeleted(DeletedAccount(6, null, restorable = false))
        assertFalse(File(root, "s16").exists())
    }

    @Test
    fun aContinuedRecordingIsNumberedAfterThePiecesStillOnThePhone() = test {
        val u = uploader()
        var online = false
        val sent = mutableListOf<Int>()
        u.transport = { r -> if (!online) throw IOException("offline") else { sent += indexOf(r); answer(202) } }
        u.open("s17", "http://x/c")
        repeat(3) { u.enqueue("s17", chunk(it)) }
        u.settle("s17")
        online = true
        // The server held one chunk (claim's next_chunk_index 1) but the phone still has 0..2.
        val first = u.open("s17", "http://x/c", firstIndex = 1)
        assertEquals("past every piece still on the phone", 3, first)
        u.enqueue("s17", chunk(3))
        val outcome = u.settle("s17")
        assertEquals("the queued pieces go first", listOf(0, 1, 2, 3), sent)
        assertEquals(4, outcome.produced)
        assertEquals(0, outcome.prior)
        assertEquals(4, outcome.totalForFinalize)
    }

    @Test
    fun aContinuationAfterTheServerMovedOnCountsItsPriorChunks() = test {
        val u = uploader()
        u.transport = { answer(202) }
        val first = u.open("s18", "http://x/c", firstIndex = 4)
        assertEquals(4, first)
        u.enqueue("s18", chunk(4))
        val outcome = u.settle("s18")
        assertEquals(4, outcome.prior)
        assertEquals(5, outcome.totalForFinalize)
    }

    @Test
    fun aQueuedChunkIsNeverWrittenOver() = test {
        val u = uploader()
        val bodies = mutableListOf<ByteArray>()
        u.transport = { r -> bodies += r.body.readBytes(); throw IOException("offline") }
        u.open("s19", "http://x/c")
        u.enqueue("s19", chunk(0))
        u.enqueue("s19", RecordedChunk(0, ByteArray(32) { 99 }, 1.0))
        u.settle("s19")
        assertTrue(bodies.isNotEmpty())
        assertTrue(bodies.all { b -> b.toString(Charsets.ISO_8859_1).contains(String(ByteArray(32) { 0 }, Charsets.ISO_8859_1)) })
    }

    @Test
    fun aRelaunchInsideTheWindowReleasesTheRecordingTheKilledAppLeft() = test {
        var clock = Instant.parse("2026-12-01T10:00:00Z")
        val u = uploader().apply { now = { clock } }
        u.transport = { answer(202) }
        u.open("s24", "http://x/c")
        u.enqueue("s24", chunk(0))
        waitFor { u.outcome("s24").stored == 1 }
        // The app ends while recording (not closed). A relaunch 20 s later:
        clock = clock.plusSeconds(20)
        val relaunched = uploader().apply { now = { clock } }
        assertEquals(listOf("s24"), relaunched.resumePending(releaseMargin = Duration.ofSeconds(5)))
    }

    @Test
    fun aRelaunchAfterTheWindowOrWithNoUploadRecordDoesNotRelease() = test {
        var clock = Instant.parse("2026-12-01T10:00:00Z")
        val u = uploader().apply { now = { clock } }
        u.transport = { answer(202) }
        u.open("s25", "http://x/c")
        u.enqueue("s25", chunk(0))
        waitFor { u.outcome("s25").stored == 1 }
        clock = clock.plusSeconds(41)
        assertEquals(emptyList<String>(), uploader().apply { now = { clock } }.resumePending(releaseMargin = Duration.ofSeconds(5)))

        val v = uploader()
        v.transport = { answer(500) }
        v.open("s26", "http://x/c") // opened, nothing stored: no upload record
        assertEquals(emptyList<String>(), uploader().resumePending())
    }

    @Test
    fun mayReleaseOnlyInsideTheWindowLessTheMargin() {
        val t = Instant.parse("2026-12-01T10:00:00Z")
        val m = Duration.ofSeconds(5)
        assertTrue(ChunkUploader.mayRelease(t, t.plusSeconds(39), m))
        assertFalse(ChunkUploader.mayRelease(t, t.plusSeconds(40), m))
        assertFalse("a clock that went back", ChunkUploader.mayRelease(t, t.minusSeconds(1), m))
        assertFalse(ChunkUploader.mayRelease(null, t, m))
    }

    @Test
    fun aRelaunchResumesPendingChunksAndDoesNotReleaseThem() = test {
        val u = uploader()
        u.transport = { throw IOException("offline") }
        u.open("s27", "http://x/c")
        repeat(2) { u.enqueue("s27", chunk(it)) }
        delay(20)
        val relaunched = uploader()
        val sent = mutableListOf<Int>()
        relaunched.transport = { r -> sent += indexOf(r); answer(202) }
        assertEquals("chunks still to upload: not released", emptyList<String>(), relaunched.resumePending())
        val outcome = relaunched.settle("s27")
        assertEquals(listOf(0, 1), sent)
        assertEquals(2, outcome.stored)
    }

    @Test
    fun theBackgroundPassSendsOnlyTheInitSegmentUntilItIsStored() = test {
        val u = uploader()
        var initFails = true
        val sent = mutableListOf<Int>()
        u.transport = { r ->
            val i = indexOf(r)
            sent += i
            if (i == 0 && initFails) answer(503) else answer(202)
        }
        u.resumePending(account = 5)
        u.open("s28", "http://x/c")
        repeat(3) { u.enqueue("s28", chunk(it)) }
        u.settle("s28")
        sent.clear()
        assertFalse(u.backgroundPass("s28"))
        assertEquals("only the init segment while it is missing", listOf(0), sent)
        initFails = false
        sent.clear()
        assertTrue(u.backgroundPass("s28"))
        assertEquals(listOf(0, 1, 2), sent)
        assertEquals(3, u.outcome("s28").stored)
    }

    @Test
    fun theManifestSurvivesARoundTrip() {
        val m = ChunkUploader.Manifest(
            "sid", "http://x/c",
            mutableMapOf(2 to ChunkUploader.ChunkRecord(2, ChunkUploader.ChunkStatus.FAILED, "multipart/form-data; boundary=b", 3, 120)),
            closed = true, firstIndex = 2, lastUploadAt = Instant.ofEpochMilli(1234), limitFrom = 9, account = 5,
            serverHeld = 2, adopted = true, accountDeletedOn = Instant.ofEpochMilli(5678),
        )
        val back = ChunkUploader.Manifest.fromJson(m.toJson())!!
        assertEquals(m.toJson(), back.toJson())
        assertEquals(ChunkUploader.ChunkStatus.FAILED, back.chunks[2]?.status)
        assertEquals("the server held chunks 0 and 1, which this manifest has no record of", 2, back.priorCount)
    }

    // Review 4, finding 2: full storage.

    @Test
    fun aChunkTheStorageCannotTakeIsSentFromMemoryAndSaidOnce() = test {
        val u = uploader()
        val full = mutableListOf<String>()
        u.onStorageFull = { full += it }
        val sent = mutableListOf<Int>()
        val fromMemory = mutableListOf<Boolean>()
        u.transport = { r -> sent += indexOf(r); fromMemory += (r.content != null); answer(202) }
        u.open("s1", "https://x/api/drafts/streaming/s1/audio-chunk")
        val dir = File(root, "s1")
        assertTrue(dir.setWritable(false))
        try {
            u.enqueue("s1", chunk(0))
            u.enqueue("s1", chunk(1))
            waitFor { sent.size == 2 }
            assertEquals(listOf(0, 1), sent)
            assertEquals("both sent from memory", listOf(true, true), fromMemory)
            assertEquals("said once per session", listOf("s1"), full)
            assertEquals(2, u.outcome("s1").stored)
        } finally {
            dir.setWritable(true)
        }
    }

    @Test
    fun aHeldChunkIsWrittenOnceThereIsRoomAndStaysQueuedOffline() = test {
        val u = uploader()
        u.transport = { throw IOException("offline") }
        u.resumePending(5)
        u.open("s1", "https://x/api/drafts/streaming/s1/audio-chunk")
        val dir = File(root, "s1")
        assertTrue(dir.setWritable(false))
        u.enqueue("s1", chunk(0))
        assertFalse(File(dir, "chunk_0.body").exists())
        assertTrue("held in memory counts as unsent", u.holdsUnsentAudio(5))
        dir.setWritable(true)
        // Stop: one more attempt, which first writes the held body.
        val outcome = u.settle("s1")
        assertEquals(listOf(0), outcome.failed)
        assertTrue("written once there is room", File(dir, "chunk_0.body").exists())
        assertTrue(u.holdsUnsentAudio(5))
    }

    @Test
    fun aFolderWithBodiesButNoManifestIsRebuiltNotDeleted() = test {
        val dir = File(root, "s9").apply { mkdirs() }
        File(dir, "chunk_0.body").writeBytes(Multipart.body("loore-abc", chunk(0), key))
        File(dir, "chunk_1.body").writeBytes(Multipart.body("loore-def", chunk(1), key))
        File(dir, "manifest.json").writeText("{not json")
        val u = uploader()
        val requests = mutableListOf<ChunkUploader.UploadRequest>()
        val sent = mutableListOf<Int>()
        u.transport = { r -> requests += r; sent += indexOf(r); answer(202) }
        u.resumePending(5)
        waitFor { requests.size == 2 }
        assertEquals(listOf(0, 1), sent)
        assertEquals("multipart/form-data; boundary=loore-abc", requests[0].contentType)
        assertEquals("multipart/form-data; boundary=loore-def", requests[1].contentType)
        assertEquals(ChunkUploader.chunkPath("s9"), requests[0].url)
        waitFor { !File(dir, "chunk_1.body").exists() }
        assertFalse(File(dir, "chunk_0.body").exists())
    }

    @Test
    fun aFolderWithNeitherManifestNorBodiesIsStillCleared() = test {
        val dir = File(root, "s8").apply { mkdirs() }
        File(dir, "manifest.json.tmp").writeText("{")
        uploader().resumePending(5)
        assertFalse(dir.exists())
    }
}
