package org.loore.core.voice

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.audio.UnopenedRecordingsTest
import org.loore.core.call.CallAnswer
import org.loore.core.call.CallController
import org.loore.core.call.CallControllerTest
import org.loore.core.call.CallLoaded
import org.loore.core.call.CallSocket
import org.loore.core.call.CallStream
import org.loore.core.call.CallStreamNews
import org.loore.core.call.CallUpload
import org.loore.core.call.SimulatedTime
import org.loore.core.net.ApiError
import org.loore.core.voice.VoiceTurnController.State
import java.io.File
import java.nio.file.Files
import kotlin.coroutines.EmptyCoroutineContext

/**
 * The sign-in ends while the server opens a recording: the turn, the conversation and the
 * kept words are the app's, and what happens at the end of a sign-in comes in its order
 * (`AppState.signOutLocally`, then the new session, then `AudioCenter.signedOut`).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class SignInEndsAtTheStartTest : VoiceTurnTestBase() {
    private val folder: File = Files.createTempDirectory("signed-out").toFile()
    private val root = File(folder, "waiting")
    private val waiting: Int get() = root.listFiles()?.size ?: 0

    @After
    fun tearDown() {
        folder.deleteRecursively()
    }

    /** The conversation's own requests, which nobody answers. */
    private class Net : CallController.Net {
        override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) = Unit
        override fun upload(upload: CallUpload, done: (CallAnswer) -> Unit) = Unit
        override fun follow(replyId: Int, news: (CallStreamNews) -> Unit) = CallStream {}
        override fun socket(url: String, secret: String): CallSocket = error("nothing is transcribed before the start")
        override fun loadSound(url: String, done: (CallLoaded) -> Unit) = Unit
        override fun close() = Unit
    }

    private val phone = CallControllerTest.Phone()
    private val call = CallController(
        SimulatedTime(), phone, makeNetwork = { Net() }, makeMicrophone = { CallControllerTest.Microphone() },
    )
    private val uploader = ChunkUploader(File(folder, "queue"), "KEY", testScope.backgroundScope).apply {
        transport = { ChunkUploader.UploadAnswer(202, "{}".toByteArray()) }
    }
    private var offered = 0
    private val unopened = UnopenedRecordings(
        root, uploader, testScope.backgroundScope, backend, { UnopenedRecordingsTest.Encoder() }, segmentSeconds = 1.0,
        storage = EmptyCoroutineContext,
    ).apply { onOffered = { offered += 1 } }
    private var isKept: Boolean? = null

    private fun signedIn() {
        uploader.resumePending(5)
        unopened.sendAll()
    }

    private fun theSignInEnds(byThePerson: Boolean = false) {
        if (byThePerson) unopened.delete(5) else unopened.hold()
        if (byThePerson) uploader.reset(5) else uploader.hold()
        turn.aiUsage = { "none" } // nobody's
        isKept = turn.signedOut()
    }

    /** Record is pressed, and they speak for three seconds while the server takes four. */
    private fun TestScope.speak() {
        signedIn()
        turn.live = call
        turn.onLeftUnopened = unopened::keep
        backend.startDelay = 4.0
        unopened.pressed() // as the app's activateForLive
        turn.start()
        advanceTimeBy(100)
        assertEquals(State.STARTING, turn.state)
        repeat(150) { phone.sound.hear(1000) }
    }

    private suspend fun isOfferedAfterSigningInAgain(asked: Int = 1) {
        assertEquals("on the phone", 1, waiting)
        assertFalse("the microphone is off", phone.isOpen)
        assertEquals("nothing more is asked", asked, backend.log.count { it.startsWith("init") })
        backend.beforeStartAnswers = {}
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        signedIn()
        wait("offered", timeout = 10.0) { offered == 1 }
        assertEquals("as they had asked for", List(asked + 1) { "init parent=50 ai=chat" }, backend.log.filter { it.startsWith("init") })
        assertEquals(0, waiting)
    }

    /** The app hears of the 401 before the start has failed for its caller. */
    @Test
    fun the401OfTheStartItself() = test {
        backend.startResult = Result.failure(apiError(401, "{}"))
        backend.beforeStartAnswers = { theSignInEnds() }
        speak()
        wait("signed out", timeout = 5.0) { isKept != null }
        assertEquals("the person is told", true, isKept)
        delay()
        assertEquals(State.IDLE, turn.state)
        isOfferedAfterSigningInAgain()
    }

    /** The start fails first, and the sign-in ends while the next try is under way. */
    private fun fails(error: Throwable, message: String) = test {
        backend.startResult = Result.failure(error)
        speak()
        wait("failed", timeout = 5.0) { turn.state == State.IDLE }
        assertEquals(listOf(message), notices.toasts)
        theSignInEnds()
        assertEquals("said already", false, isKept)
        delay()
        isOfferedAfterSigningInAgain(asked = 2)
    }

    @Test
    fun theStartFailsFirst() =
        fails(ApiError.Transport(ApiError.TransportKind.OFFLINE, "timeout"), VoiceTurnController.SAID_IS_KEPT_MESSAGE)

    @Test
    fun theStartFailsFirstWith401() = fails(apiError(401, "{}"), VoiceTurnController.SAID_WHILE_SIGNED_OUT_MESSAGE)

    /** Another request's 401 while the start is still under way. */
    @Test
    fun theSignInEndsBeforeTheStartIsAnswered() = test {
        speak()
        theSignInEnds()
        assertEquals(true, isKept)
        delay()
        isOfferedAfterSigningInAgain()
    }

    /** The person signs out: nothing of it stays, and nothing is said. */
    @Test
    fun thePersonSignsOut() = test {
        speak()
        theSignInEnds(byThePerson = true)
        assertEquals(false, isKept)
        delay()
        assertEquals(0, waiting)
        assertFalse(unopened.holds(null))
        assertTrue(!phone.isOpen)
    }

    private suspend fun delay() = kotlinx.coroutines.delay(5000)
}
