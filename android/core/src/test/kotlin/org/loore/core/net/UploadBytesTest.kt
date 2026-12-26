package org.loore.core.net

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.TestBackend

/**
 * A recorded chunk's upload (`ApiClient.uploadBytes`). Found on the emulator:
 * the Voice backend's upload URL is a path, which the client could not parse.
 */
class UploadBytesTest {
    private val backend = TestBackend()

    @After
    fun tearDown() = backend.close()

    @Test
    fun aPathGoesToThisClientsBackendWithTheBytesAsBody(): Unit = runBlocking {
        backend.server.enqueue(MockResponse().setResponseCode(202).setBody("""{"status":"stored"}"""))
        val chunk = "--b\r\nbody\r\n--b--\r\n".toByteArray()
        val (status, body) = backend.client.uploadBytes("/api/drafts/streaming/s1/audio-chunk", "multipart/form-data; boundary=b", chunk)
        assertEquals(202, status)
        assertEquals("""{"status":"stored"}""", String(body))
        val request = backend.server.takeRequest()
        assertEquals("/api/drafts/streaming/s1/audio-chunk", request.path)
        assertEquals("POST", request.method)
        assertEquals("multipart/form-data; boundary=b", request.getHeader("Content-Type"))
        assertEquals("--b\r\nbody\r\n--b--\r\n", request.body.readUtf8())
        assertTrue(request.getHeader(ApiClient.CLIENT_HEADER) == ApiClient.CLIENT_NAME)
    }
}
