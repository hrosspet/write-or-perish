package org.loore.core.net

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.Call
import okhttp3.EventListener
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.state.AppEnvironment
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit

/**
 * A connection lost in the middle of an answer's body (#1004): the headers
 * are in, the rest never comes. It used to leave the client as a plain
 * [IOException], which no `catch (e: ApiError)` stopped, and ended the app.
 */
class LostConnectionTest {
    private val backend = TestBackend()
    private val directory: File = Files.createTempDirectory("lost").toFile()

    @After
    fun tearDown() {
        backend.close()
        directory.deleteRecursively()
    }

    /** The headers promise 1,000 bytes; the connection closes after the first few. */
    private fun cut(status: Int, type: String = "application/json") = MockResponse()
        .setResponseCode(status).setHeader("Content-Type", type)
        .setBody("""{"error":"The sen""").setHeader("Content-Length", 1000)
        .setSocketPolicy(SocketPolicy.DISCONNECT_AT_END)

    private suspend fun assertLost(what: String, block: suspend () -> Unit) {
        try {
            block()
        } catch (e: ApiError) {
            assertTrue("$what: $e", e.isOffline)
            assertNull("$what has no status: its words never came whole", e.status)
            return
        }
        fail("$what: nothing was thrown")
    }

    @Test
    fun anAnswerCutShortIsALostConnection(): Unit = runBlocking {
        var event: ApiEvent? = null
        backend.client.eventHandler = { it, _ -> event = it }
        for (status in listOf(200, 401, 402, 500)) {
            backend.enqueue(cut(status))
            assertLost("execute, $status") { backend.client.execute(ApiRequest("GET", "/api/dashboard/")) }
        }
        backend.enqueue(cut(200))
        assertLost("a POST") { backend.client.post("/api/nodes/", null) { } }
        assertNull("nobody is signed out by half an answer", event)
        // The client goes on working.
        backend.enqueue(backend.json(200, """{"ok":true}"""))
        assertEquals("""{"ok":true}""", backend.client.execute(ApiRequest("GET", "/api/dashboard/")).body)
    }

    @Test
    fun aDownloadCutShortIsALostConnectionAndLeavesNoFile(): Unit = runBlocking {
        val target = File(directory, "export.txt")
        backend.enqueue(cut(200, "text/plain"))
        assertLost("the file") { backend.client.download(ApiRequest("GET", "/api/export/threads"), target) }
        assertFalse("half a file stays behind", target.exists())
        backend.enqueue(cut(500))
        assertLost("a refusal") { backend.client.download(ApiRequest("GET", "/api/export/threads"), target) }
        assertFalse(target.exists())
    }

    /** The uploader sends a chunk again after an [IOException] (`ChunkUploader.attemptUpload`); an [ApiError] would pass it. */
    @Test
    fun aChunksAnswerCutShortIsTheUploadersIOException(): Unit = runBlocking {
        val file = File(directory, "chunk_0.body").apply { writeText("body") }
        backend.enqueue(cut(202))
        backend.enqueue(cut(202))
        val uploads = listOf<suspend () -> Unit>(
            { backend.client.uploadFile("/api/drafts/streaming/s1/audio-chunk", "text/plain", file) },
            { backend.client.uploadBytes("/api/drafts/streaming/s1/audio-chunk", "text/plain", ByteArray(3)) },
        )
        uploads.forEach { upload ->
            try {
                upload()
                fail("nothing was thrown")
            } catch (e: IOException) {
                assertTrue("$e", ApiError.fromTransport(e).isOffline)
            }
        }
    }

    /**
     * A caller that goes away in the middle of the body: it gets its
     * cancellation at once, not the closed connection's error, and does not
     * wait for the rest (here eight minutes of it).
     */
    @Test
    fun cancellingInTheMiddleOfTheBodyIsACancellation(): Unit = runBlocking {
        val file = File(directory, "chunk_0.body").apply { writeText("body") }
        val target = File(directory, "export.txt")
        val requests = mapOf<String, suspend (ApiClient) -> Any>(
            "execute" to { it.execute(ApiRequest("GET", "/api/dashboard/")) },
            "download" to { it.download(ApiRequest("GET", "/api/export/threads"), target) },
            "uploadFile" to { it.uploadFile("/api/drafts/streaming/s1/audio-chunk", "text/plain", file) },
        )
        for ((name, send) in requests) {
            backend.enqueue(MockResponse().setBody("x".repeat(1000)).throttleBody(1, 500, TimeUnit.MILLISECONDS))
            val headersIn = CompletableDeferred<Unit>()
            val client = ApiClient(
                AppEnvironment.PRODUCTION, originOverride = backend.origin,
                baseClient = OkHttpClient.Builder().eventListener(object : EventListener() {
                    override fun responseHeadersEnd(call: Call, response: Response) {
                        headersIn.complete(Unit)
                    }
                }).build(),
            )
            val caller = CoroutineScope(SupervisorJob() + Dispatchers.Default).async(start = CoroutineStart.UNDISPATCHED) { send(client) }
            withTimeout(20_000) { headersIn.await() }
            // Past the headers, in the body: its first bytes are on their way.
            Thread.sleep(300)
            assertTrue(name, caller.isActive)
            var end: Throwable? = null
            caller.invokeOnCompletion { end = it }
            caller.cancel()
            withTimeout(20_000) { caller.join() }
            assertTrue("$name: $end", end is CancellationException)
        }
    }
}
