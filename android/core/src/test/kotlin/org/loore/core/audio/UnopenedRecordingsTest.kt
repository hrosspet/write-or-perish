package org.loore.core.audio

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.call.CallControllerTest
import org.loore.core.call.CallMicrophone
import org.loore.core.net.ApiError
import org.loore.core.voice.FakeVoiceBackend
import org.loore.core.voice.StreamingInitResponse
import org.loore.core.voice.VoiceBackend
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.Instant
import java.time.ZoneOffset
import kotlin.coroutines.CoroutineContext
import kotlin.coroutines.EmptyCoroutineContext

/** Voice was left before the server had opened the recording: what was said is not lost. */
@OptIn(ExperimentalCoroutinesApi::class)
class UnopenedRecordingsTest {
    private val folder: File = Files.createTempDirectory("unopened").toFile()
    private val root = File(folder, "waiting")

    @After
    fun tearDown() {
        folder.deleteRecursively()
    }

    internal class Encoder : AacEncoder {
        private var held = 0
        override var failed = false
        override fun encode(pcm: ShortArray, count: Int): List<ByteArray> {
            held += count
            return List(held / 1024) { ByteArray(100) { 7 } }.also { held %= 1024 }
        }
        override fun drain(): List<ByteArray> = emptyList()
        override fun release() = Unit
    }

    /** Its answers to the start, in their order; the last one stays. */
    private class Server : VoiceBackend by FakeVoiceBackend({ 0.0 }) {
        val answers = ArrayDeque<Result<StreamingInitResponse>>()
        val asked = ArrayList<Pair<Int?, String>>()
        val released = ArrayList<String>()

        /** What happens on the phone before the answer to a start is there. */
        var meanwhile: () -> Unit = {}
        override suspend fun startSession(parentId: Int?, aiUsage: String): StreamingInitResponse {
            asked += parentId to aiUsage
            meanwhile()
            return (if (answers.size > 1) answers.removeFirst() else answers.first()).getOrThrow()
        }

        override suspend fun release(sessionId: String) {
            released += sessionId
        }
    }

    private val server = Server()
    private val sent = ArrayList<Pair<String, Boolean>>() // address, begins with the header
    private var offered = 0
    private var idle = 0
    private val refused = ArrayList<String>()
    private var clock = Instant.parse("2026-12-29T12:00:00Z")

    private val opens = Result.success(StreamingInitResponse("sid-9", 7, null))
    private val offline = Result.failure<StreamingInitResponse>(ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline"))
    private fun answers(status: Int, body: String) =
        Result.failure<StreamingInitResponse>(ApiError.from(status, "application/json", body))

    /** The app, as it is after a start with [account] signed in. */
    private fun TestScope.app(
        account: Int? = 5, scope: CoroutineScope = this, isOnline: Boolean = true, notes: RecordingNotes = RecordingNotes { },
        storage: CoroutineContext = EmptyCoroutineContext, encoding: () -> Unit = {},
    ): Pair<ChunkUploader, UnopenedRecordings> {
        val uploader = ChunkUploader(File(folder, "queue"), "KEY", scope)
        uploader.transport = { r ->
            if (!isOnline) throw IOException("offline")
            val text = r.readBody().toString(Charsets.ISO_8859_1)
            val start = text.indexOf("\r\n\r\n") + 4
            sent += r.url to (text.substring(start + 4, start + 8) == "ftyp")
            ChunkUploader.UploadAnswer(202, "{}".toByteArray())
        }
        if (account != null) uploader.resumePending(account)
        val unopened = UnopenedRecordings(
            root, uploader, scope, server, { Encoder().also { encoding() } }, notes, segmentSeconds = 1.0, storage = storage, now = { clock },
        )
        unopened.onOffered = { offered += 1 }
        unopened.onIdle = { idle += 1 }
        unopened.onRefused = { refused += it }
        return uploader to unopened
    }

    /** Four seconds, as the conversation hands them over. */
    private fun sound(): PcmSource {
        val sound = CallControllerTest.Sound()
        val microphone = CallMicrophone(sound)
        repeat(200) { sound.hear(1000) }
        microphone.close()
        return microphone
    }

    /** Record is pressed, they speak, and Voice is left before the recording is open. */
    private fun UnopenedRecordings.say(parentId: Int?) {
        pressed()
        keep(sound(), parentId, "chat")
    }

    private val waiting: Int get() = root.listFiles()?.size ?: 0

    @Test
    fun itIsSentAsSoonAsTheServerOpensARecording() = runTest {
        server.answers += listOf(offline, answers(503, "{}"), opens)
        val (uploader, unopened) = app()
        unopened.say(7)
        assertTrue("the app stays awake", unopened.isSaving)
        runCurrent()
        assertEquals("it is on the phone meanwhile", 1, waiting)
        assertTrue("signing out asks about it", unopened.holds(5))
        advanceUntilIdle()
        assertEquals("under the same node, with the same AI usage", List(3) { 7 to "chat" }, server.asked)
        assertTrue("${sent.size} pieces", sent.size >= 4)
        assertEquals("its header first, and once", listOf(true) + List(sent.size - 1) { false }, sent.map { it.second })
        assertTrue(sent.all { "sid-9" in it.first })
        assertEquals("the server may offer it", listOf("sid-9"), server.released)
        assertEquals(1, offered)
        assertEquals(1, idle)
        assertFalse(unopened.isSaving)
        assertEquals(0, waiting)
        assertFalse(uploader.holdsUnsentAudio(5))
    }

    /** The app is closed before the server ever answered. */
    @Test
    fun itWaitsForTheNextStartOfTheApp() = runTest {
        server.answers += offline
        val (_, before) = app()
        before.say(null)
        advanceUntilIdle()
        assertEquals(UnopenedRecordings.WAITS_SECONDS.size, server.asked.size)
        assertFalse("the app needn't stay awake for ever", before.isSaving)
        assertEquals(1, waiting)

        server.answers.clear()
        server.answers += opens
        val (_, other) = app(account = 6)
        other.sendAll()
        advanceUntilIdle()
        assertTrue("another account's sign-in sends nothing of it", sent.isEmpty())
        assertFalse(other.holds(6))

        val (_, after) = app()
        after.sendAll()
        after.sendAll()
        advanceUntilIdle()
        assertTrue(sent.size >= 4)
        assertTrue(sent.first().second)
        assertEquals("once", 1, server.released.size)
        assertEquals(1, offered)
        assertEquals(0, waiting)
    }

    /** The app said that the words are kept. A refusal may pass, so they stay, and are sent when it has. */
    @Test
    fun aRefusalKeepsTheWords() = runTest {
        for ((status, body) in listOf(
            402 to """{"error":"monthly_spend_limit_reached","message":"The limit."}""",
            403 to """{"error":"AI may not read this.","code":"ai_usage_none","scope":"thread"}""",
            409 to """{"error":"A change waits.","code":"approval_pending","pending":1}""",
            429 to """{"error":"Too many recordings.","code":"too_many_recordings"}""",
        )) {
            server.answers.clear()
            server.answers += answers(status, body)
            server.asked.clear()
            sent.clear()
            offered = 0
            val (_, unopened) = app()
            unopened.say(7)
            advanceUntilIdle()
            assertEquals("$status: not again and again", 1, server.asked.size)
            assertEquals("$status: it stays on the phone", 1, waiting)
            assertFalse(unopened.isSaving)
            assertTrue(unopened.holds(5))
            unopened.sendAll()
            advanceUntilIdle()
            assertEquals("$status: tried when Voice is opened", 2, server.asked.size)
            assertEquals(1, waiting)

            server.answers.clear()
            server.answers += opens
            val (_, after) = app()
            after.sendAll()
            advanceUntilIdle()
            assertEquals("$status: and sent when the refusal has passed", 1, offered)
            assertTrue(sent.size >= 4)
            assertEquals(0, waiting)
        }
        assertEquals("said once each", listOf("The limit.", "AI may not read this.", "A change waits.", "Too many recordings."), refused)
    }

    /** The Voice screen shows what waits, until the server has it or the person discards it. */
    @Test
    fun whatWaitsIsShown() = runTest {
        server.answers += listOf(opens, offline)
        val (_, unopened) = app()
        unopened.say(7)
        advanceUntilIdle()
        assertTrue("nothing, when it is sent at once", unopened.waiting.value.isEmpty())

        clock = Instant.parse("2026-12-29T20:00:00Z")
        unopened.say(7)
        advanceUntilIdle()
        clock = Instant.parse("2026-12-29T21:00:00Z")
        unopened.say(7)
        advanceUntilIdle()
        val both = unopened.waiting.value
        assertEquals("the oldest first", listOf(20, 21), both.map { it.saidAt.atZone(ZoneOffset.UTC).hour })
        assertTrue("$both", both.all { it.seconds in 3.5..4.5 && it.refusal == null })

        val (_, after) = app()
        assertTrue(after.waiting.value.isEmpty())
        server.answers.clear()
        server.answers += answers(402, """{"error":"monthly_spend_limit_reached","message":"The limit."}""")
        after.sendAll()
        advanceUntilIdle()
        assertEquals("after a new start, too", both.map { it.copy(refusal = "The limit.") }, after.waiting.value)
        assertEquals("the reason is said once for both", listOf("The limit."), refused)

        after.discard(both[0].name)
        assertEquals(1, waiting)
        assertEquals(both[1].name, after.waiting.value.single().name)
        after.sendAll()
        after.discard(both[1].name)
        server.answers.clear()
        server.answers += opens
        advanceUntilIdle()
        assertEquals("also while it is tried", 0, waiting)
        assertTrue(after.waiting.value.isEmpty())
        assertEquals("only the first of the three", 1, offered)
        assertFalse(after.holds(5))
    }

    /** A signed-out phone shows nothing of it, and the next account neither. */
    @Test
    fun whatWaitsIsShownToItsAccountOnly() = runTest {
        server.answers += offline
        val (uploader, unopened) = app()
        unopened.say(7)
        advanceUntilIdle()
        assertEquals(1, unopened.waiting.value.size)
        unopened.hold()
        uploader.hold()
        assertTrue(unopened.waiting.value.isEmpty())
        uploader.resumePending(6)
        unopened.sendAll()
        advanceUntilIdle()
        assertTrue(unopened.waiting.value.isEmpty())
        assertEquals(1, waiting)
    }

    /** The phone's storage is full: the words are kept as long as the app runs. */
    @Test
    fun aFullStorage() = runTest {
        root.writeText("no folder can be made here")
        server.answers += offline
        val (_, unopened) = app()
        unopened.say(7)
        advanceUntilIdle()
        assertTrue(unopened.holds(5))
        assertEquals(1, unopened.waiting.value.size)
        server.answers.clear()
        server.answers += opens
        unopened.sendAll()
        advanceUntilIdle()
        assertEquals(1, offered)
        assertTrue(unopened.waiting.value.isEmpty())
        assertFalse(unopened.holds(5))
    }

    /** The entry it was said under is deleted meanwhile: it becomes a recording of its own. */
    @Test
    fun aDeletedThreadDoesNotTakeTheWordsWithIt() = runTest {
        server.answers += listOf(answers(404, """{"error":"Not found"}"""), opens)
        val (_, unopened) = app()
        unopened.say(7)
        advanceUntilIdle()
        assertEquals(listOf<Pair<Int?, String>>(7 to "chat", null to "chat"), server.asked)
        assertEquals(1, offered)
        assertTrue(refused.isEmpty())
    }

    @Test
    fun whatMayPassIsNoRefusal() = runTest {
        server.answers += listOf(answers(429, """{"error":"Slow down."}"""), answers(408, "{}"), answers(502, ""), opens)
        val (_, unopened) = app()
        unopened.say(7)
        advanceUntilIdle()
        assertTrue(refused.isEmpty())
        assertEquals(1, offered)
    }

    @Test
    fun thePersonsSignOutDeletesIt() = runTest {
        server.answers += offline
        val (_, unopened) = app()
        unopened.say(7)
        runCurrent()
        unopened.delete(5)
        assertEquals(0, waiting)
        server.answers.clear()
        server.answers += opens
        advanceUntilIdle()
        assertEquals("nothing is tried any more", 1, server.asked.size)
        assertFalse(unopened.isSaving)
        assertEquals(0, waiting)
        assertTrue(sent.isEmpty())
    }

    /** The sign-in ended by itself (401): it waits for the same account. */
    @Test
    fun aSignOutByTheSystemKeepsIt() = runTest {
        server.answers += answers(401, "{}")
        val (uploader, unopened) = app()
        unopened.say(7)
        runCurrent()
        unopened.hold()
        uploader.hold()
        unopened.sendAll()
        advanceUntilIdle()
        assertEquals("nothing goes out while nobody is signed in", 1, server.asked.size)
        assertEquals(1, waiting)
        assertTrue(refused.isEmpty())

        server.answers.clear()
        server.answers += opens
        uploader.resumePending(5)
        unopened.sendAll()
        advanceUntilIdle()
        assertEquals(1, offered)
        assertEquals(0, waiting)
    }

    /** The start itself is answered with 401: the sign-in ends inside the try. Nothing of it is shown after that. */
    @Test
    fun aSignInThatEndsWithTheAnswer() = runTest {
        server.answers += answers(401, "{}")
        val (uploader, unopened) = app()
        server.meanwhile = {
            unopened.hold()
            uploader.hold()
        }
        unopened.say(7)
        advanceUntilIdle()
        assertEquals("no further try", 1, server.asked.size)
        assertEquals("it is kept", 1, waiting)
        assertTrue("and shown to nobody", unopened.waiting.value.isEmpty())
        assertFalse(unopened.isSaving)

        // Somebody else signs in on this phone.
        server.meanwhile = {}
        uploader.resumePending(6)
        unopened.sendAll()
        advanceUntilIdle()
        assertTrue(unopened.waiting.value.isEmpty())
        unopened.discard(root.listFiles()!!.single().name)
        advanceUntilIdle()
        assertEquals("not theirs to discard", 1, waiting)
        assertEquals(1, server.asked.size)

        uploader.hold()
        uploader.resumePending(5)
        server.answers.clear()
        server.answers += answers(402, """{"error":"monthly_spend_limit_reached","message":"The limit."}""")
        unopened.sendAll()
        advanceUntilIdle()
        assertEquals("its account sees it", listOf(5), unopened.waiting.value.map { it.account })
        unopened.discard(unopened.waiting.value.single().name)
        advanceUntilIdle()
        assertEquals("and may discard it", 0, waiting)
    }

    /** Another account is signed in by the time the answer is there, whatever the answer is. */
    @Test
    fun anAnswerThatComesUnderAnotherAccount() = runTest {
        for (answer in listOf(answers(403, """{"error":"AI may not read this."}"""), answers(404, "{}"), offline, opens)) {
            server.answers.clear()
            server.answers += answer
            server.asked.clear()
            val (uploader, unopened) = app()
            server.meanwhile = {
                unopened.hold()
                uploader.hold()
                uploader.resumePending(6)
                unopened.sendAll()
            }
            unopened.say(7)
            advanceUntilIdle()
            assertEquals("$answer", 1, server.asked.size)
            assertTrue("$answer", unopened.waiting.value.isEmpty())
            assertEquals("$answer: it waits for its account", 1, waiting)
            root.deleteRecursively()
        }
        assertTrue("nothing is said to them", refused.isEmpty())
        assertTrue(sent.isEmpty())
        assertEquals(0, offered)
    }

    /** The app ends while the usual queue takes the pieces over: the next start goes on with the same recording. */
    @Test
    fun anAppThatEndsWhileItHandsOverSendsNothingTwice() = runTest {
        server.answers += opens
        val died = CoroutineScope(coroutineContext + Job())
        val asItWas = File(folder, "as it was")
        val (_, before) = app(scope = died, isOnline = false, notes = { if ("session" in it) root.copyRecursively(asItWas) })
        before.say(7)
        runCurrent()
        died.cancel()
        assertTrue("some pieces are in the queue", File(folder, "queue/sid-9").exists())
        root.deleteRecursively()
        asItWas.copyRecursively(root)

        val (_, after) = app()
        after.sendAll()
        advanceUntilIdle()
        assertEquals("no second recording", 1, server.asked.size)
        assertEquals(1, offered)
        assertEquals("each piece once", listOf(true) + List(sent.size - 1) { false }, sent.map { it.second })
        assertTrue("${sent.size} pieces", sent.size in 4..5)
        assertEquals(listOf("sid-9"), server.released)
        assertEquals(0, waiting)
    }

    /** The sign-in had ended at the press on Record already (401): the account is gone when the words are handed over. */
    @Test
    fun aSignInThatEndsBeforeTheWordsAreHandedOver() = runTest {
        server.answers += opens
        val (uploader, unopened) = app()
        unopened.pressed()
        unopened.hold()
        uploader.hold()
        unopened.keep(sound(), 7, "chat")
        advanceUntilIdle()
        assertEquals("they are kept", 1, waiting)
        assertTrue(unopened.holds(5))
        assertTrue("nothing is asked while nobody is signed in", server.asked.isEmpty())

        uploader.resumePending(6)
        unopened.sendAll()
        advanceUntilIdle()
        assertTrue("nor for another account", server.asked.isEmpty())
        assertTrue(unopened.waiting.value.isEmpty())
        uploader.hold()

        uploader.resumePending(5)
        unopened.sendAll()
        advanceUntilIdle()
        assertEquals("offered after signing in again", 1, offered)
        assertEquals(0, waiting)
    }

    /** The sign-in ends before, while and after the words are written: they are on the phone each time. */
    @Test
    fun aSignInThatEndsAroundTheWriting() = runTest {
        for (moment in listOf("before", "while", "after")) for (byThePerson in listOf(false, true)) {
            val case = "$moment, by the person: $byThePerson"
            server.answers.clear()
            server.answers += offline
            offered = 0
            lateinit var both: Pair<ChunkUploader, UnopenedRecordings>
            val end = {
                if (byThePerson) both.second.delete(5) else both.second.hold()
                if (byThePerson) both.first.reset(5) else both.first.hold()
            }
            both = app(storage = StandardTestDispatcher(testScheduler), encoding = { if (moment == "while") end() })
            val (uploader, unopened) = both
            unopened.say(7)
            if (moment == "after") runCurrent()
            if (moment != "while") end()
            advanceUntilIdle()
            assertEquals(case, if (byThePerson) 0 else 1, waiting)
            assertFalse(case, unopened.isSaving)
            assertTrue(case, unopened.waiting.value.isEmpty())

            server.answers.clear()
            server.answers += opens
            uploader.resumePending(5)
            unopened.sendAll()
            advanceUntilIdle()
            assertEquals("$case: offered after signing in again", if (byThePerson) 0 else 1, offered)
            assertEquals(case, 0, waiting)
        }
    }

    /** Another account signs in between two tries: the next one is not made under it. */
    @Test
    fun noTryUnderAnotherAccount() = runTest {
        server.answers += offline
        val (uploader, unopened) = app()
        unopened.say(7)
        runCurrent()
        assertEquals(1, server.asked.size)
        uploader.hold()
        uploader.resumePending(6)
        advanceUntilIdle()
        assertEquals(1, server.asked.size)
        assertEquals(1, waiting)
    }

    /** The person signs out while the server still opens the recording: Voice is closed after that, and keeps nothing. */
    @Test
    fun nothingIsKeptAfterThePersonsOwnSignOut() = runTest {
        server.answers += opens
        val (uploader, unopened) = app()
        unopened.pressed()
        unopened.delete(5)
        uploader.reset(5)
        unopened.keep(sound(), 7, "chat")
        advanceUntilIdle()
        assertEquals(0, waiting)
        assertFalse(unopened.holds(null))
        assertTrue(server.asked.isEmpty())
    }
}
