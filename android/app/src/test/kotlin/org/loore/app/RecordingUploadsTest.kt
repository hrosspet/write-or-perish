package org.loore.app

import android.app.NotificationManager
import android.content.Context
import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.work.Configuration
import androidx.work.WorkManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.audio.RecordingUploads
import org.loore.core.audio.RecordedChunk
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.Phase
import org.robolectric.Shadows.shadowOf
import java.net.InetAddress
import java.util.concurrent.CopyOnWriteArrayList

/**
 * The upload queue as the app holds it (`RecordingUploads`), against a server on 127.0.0.1: what it asks, and what the
 * person hears of a recording nobody makes here any more (A.247). The queue's own rules are tested in core.
 */
@RunWith(AndroidJUnit4::class)
class RecordingUploadsTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val server = MockWebServer()
    private val calls = CopyOnWriteArrayList<String>()
    private val bodies = CopyOnWriteArrayList<String>()
    private var chunkAnswer: (String) -> MockResponse = { json(200, """{"sha256":"$it"}""") }
    private lateinit var app: AppState
    private lateinit var uploads: RecordingUploads

    private fun json(status: Int, body: String) = MockResponse().setResponseCode(status).setHeader("Content-Type", "application/json").setBody(body)

    @Before
    fun setUp() {
        // The app's start-up provider does this; Robolectric starts without it. A sign-out takes the queued copies back.
        if (!WorkManager.isInitialized()) WorkManager.initialize(context, Configuration.Builder().build())
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                val body = request.body.readUtf8()
                calls += "${request.method} $path"
                bodies += body
                return when {
                    path.endsWith("/audio-chunk") -> chunkAnswer(SHA256.find(body)!!.groupValues[1])
                    path == "/api/dashboard/" -> json(401, """{"error":"Unauthorized"}""")
                    else -> json(200, "{}")
                }
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:${server.port}")
        app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(VoiceScreenTest.USER)
        uploads = RecordingUploads(context, app, scope)
        uploads.signedIn(VoiceScreenTest.USER.id)
    }

    @After
    fun tearDown() {
        uploads.uploader.reset(null)
        scope.cancel()
        server.shutdown()
    }

    private fun eventually(what: String, condition: () -> Boolean) {
        val end = System.currentTimeMillis() + 10_000
        while (!condition()) {
            assertTrue("waited for: $what, $calls", System.currentTimeMillis() < end)
            shadowOf(Looper.getMainLooper()).idle()
            Thread.sleep(5)
        }
    }

    /** One recorded piece, whose recording was left. */
    private fun recordAndLeave(session: String) {
        uploads.uploader.open(session, "/api/drafts/streaming/$session/audio-chunk")
        uploads.uploader.enqueue(session, RecordedChunk(0, "audio".toByteArray(), 5.0))
        uploads.uploader.letGo(session)
    }

    @Test
    fun whatWasLeftIsSentAndReleasedWithThisPhonesKey() {
        recordAndLeave("s1")
        assertTrue("not offered here meanwhile", uploads.hasInHand("s1"))
        eventually("the release") { calls.contains("POST /api/drafts/streaming/s1/release") && !uploads.hasInHand("s1") }
        assertEquals(listOf("POST /api/drafts/streaming/s1/audio-chunk", "POST /api/drafts/streaming/s1/release"), calls)
        assertTrue(bodies.first().contains(uploads.deviceKey))
        assertEquals("""{"device_key":"${uploads.deviceKey}"}""", bodies.last())
        assertTrue(app.toasts.toasts.value.isEmpty())
    }

    // The words stay on the screen until they are dismissed: they say where to find what was said.
    @Test
    fun whereALatePieceWentIsSaidAndThatRecordingReleased() {
        chunkAnswer = { json(200, """{"sha256":"$it","session_id":"own","recording":"open","message":"It is kept as a recording of its own."}""") }
        recordAndLeave("s1")
        eventually("both releases") { calls.count { it.endsWith("/release") } == 2 }
        assertEquals(listOf("own", "s1"), calls.filter { it.endsWith("/release") }.map { it.split("/")[4] })
        eventually("the words") { app.toasts.toasts.value.map { it.message } == listOf("It is kept as a recording of its own.") }
        assertTrue("no notice: it was not stopped just now", shadowOf(context.getSystemService(NotificationManager::class.java)).allNotifications.isEmpty())
    }

    // No recorder is there to say it (#755).
    @Test
    fun aRefusalIsSaidInTheServersWords() {
        chunkAnswer = { json(429, """{"error":"You have several recordings that are not finished.","code":"too_many_open_recordings"}""") }
        recordAndLeave("s1")
        eventually("the words") { app.toasts.toasts.value.any { it.message.startsWith("You have several recordings that are not finished.") } }
        assertTrue("the audio stays on the phone", uploads.holdsUnsentAudio(VoiceScreenTest.USER.id))
    }

    // A sign-in that ended is found out by any request; the audio waits for the same account.
    @Test
    fun aPieceRefusedWithoutASignInSignsOutAndKeepsTheAudio() {
        chunkAnswer = { json(401, """{"error":"Unauthorized"}""") }
        app.recordingHooks = uploads
        recordAndLeave("s1")
        eventually("signed out") { app.phase.value == Phase.SignedOut }
        assertTrue(uploads.uploader.isHeld)
        assertTrue(uploads.holdsUnsentAudio(VoiceScreenTest.USER.id))
        assertFalse(calls.any { it.endsWith("/release") })
    }

    private companion object {
        val SHA256 = Regex("name=\"sha256\"\\s+([0-9a-f]{64})")
    }
}
