package org.loore.core.audio

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.time.Duration
import java.time.Instant
import java.util.concurrent.Executors

/**
 * Nothing that was recorded is lost (A.247): what a phone does with its
 * recorded chunks and with the server's word on their recording, against a
 * server that keeps every piece ([KeepingServer]).
 */
class RecordingsKeptTest {
    private val thread = Executors.newSingleThreadExecutor()
    private val main = thread.asCoroutineDispatcher()
    private val scope = CoroutineScope(SupervisorJob() + main)
    private val folder: File = Files.createTempDirectory("uploads").toFile()
    private val server = KeepingServer()

    @After
    fun tearDown() {
        scope.cancel()
        thread.shutdownNow()
        folder.deleteRecursively()
    }

    private fun test(block: suspend () -> Unit) = runBlocking(main) { block() }

    private suspend fun waitFor(what: String, condition: () -> Boolean) {
        repeat(600) {
            if (condition()) return
            delay(5)
        }
        throw AssertionError("still not: $what")
    }

    /** A phone's queue; [name] is its device key and its folder, so a second one of the same name is the app started again. */
    private inner class Phone(val name: String = "phone", account: Int = 5) {
        val root = File(folder, name)

        /** Everything the person was told, in order, with the kind of end before it. */
        val told = mutableListOf<String>()
        val copies = mutableListOf<String>()
        val queue = ChunkUploader(root, name, scope).apply {
            retryDelay = { 1L }
            transport = { server.upload(it) }
            release = { server.release(it, name) }
            onFatal = { _, m -> told += "fatal: $m" }
            onElsewhere = { _, m -> told += "elsewhere: $m" }
            onLimit = { _, m -> told += "limit: $m" }
            onRefused = { _, m -> told += "refused: $m" }
            onMessage = { _, m -> told += m }
            onSignedOut = { told += "signed out" }
            onBackgroundCopy = { copies += it }
            resumePending(account)
        }

        fun files(id: String) = File(root, id).list()?.sorted().orEmpty()
        fun records(id: String, vararg numbers: Int) = numbers.forEach { queue.enqueue(id, chunk(it)) }
        fun isEmpty() = root.list()!!.isEmpty()
    }

    private fun chunk(i: Int) = RecordedChunk(i, "$i ".repeat(20).toByteArray(), 15.0)
    private fun url(id: String) = ChunkUploader.chunkPath(id)
    private fun pieces(id: String) = server.recordings[id]?.pieces?.keys?.toList()

    private fun Phone.starts(id: String): Phone {
        server.start(id, name)
        queue.open(id, url(id))
        return this
    }

    // What leaves the phone

    @Test
    fun aChunkNamesItsDigestAndTheAccountItWasRecordedUnder() = test {
        val phone = Phone()
        var sent: Multipart.Parts? = null
        phone.queue.transport = { r -> sent = Multipart.unpack(r.body); server.upload(r) }
        phone.starts("s1").records("s1", 0)
        phone.queue.settle("s1")
        val c = chunk(0)
        assertTrue(sent!!.data.contentEquals(c.data))
        assertEquals(
            mapOf("chunk_index" to "0", "mime_type" to "audio/mp4", "device_key" to "phone", "sha256" to Multipart.digest(c.data), "recorded_by" to "5"),
            sent!!.fields,
        )
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", Multipart.digest("abc".toByteArray()))
    }

    /** The answer got lost, or it names other audio, or it isn't the server's: the chunk stays and goes again. */
    @Test
    fun onlyTheDigestOfThisVeryAudioLetsItGo() = test {
        val phone = Phone()
        val other = Multipart.digest("other".toByteArray())
        val answers = ArrayDeque(
            listOf(
                """{"chunk_index":0,"status":"stored","sha256":"$other","session_id":"s1","recording":"open"}""",
                "<html>Sign in to this network</html>",
                "",
            ),
        )
        var kept = 0
        phone.queue.transport = { r ->
            assertEquals(listOf("chunk_0.body", "manifest.json"), phone.files("s1"))
            val next = answers.removeFirstOrNull()
            if (next == null) server.upload(r) else ChunkUploader.UploadAnswer(200, next.toByteArray()).also { kept += 1 }
        }
        server.answersLost = 1
        phone.starts("s1").records("s1", 0)
        assertEquals(1, phone.queue.settle("s1").stored)
        assertEquals(3, kept)
        assertEquals("sent twice, held once", listOf("chunk s1 0", "chunk s1 0") to listOf(0), server.log to pieces("s1"))
        assertEquals(listOf("manifest.json"), phone.files("s1"))
    }

    @Test
    fun everyOtherAnswerKeepsTheChunkForTheNextLaunch() = test {
        val answers = listOf(
            400 to "", 400 to "digest_mismatch", 400 to "init_parse_failed", 400 to "chunk_index_out_of_range", 401 to "", 402 to "", 403 to "",
            404 to "", 404 to "session_unknown", 404 to "session_not_found", 409 to "session_taken_over", 409 to "", 413 to "", 413 to "chunk_too_large",
            413 to "recording_too_large", 422 to "", 429 to "", 500 to "", 503 to "session_busy", 302 to "",
        )
        for ((status, code) in answers) {
            val case = "$status $code"
            val id = "s-$status-$code"
            val phone = Phone()
            phone.starts(id)
            phone.queue.transport = { ChunkUploader.UploadAnswer(status, """{"error":"No.","code":"$code"}""".toByteArray()) }
            phone.records(id, 0)
            val outcome = phone.queue.settle(id)
            assertEquals(case, 0, outcome.stored)
            phone.queue.letGo(id)
            delay(20)
            assertTrue(case, phone.queue.holdsUnsentAudio(5))
            assertFalse("$case: not released while audio of it waits here", "release $id" in server.log)

            val later = Phone()
            waitFor("$case: sent at the next launch") { later.isEmpty() }
            assertEquals(case, listOf(0), pieces(id))
            assertTrue(case, server.recordings.getValue(id).released)
        }
    }

    /** Discarded on this phone while a chunk was on its way: what is left of it goes, and there is nothing to say. */
    @Test
    fun whatThePersonDiscardedHereLeavesThePhone() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        phone.queue.settle("s1")
        server.offline = true
        phone.records("s1", 1, 2)
        phone.queue.letGo("s1")
        waitFor("given up") { phone.copies.isNotEmpty() }
        server.recordings.getValue("s1").apply { ended = true; discardedBy = "phone" }
        server.offline = false
        phone.queue.tryAgain()
        waitFor("gone") { phone.isEmpty() }
        assertEquals(emptyList<String>(), phone.told)
        assertEquals("the first one said it", listOf("chunk s1 0", "chunk s1 1"), server.log)
    }

    /** Written by an earlier build, without a digest: wrapped anew, so that this server's word can be checked. */
    @Test
    fun aChunkAnEarlierBuildWroteIsConfirmedLikeAnyOther() = test {
        server.start("s1", "phone")
        val dir = File(folder, "phone/s1").apply { mkdirs() }
        File(dir, "chunk_0.body").writeBytes(Multipart.body("loore-abc", chunk(0), "phone"))
        File(dir, "manifest.json").writeText(
            """{"sessionId":"s1","uploadURL":"${url("s1")}","chunks":{"0":{"index":0,"status":"PENDING",""" +
                """"contentType":"multipart/form-data; boundary=loore-abc","attempts":0,"bytes":40}},"closed":false,"firstIndex":0,"account":5,"lastUploadAt":1}""",
        )
        server.answersLost = 1
        val phone = Phone()
        waitFor("sent and forgotten") { phone.isEmpty() }
        assertEquals(listOf("chunk s1 0", "chunk s1 0", "release s1"), server.log)
        assertEquals(sortedMapOf(0 to Multipart.digest(chunk(0).data)), server.recordings.getValue("s1").pieces)
    }

    // What became of the recording

    /** The phone lost its connection, and the person went on on the tablet: nothing of either is lost, and the phone says it once. */
    @Test
    fun anotherDeviceWentOnWithIt() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0, 1)
        waitFor("both sent") { pieces("s1") == listOf(0, 1) }
        server.offline = true
        phone.records("s1", 2, 3)
        waitFor("no connection") { phone.copies.isNotEmpty() }

        val tablet = Phone("tablet")
        assertEquals(10_000, tablet.queue.open("s1", url("s1"), server.claim("s1", "tablet")))
        server.offline = false
        tablet.records("s1", 10_000)
        // The phone still records.
        phone.records("s1", 4)
        waitFor("told") { phone.told.isNotEmpty() }
        phone.records("s1", 5) // the last one, cut when it stopped
        val outcome = phone.queue.settle("s1")
        assertEquals("not this phone's to finalize", KeepingServer.CONTINUED, outcome.elsewhere)
        assertEquals("elsewhere: ${KeepingServer.CONTINUED}", phone.told.single())
        phone.queue.letGo("s1")
        waitFor("forgotten") { phone.isEmpty() }

        tablet.records("s1", 10_001)
        assertEquals(10_002, tablet.queue.settle("s1").totalForFinalize)
        assertEquals(listOf(0, 1, 2, 3, 4, 5, 10_000, 10_001), pieces("s1"))
        assertFalse("it is still the tablet's", server.recordings.getValue("s1").released)
    }

    /** A form took the text, or it was sent or discarded elsewhere, while the phone was paused: what it says then gets a recording of its own. */
    @Test
    fun itEndedElsewhere() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        server.recordings.getValue("s1").ended = true
        phone.records("s1", 1, 2)
        waitFor("told") { phone.told.isNotEmpty() }
        phone.records("s1", 3)
        assertEquals(KeepingServer.MOVED, phone.queue.settle("s1").elsewhere)
        phone.queue.letGo("s1")
        waitFor("forgotten") { phone.isEmpty() }
        assertEquals("once for all of it", listOf("elsewhere: ${KeepingServer.MOVED}"), phone.told)
        assertEquals(listOf(0), pieces("s1"))
        assertEquals(listOf(1, 2, 3), pieces("s1-own"))
        assertTrue("offered at once", server.recordings.getValue("s1-own").released)
        assertEquals(listOf("release s1-own", "release s1"), server.log.takeLast(2))
    }

    /** The same for what was left on the phone when the app ended: no recording stops, the person learns where it went. */
    @Test
    fun aPartThatComesAfterItsRecordingEndedSaysWhereItWent() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        server.offline = true
        phone.records("s1", 1, 2)
        phone.queue.settle("s1")
        server.recordings.getValue("s1").ended = true
        server.offline = false
        val later = Phone()
        waitFor("sent and forgotten") { later.isEmpty() }
        assertEquals(listOf(KeepingServer.MOVED), later.told)
        assertEquals(listOf(1, 2), pieces("s1-own"))
        assertTrue(server.recordings.getValue("s1-own").released)
    }

    /** That a recording left here is another device's by now is no news: its last part is in it. */
    @Test
    fun aLatePartInItsPlaceIsNoNews() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        server.offline = true
        phone.records("s1", 1)
        phone.queue.settle("s1")
        phone.queue.letGo("s1")
        server.offline = false
        server.claim("s1", "tablet")
        phone.queue.tryAgain()
        waitFor("sent and forgotten") { phone.isEmpty() }
        assertEquals(emptyList<String>(), phone.told)
        assertEquals(listOf(0, 1), pieces("s1"))
    }

    /** The longest recording: it is finalized with what it holds, and what came after that is a recording of its own. */
    @Test
    fun aFullRecordingIsFinalizedAndTheRestIsKept() = test {
        server.longest = 3
        val phone = Phone().starts("s1")
        phone.records("s1", 0, 1, 2)
        waitFor("told") { phone.told.isNotEmpty() }
        assertEquals(listOf("limit: ${KeepingServer.FULL}"), phone.told)
        server.offline = true
        phone.records("s1", 3) // cut when it stopped
        val outcome = phone.queue.settle("s1")
        assertEquals("the rest does not hold up Stop", emptyList<Int>(), outcome.failed)
        assertEquals(3, outcome.totalForFinalize)
        assertNull(outcome.elsewhere)
        phone.queue.finished("s1")
        waitFor("given up") { phone.copies.isNotEmpty() }
        assertEquals(listOf("chunk_3.body", "manifest.json"), phone.files("s1"))

        server.offline = false
        server.recordings.getValue("s1").ended = true
        waitFor("sent and forgotten") { phone.queue.tryAgain(); phone.isEmpty() }
        assertEquals(listOf("limit: ${KeepingServer.FULL}", KeepingServer.MOVED), phone.told)
        assertEquals(listOf(3), pieces("s1-own"))
        assertEquals("only the recording of its own: the other one is finalized", listOf("release s1-own"), server.log.filter { "release" in it })
    }

    // Stop, and an earlier stretch

    /** This phone went on after a pause of the app: what an earlier stretch left here goes on being sent, and does not hold up Stop. */
    @Test
    fun anEarlierStretchDoesNotHoldUpStop() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        server.offline = true
        phone.records("s1", 1, 2)
        assertEquals(listOf(1, 2), phone.queue.settle("s1").failed)
        phone.queue.letGo("s1")
        waitFor("given up") { !phone.queue.hasInHand("s1") }

        server.offline = false
        phone.queue.transport = { r -> if (Multipart.unpack(r.body)!!.fields["chunk_index"] == "1") ChunkUploader.UploadAnswer(503, ByteArray(0)) else server.upload(r) }
        phone.queue.beforeClaim("s1")
        val first = phone.queue.open("s1", url("s1"), server.claim("s1", "phone"))
        phone.records("s1", first, first + 1)
        val outcome = phone.queue.settle("s1")
        assertEquals(emptyList<Int>(), outcome.failed)
        assertEquals(10_002, outcome.totalForFinalize)
        assertFalse("release s1" in server.log)

        server.recordings.getValue("s1").ended = true
        phone.queue.transport = { server.upload(it) }
        phone.queue.finished("s1")
        waitFor("the rest is sent") { phone.isEmpty() }
        assertEquals(listOf(0, 2, 10_000, 10_001), pieces("s1"))
        assertEquals(listOf(1), pieces("s1-own"))
        assertEquals(listOf(KeepingServer.MOVED), phone.told)
    }

    /** Without a connection each chunk is tried once; the first answer brings the others back, in order. */
    @Test
    fun whatGotNoAnswerGoesAgainWithTheFirstOneThatDoes() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        server.offline = true
        phone.records("s1", 1, 2, 3)
        waitFor("no connection") { phone.queue.outcome("s1").failed == listOf(1, 2, 3) && phone.copies.size == 3 }
        server.offline = false
        phone.records("s1", 4)
        waitFor("all sent") { pieces("s1") == listOf(0, 1, 2, 3, 4) }
        assertEquals(listOf(4, 1, 2, 3), server.log.drop(1).map { it.substringAfterLast(" ").toInt() })
    }

    /** While it is paused no chunk brings the connection's news: the answer to a sign of life does. */
    @Test
    fun aSignOfLifeThatIsAnsweredSendsWhatWaits() = test {
        var clock = Instant.parse("2026-12-01T10:00:00Z")
        val phone = Phone()
        phone.queue.now = { clock }
        phone.starts("s1").records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        clock = clock.plusSeconds(100)
        assertFalse("nothing waits", phone.queue.isQuiet("s1"))
        server.offline = true
        phone.records("s1", 1)
        waitFor("given up") { phone.copies.isNotEmpty() }
        assertTrue("the server heard nothing for more than a minute", phone.queue.isQuiet("s1"))
        server.offline = false
        phone.queue.answered("s1")
        waitFor("sent") { pieces("s1") == listOf(0, 1) }
        assertFalse(phone.queue.isQuiet("s1"))
        clock = clock.plus(Duration.ofSeconds(59))
        server.offline = true
        phone.records("s1", 2)
        assertFalse("confirmed less than a minute ago", phone.queue.isQuiet("s1"))
    }

    // Let go: the rest is sent, then the server is told

    @Test
    fun aRecordingLeftWithoutAConnectionIsSentAndReleasedWhenItIsBack() = test {
        val phone = Phone().starts("s1")
        server.offline = true
        phone.records("s1", 0, 1)
        phone.queue.letGo("s1")
        assertTrue("this phone still sends it: it doesn't offer it", phone.queue.hasInHand("s1"))
        waitFor("given up") { !phone.queue.hasInHand("s1") }
        assertFalse(phone.queue.backgroundPass("s1"))

        server.offline = false
        // The next recording is a chance for it.
        phone.starts("s2")
        waitFor("sent, released, forgotten") { phone.files("s1").isEmpty() }
        assertEquals(listOf("chunk s1 0", "chunk s1 1", "release s1"), server.log)
        assertTrue("the one that is being recorded is this phone's", phone.queue.hasInHand("s2"))
    }

    @Test
    fun aReleaseWithoutAnAnswerIsSentAgain() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        server.answersLost = 1
        phone.queue.letGo("s1")
        waitFor("a background copy asked for") { phone.copies == listOf("s1") }
        assertEquals("nothing to send, but not through with it", listOf("manifest.json"), phone.files("s1"))
        assertTrue(phone.queue.backgroundPass("s1"))
        assertTrue(phone.isEmpty())
        assertEquals(2, server.log.count { it == "release s1" })
    }

    /** "Continue recording" while a release is on its way: the server hears the release first, and none after the claim. */
    @Test
    fun noReleaseArrivesAfterTheClaim() = test {
        val phone = Phone().starts("s1")
        val gate = CompletableDeferred<Unit>()
        phone.queue.release = { gate.await(); server.release(it, "phone") }
        phone.records("s1", 0)
        phone.queue.letGo("s1")
        waitFor("sent") { pieces("s1") == listOf(0) }
        delay(20)
        val claim = scope.async { phone.queue.beforeClaim("s1"); server.claim("s1", "phone") }
        delay(20)
        assertFalse("it waits for the answer", claim.isCompleted)
        gate.complete(Unit)
        val first = claim.await()
        // What would release it meanwhile: the app comes to the front, another recording.
        phone.queue.tryAgain()
        phone.queue.open("s1", url("s1"), first)
        phone.records("s1", first)
        phone.queue.settle("s1")
        assertEquals(listOf("chunk s1 0", "release s1", "claim s1", "chunk s1 10000"), server.log)
        assertFalse(server.recordings.getValue("s1").released)
    }

    @Test
    fun aClaimGivenUpLeavesTheRecordingToWhoeverWantsIt() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        server.offline = true
        phone.queue.letGo("s1")
        waitFor("given up") { !phone.queue.hasInHand("s1") }
        server.offline = false
        phone.queue.beforeClaim("s1")
        phone.queue.tryAgain()
        waitFor("its rest is sent") { pieces("s1") == listOf(0) }
        delay(20)
        assertFalse("not while the claim is on its way", "release s1" in server.log)
        phone.queue.letGo("s1")
        waitFor("released and forgotten") { phone.isEmpty() }
        assertTrue(server.recordings.getValue("s1").released)
    }

    /** The claim's answer never came: it may have reached the server, which would keep the recording for this phone. */
    @Test
    fun aClaimWithoutAnAnswerIsReleasedThoughNothingOfTheRecordingIsHere() = test {
        val phone = Phone()
        server.start("s1", "tablet")
        phone.queue.beforeClaim("s1")
        server.claim("s1", "phone")
        phone.queue.letGo("s1")
        waitFor("released") { server.recordings.getValue("s1").released }
        // One nobody was about to claim is no business of this phone's.
        phone.queue.letGo("s2")
        delay(20)
        assertEquals(listOf("claim s1", "release s1"), server.log)
    }

    // Whoever asks for the text

    /** A form takes a recording up whose last pieces are still here: they go first. */
    @Test
    fun whatIsStillHereIsSentBeforeTheTextIsAskedFor() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        assertFalse("it is being recorded", phone.queue.sendRest("s1"))
        server.offline = true
        phone.records("s1", 1, 2)
        phone.queue.letGo("s1")
        waitFor("given up") { !phone.queue.hasInHand("s1") }
        assertFalse(phone.queue.sendRest("s1"))
        assertTrue(phone.queue.hasUnsent("s1"))
        server.offline = false
        assertTrue(phone.queue.sendRest("s1"))
        assertEquals(listOf(0, 1, 2), pieces("s1"))
        assertTrue("and it is released", server.recordings.getValue("s1").released && phone.isEmpty())
        assertTrue("nothing of it is here", phone.queue.sendRest("s1"))
    }

    /** The list of unfinished recordings is asked for once this phone's own are sent and released. */
    @Test
    fun theReleasesAreWaitedForWithWhatIsSentBeforeThem() = test {
        val phone = Phone().starts("s1")
        val send = phone.queue.transport
        phone.queue.transport = { r -> delay(20); send(r) }
        phone.records("s1", 0, 1)
        assertFalse(phone.queue.isStopping("s1"))
        phone.queue.close("s1")
        assertTrue("stopped, and not finalized yet", phone.queue.isStopping("s1"))
        phone.queue.letGo("s1")
        assertTrue(phone.queue.hasInHand("s1") && !phone.queue.isStopping("s1"))
        phone.queue.awaitReleases()
        assertTrue(server.recordings.getValue("s1").released)
        assertFalse(phone.queue.hasInHand("s1"))
    }

    // Two accounts on one phone

    /**
     * The record of what is in the folder can't be read. The pieces say whose they are, and that account's they stay:
     * not sent under another sign-in, not deleted when that one signs out.
     */
    @Test
    fun audioWhoseRecordCannotBeReadBelongsToTheAccountItsPiecesName() = test {
        server.offline = true
        val recorded = Phone(account = 5).starts("s1")
        recorded.records("s1", 0, 1)
        waitFor("written") { recorded.files("s1").size == 3 }
        recorded.queue.hold()
        for (gone in listOf(true, false)) {
            File(recorded.root, "s1/manifest.json").apply { if (gone) delete() else writeText("{not json") }
            server.offline = false

            val another = Phone(account = 7)
            delay(20)
            assertFalse(another.queue.holdsUnsentAudio(7))
            assertTrue(another.queue.holdsUnsentAudio(5))
            assertTrue(another.queue.backgroundPass("s1").not())
            another.queue.reset(7)
            assertEquals(emptyList<String>(), server.log)
            assertTrue(another.files("s1").containsAll(listOf("chunk_0.body", "chunk_1.body")))
        }

        val again = Phone(account = 5)
        waitFor("sent and released") { again.isEmpty() }
        assertEquals(listOf("chunk s1 0", "chunk s1 1", "release s1"), server.log)
    }

    /** It is not known whose audio it is: nobody's sign-in sends it, and no sign-out deletes it. */
    @Test
    fun audioThatNamesNobodyOrTwoAccountsStaysUntouched() = test {
        val root = File(folder, "phone")
        fun piece(id: String, number: Int, account: Int?) = File(root, "$id/chunk_$number.body").apply {
            parentFile.mkdirs()
            writeBytes(Multipart.body("b$number", chunk(number), "phone", recordedBy = account))
        }
        piece("nobody", 0, null)
        piece("both", 0, 5)
        piece("both", 1, 7)
        fun audio() = root.walk().filter { it.name.endsWith(".body") }.associate { it.path to it.readBytes().toList() }
        val before = audio()
        assertEquals(3, before.size)
        for (account in listOf(5, 7)) {
            val phone = Phone(account = account)
            for (id in listOf("nobody", "both")) assertTrue("nothing to do here", phone.queue.backgroundPass(id))
            phone.queue.tryAgain()
            delay(20)
            for (owner in listOf(5, 7, null)) assertFalse("nothing is asked about it at a sign-out", phone.queue.holdsUnsentAudio(owner))
            phone.queue.reset(if (account == 5) 5 else null)
            assertEquals(before, audio())
        }
        assertEquals(emptyList<String>(), server.log)
    }

    // The sign-in ended

    @Test
    fun whenTheSignInHasEndedTheQueueWaitsForThatAccount() = test {
        val phone = Phone().starts("s1")
        var signedIn = false
        var tries = 0
        phone.queue.transport = { r -> tries += 1; if (signedIn) server.upload(r) else ChunkUploader.UploadAnswer(401, "{}".toByteArray()) }
        phone.records("s1", 0)
        waitFor("told") { phone.told.isNotEmpty() }
        phone.records("s1", 1)
        waitFor("tried again with the next one") { tries == 2 }
        val outcome = phone.queue.settle("s1")
        assertEquals(listOf("signed out"), phone.told)
        assertEquals(listOf(0, 1), outcome.failed)
        phone.queue.letGo("s1")

        // The recorder still writes one more while the person signs in again.
        phone.starts("s2").records("s2", 0)
        phone.queue.hold()
        phone.records("s2", 1)
        signedIn = true
        phone.queue.resumePending(5)
        waitFor("both sent") { pieces("s1") == listOf(0, 1) && pieces("s2") == listOf(0, 1) }
        waitFor("the one left is through") { phone.files("s1").isEmpty() }
        assertTrue("the other one is still being recorded", phone.queue.hasInHand("s2"))
        assertFalse("release s2" in server.log)
        phone.records("s2", 2)
        assertEquals(3, phone.queue.settle("s2").totalForFinalize)
    }

    /** A file that can't be read is not taken for a missing connection: the others go. */
    @Test
    fun aChunkThatCannotBeReadHoldsUpNothing() = test {
        val phone = Phone().starts("s1")
        phone.records("s1", 0)
        waitFor("sent") { pieces("s1") == listOf(0) }
        val gate = CompletableDeferred<Unit>()
        phone.queue.transport = { r -> gate.await(); server.upload(r) }
        phone.records("s1", 1, 2, 3)
        File(phone.root, "s1/chunk_2.body").apply { delete(); mkdir() }
        gate.complete(Unit)
        assertEquals(listOf(2), phone.queue.settle("s1").failed)
        assertEquals(listOf(0, 1, 3), pieces("s1"))
    }
}
