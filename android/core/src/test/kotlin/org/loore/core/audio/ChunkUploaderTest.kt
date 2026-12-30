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
import org.junit.Assert.assertNull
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
        val body = request.body.toString(Charsets.ISO_8859_1)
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
            bodies += r.body.toString(Charsets.ISO_8859_1)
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
        assertFalse("without a live conversation nothing is said of one", bodies.any { it.contains("store_only") })
        assertEquals("stored chunks leave no files behind", listOf("manifest.json"), files("s1"))
        u.forget("s1")
        assertFalse(File(root, "s1").exists())
    }

    @Test
    fun aChunkPastTheRecordingsLimitWaitsOnThePhone() = test {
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
        assertEquals("the refused chunks stay", listOf("chunk_3.body", "chunk_4.body", "chunk_5.body", "manifest.json"), files("s20"))
        assertTrue("WorkManager has nothing to do for them now", u.backgroundPass("s20"))
        assertEquals(4, sent.size)

        // The next launch tries them again: a server that keeps them may be there by then.
        val relaunched = uploader()
        val resent = mutableListOf<Int>()
        relaunched.transport = { r -> resent += indexOf(r); answer(202) }
        relaunched.resumePending()
        waitFor { !File(root, "s20").exists() }
        assertEquals(listOf(3, 4, 5), resent)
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
    fun aChunkAfterTheFinalizeIsKeptQuietlyNotTheBound() = test {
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
        waitFor { sent.size == 2 }
        u.enqueue("s23", chunk(2))
        val outcome = u.settle("s23")
        assertEquals(emptyList<String>(), said)
        assertEquals("later chunks go; once more at Stop", listOf(0, 1, 2, 1), sent)
        assertEquals(2, outcome.stored)
        assertEquals(0, outcome.beyond)
        assertEquals(listOf(1), outcome.failed)
        assertEquals(listOf("chunk_1.body", "manifest.json"), files("s23"))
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
        assertEquals("Stop doesn't wait for each: the others would miss the same connection", listOf(null, null), listOf(attempts[2], attempts[3]))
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
        waitFor { !File(root, "s9").exists() }
        assertEquals(listOf(0, 1), sent)
        assertFalse("sent, released and forgotten", File(root, "s9").exists())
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
        assertEquals("it may be the server's own trouble: the audio stays", listOf("chunk_0.body", "chunk_1.body", "manifest.json"), files("s4"))

        // The next launch tries it once more.
        val relaunched = uploader()
        val resent = mutableListOf<Int>()
        relaunched.transport = { r -> resent += indexOf(r); answer(202) }
        relaunched.resumePending()
        waitFor { !File(root, "s4").exists() }
        assertEquals(listOf(0, 1), resent)
    }

    /** A server before A.247 takes nothing more of a recording another device continued, or that it no longer has. */
    @Test
    fun aRecordingThatIsElsewhereOnAnOlderServerStopsHereAndStaysOnThePhone() = test {
        val cases = listOf(
            Triple("s5", 409, "session_taken_over") to
                "This recording was continued in another tab or on another device, so recording stopped here. ${ChunkUploader.KEPT_MESSAGE}",
            Triple("s13", 404, "session_not_found") to
                "This recording was ended in another tab or on another device, so recording stopped here. ${ChunkUploader.KEPT_MESSAGE}",
        )
        for ((case, sentence) in cases) {
            val (sid, status, code) = case
            val u = uploader()
            val said = mutableListOf<String>()
            u.onElsewhere = { _, m -> said += m }
            u.onFatal = { _, m -> said += "fatal: $m" }
            var calls = 0
            u.transport = {
                calls += 1
                answer(status, """{"error":"Some words of the server's","code":"$code"}""")
            }
            u.resumePending(account = 5)
            u.open(sid, "http://x/c")
            u.enqueue(sid, chunk(0))
            u.enqueue(sid, chunk(1))
            val outcome = u.settle(sid)
            assertEquals("once, and once more at Stop", 2, calls)
            assertEquals(listOf(sentence), said)
            assertEquals(sentence, outcome.elsewhere)
            assertEquals(null, outcome.fatalMessage)
            assertTrue(u.holdsUnsentAudio(5))
            assertEquals(listOf("chunk_0.body", "chunk_1.body", "manifest.json"), files(sid))
            u.reset(5)
        }
    }

    @Test
    fun aSessionClaimedBackAfterATakeoverUploadsAgain() = test {
        val u = uploader()
        var takenOver = true
        val sent = mutableListOf<Int>()
        u.transport = { r ->
            if (takenOver) {
                answer(409, """{"code":"session_taken_over"}""")
            } else {
                sent += indexOf(r)
                answer(202)
            }
        }
        u.open("s6", "http://x/c")
        u.enqueue("s6", chunk(0))
        assertNotNull(u.settle("s6").elsewhere)
        takenOver = false
        val first = u.open("s6", "http://x/c", firstIndex = 3)
        assertEquals(3, first)
        u.enqueue("s6", chunk(3))
        val outcome = u.settle("s6")
        assertEquals("what was refused then goes now", listOf(0, 3), sent)
        assertEquals(2, outcome.stored)
        assertEquals(null, outcome.elsewhere)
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
        val said = mutableListOf<String>()
        u.onMessage = { _, m -> said += m }
        u.transport = { answer(200, """{"message":"Chunk already uploaded"}""") }
        u.open("s10", "http://x/c")
        u.enqueue("s10", chunk(0))
        assertEquals(1, u.settle("s10").stored)
        assertEquals("an older server's word is not for the person", emptyList<String>(), said)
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
        relaunched.transport = { r ->
            sent += indexOf(r)
            assertEquals("whose it is is only guessed", null, Multipart.unpack(r.body)!!.fields["recorded_by"])
            answer(404, """{"code":"session_not_found"}""")
        }
        relaunched.resumePending(account = 5)
        relaunched.settle("s12")
        assertEquals(listOf(0, 0), sent)
        assertTrue("an adopted queue may be another account's: a not-found deletes nothing", File(root, "s12/chunk_0.body").exists())
    }

    /** The last piece is lost on the way, and the server has ended the recording before it is sent again. */
    @Test
    fun aPieceThatComesAfterTheServersEndSaysSo() = test {
        val u = uploader()
        var tries = 0
        u.transport = { r ->
            when {
                indexOf(r) == 0 -> answer(202)
                ++tries <= 2 -> throw IOException("lost")
                else -> answer(400, """{"error":"Streaming session is not active","code":"session_not_active"}""")
            }
        }
        u.open("s15", "http://x/c")
        u.enqueue("s15", chunk(0))
        u.enqueue("s15", chunk(1))
        val outcome = u.settle("s15")
        assertEquals(listOf(1), outcome.failed)
        assertEquals(1, outcome.stored)
        assertTrue(outcome.isOver)
        assertNull("nothing is wrong with it", outcome.fatalMessage)
        // Any other refusal says nothing about the recording.
        u.transport = { answer(400, """{"error":"No chunk"}""") }
        u.open("s16", "http://x/c")
        u.enqueue("s16", chunk(0))
        val other = u.settle("s16")
        assertEquals(listOf(0), other.failed)
        assertFalse(other.isOver)
    }

    /**
     * A live conversation that was left: the server says only at its end whether something of the recording has no
     * answer yet. Until then nothing is released, and then it is, also when nothing of it is on the phone any more.
     */
    @Test
    fun whatALiveConversationLeftIsReleasedOnlyWhenItSaysSo() = test {
        val u = uploader()
        var online = true
        val order = mutableListOf<String>()
        u.transport = { r -> if (!online) throw IOException("offline") else { order += "chunk ${indexOf(r)}"; answer(202) } }
        u.release = { order += "release $it"; true }
        u.open("s17", "http://x/c")
        u.enqueue("s17", chunk(0))
        u.settle("s17")
        assertEquals("only sent", listOf("chunk 0"), order)
        u.offer("s17")
        assertEquals(listOf("chunk 0", "release s17"), order)

        // Its turn has forgotten it meanwhile.
        order.clear()
        u.open("s18", "http://x/c")
        u.enqueue("s18", chunk(0))
        u.settle("s18")
        u.finished("s18")
        u.offer("s18")
        assertEquals(listOf("chunk 0", "release s18"), order)

        // A piece is still here: the recording isn't given free before it is there.
        order.clear()
        u.open("s19", "http://x/c")
        u.enqueue("s19", chunk(0))
        u.settle("s19")
        online = false
        u.enqueue("s19", chunk(1))
        u.settle("s19")
        u.finished("s19")
        u.offer("s19")
        assertEquals(listOf("chunk 0"), order)
        online = true
        u.tryAgain()
        u.awaitReleases()
        assertEquals(listOf("chunk 0", "chunk 1", "release s19"), order)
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
        u.transport = { r -> bodies += r.body; throw IOException("offline") }
        u.open("s19", "http://x/c")
        u.enqueue("s19", chunk(0))
        u.enqueue("s19", RecordedChunk(0, ByteArray(32) { 99 }, 1.0))
        u.settle("s19")
        assertTrue(bodies.isNotEmpty())
        assertTrue(bodies.all { b -> b.toString(Charsets.ISO_8859_1).contains(String(ByteArray(32) { 0 }, Charsets.ISO_8859_1)) })
    }

    /** The app ended while recording: nobody records it any more, however long ago that was. */
    @Test
    fun aRelaunchReleasesTheRecordingsTheKilledAppLeft() = test {
        val u = uploader()
        u.transport = { answer(202) }
        u.open("s24", "http://x/c")
        u.enqueue("s24", chunk(0))
        u.open("s26", "http://x/c") // nothing of it reached the queue
        waitFor { u.outcome("s24").stored == 1 }
        val relaunched = uploader().apply { now = { Instant.now().plus(Duration.ofDays(3)) } }
        val released = mutableListOf<String>()
        relaunched.release = { released += it; true }
        relaunched.resumePending()
        waitFor { released.size == 2 }
        assertEquals(setOf("s24", "s26"), released.toSet())
        waitFor { root.list()!!.isEmpty() }
        assertEquals("nothing of them is left to do", emptyList<String>(), root.list()!!.toList())
    }

    @Test
    fun aRelaunchSendsWhatIsLeftAndThenReleases() = test {
        val u = uploader()
        u.transport = { throw IOException("offline") }
        u.open("s27", "http://x/c")
        repeat(2) { u.enqueue("s27", chunk(it)) }
        delay(20)
        val relaunched = uploader()
        val order = mutableListOf<String>()
        relaunched.transport = { r -> order += "chunk ${indexOf(r)}"; answer(202) }
        relaunched.release = { order += "release $it"; true }
        relaunched.resumePending()
        assertTrue("its rest is being sent: this phone does not offer it", relaunched.hasInHand("s27"))
        waitFor { !File(root, "s27").exists() }
        assertEquals(listOf("chunk 0", "chunk 1", "release s27"), order)
        assertFalse(relaunched.hasInHand("s27"))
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
            mutableMapOf(
                2 to ChunkUploader.ChunkRecord(2, ChunkUploader.ChunkStatus.FAILED, "multipart/form-data; boundary=b", 3, 120, "ab12"),
                3 to ChunkUploader.ChunkRecord(3, ChunkUploader.ChunkStatus.STORED, "multipart/form-data; boundary=c", 1, 9, null, "own1"),
            ),
            closed = true, firstIndex = 2, account = 5, serverHeld = 2, adopted = true, accountDeletedOn = Instant.ofEpochMilli(5678),
            toRelease = mutableSetOf("own1"), said = mutableSetOf("A \"sentence\"."),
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
        val dir = File(root, "s1")
        val fromMemory = mutableListOf<Boolean>()
        u.transport = { r -> sent += indexOf(r); fromMemory += !File(dir, "chunk_${indexOf(r)}.body").exists(); answer(202) }
        u.open("s1", "https://x/api/drafts/streaming/s1/audio-chunk")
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
        File(dir, "chunk_0.body").writeBytes(Multipart.body("loore-abc", chunk(0), key, recordedBy = 5))
        File(dir, "chunk_1.body").writeBytes(Multipart.body("loore-def", chunk(1), key, recordedBy = 5))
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
