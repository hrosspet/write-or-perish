package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Cookie
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.json.string
import org.loore.core.net.ApiEvent
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/** The call's network against a server on this computer: what goes over the wire. */
class LiveCallNetworkTest {
    private val backend = TestBackend()
    private val thread = Executors.newSingleThreadExecutor { Thread(it, "call") }
    private val events = CopyOnWriteArrayList<ApiEvent>()
    private val network = LiveCallNetwork(
        backend.client, { listOf("cs-CZ", "en-GB") }, { bytes -> if (bytes.isEmpty()) null else FloatArray(bytes.size) }, { thread.execute(it) },
    )

    init {
        backend.client.eventHandler = { event, _ -> events += event }
    }

    @After
    fun close() {
        thread.shutdownNow()
        backend.close()
    }

    /** What the call's thread is told, one after the other. */
    private class Told<T> {
        private val queue = LinkedBlockingQueue<Pair<String, T>>()
        fun tell(it: T) = queue.put(Thread.currentThread().name to it)

        fun next(): T {
            val (thread, it) = queue.poll(5, TimeUnit.SECONDS) ?: error("nothing came")
            assertEquals("call", thread)
            return it
        }

        fun assertNothing() = assertNull(queue.poll(300, TimeUnit.MILLISECONDS))
    }

    private fun answer(status: Int, body: String) =
        backend.server.enqueue(MockResponse().setResponseCode(status).setHeader("Content-Type", "application/json").setBody(body))

    private fun request() = backend.server.takeRequest(5, TimeUnit.SECONDS) ?: error("no request")

    @Test
    fun aStartCarriesTheLanguagesAndATurnDoesNot() {
        val told = Told<CallAnswer>()
        answer(201, """{"call_id":"c1"}""")
        network.post(CallPath.START, buildJsonObject { put("node_id", 7) }, 5000, told::tell)
        assertEquals("c1", (told.next() as CallAnswer.Ok).body.string("call_id"))
        val start = request()
        assertEquals("POST /api/call/start HTTP/1.1", start.requestLine)
        assertEquals("""{"node_id":7}""", start.body.readUtf8())
        assertEquals("cs, en;q=0.9", start.getHeader("Accept-Language"))
        assertEquals("android", start.getHeader("X-Loore-Client"))

        answer(200, "{}")
        network.post(CallPath.TURN, JsonObject(emptyMap()), 5000, told::tell)
        told.next()
        assertNull(request().getHeader("Accept-Language"))
    }

    @Test
    fun aRefusalKeepsItsBodyAndTellsTheApp() {
        val told = Told<CallAnswer>()
        answer(402, """{"error":"You have used what is included this month.","entry_id":12}""")
        network.post(CallPath.TURN, JsonObject(emptyMap()), 5000, told::tell)
        val failure = (told.next() as CallAnswer.Failed).failure
        assertEquals(12, failure.entryId)
        assertTrue(failure.ends)
        answer(401, "{}")
        network.post(CallPath.TURN, JsonObject(emptyMap()), 5000, told::tell)
        assertEquals(401, (told.next() as CallAnswer.Failed).failure.status)
        assertTrue(events.any { it is ApiEvent.Unauthorized })
    }

    @Test
    fun nobodyAnswers() {
        val told = Told<CallAnswer>()
        backend.server.shutdown()
        network.post(CallPath.TURN, JsonObject(emptyMap()), 2000, told::tell)
        val failure = (told.next() as CallAnswer.Failed).failure
        assertNull(failure.status)
        assertTrue(failure.mayPass)
    }

    /** The server closes a connection that was idle for a while, just as the next turn goes out on it. */
    @Test
    fun aConnectionThatWasClosedMeanwhileIsNoTrouble() {
        val told = Told<CallAnswer>()
        answer(200, "{}")
        network.post(CallPath.TURN, JsonObject(emptyMap()), 5000, told::tell)
        told.next()
        backend.server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST))
        answer(200, """{"entry_id":5}""")
        network.post(CallPath.TURN, buildJsonObject { put("key", "c1.2") }, 5000, told::tell)
        assertEquals(CallAnswer.Ok(buildJsonObject { put("entry_id", 5) }), told.next())
        val sent = List(3) { request().body.readUtf8() }
        assertEquals("the same turn", sent[1], sent[2])
    }

    @Test
    fun aRecordingAsTheWebSendsIt() {
        val told = Told<CallAnswer>()
        answer(200, """{"reply_id":9,"text":"Hello."}""")
        network.upload(CallUpload("c1", 5, byteArrayOf(1, 2, 3), transcribe = true, reply = false, silent = true), told::tell)
        told.next()
        val sent = request()
        assertEquals("POST /api/call/entry/5/audio?transcribe=1 HTTP/1.1", sent.requestLine)
        val body = sent.body.readUtf8()
        listOf(
            "name=\"call_id\"", "name=\"audio_file\"; filename=\"entry.wav\"", "Content-Type: audio/wav",
            "name=\"reply\"", "name=\"silent\"",
        ).forEach { assertTrue(it, it in body) }

        answer(200, "{}")
        network.upload(CallUpload("c1", 5, byteArrayOf(1)), told::tell)
        told.next()
        val plain = request()
        assertEquals("POST /api/call/entry/5/audio HTTP/1.1", plain.requestLine)
        assertFalse("name=\"reply\"" in plain.body.readUtf8())
    }

    @Test
    fun aReplyIsFollowedUntilItsStreamEnds() {
        val told = Told<CallStreamNews>()
        val stream = "event: text\ndata: {\"text\":\"One\"}\n\n: still here\n\nevent: done\ndata: {}\n\n"
        backend.server.enqueue(MockResponse().setHeader("Content-Type", "text/event-stream").setBody(stream))
        network.follow(3, told::tell)
        assertEquals(CallStreamNews.Open, told.next())
        assertEquals(CallStreamNews.Event("text", """{"text":"One"}"""), told.next())
        assertEquals(CallStreamNews.Event("done", "{}"), told.next())
        assertEquals(CallStreamNews.Closed(refused = false), told.next())
        assertEquals("/api/call/reply/3", request().path)

        answer(404, "{}")
        network.follow(3, told::tell)
        assertEquals(CallStreamNews.Closed(refused = true), told.next())
    }

    /** Signed out: the answer that is on its way is nobody's, and the next account's sign-in goes out with nothing. */
    @Test
    fun afterItIsClosedNothingComesAndNothingIsSent() {
        val told = Told<Any>()
        backend.server.enqueue(MockResponse().setResponseCode(401).setBody("{}").setHeadersDelay(400, TimeUnit.MILLISECONDS))
        network.post(CallPath.START, JsonObject(emptyMap()), 5000) { told.tell(it) }
        request()
        network.close()
        network.post(CallPath.END, JsonObject(emptyMap()), 5000) { told.tell(it) }
        network.upload(CallUpload("c1", 5, byteArrayOf(1))) { told.tell(it) }
        network.loadSound("/media/1.mp3") { told.tell(it) }
        network.follow(3) { told.tell(it) }
        assertNull(backend.server.takeRequest(700, TimeUnit.MILLISECONDS))
        told.assertNothing()
        assertTrue("it doesn't sign the next account out", events.isEmpty())
    }

    @Test
    fun nothingComesOfAStreamThatWasCancelled() {
        val told = Told<CallStreamNews>()
        backend.server.enqueue(MockResponse().setBody("event: text\ndata: {}\n\n").setBodyDelay(500, TimeUnit.MILLISECONDS))
        network.follow(3, told::tell).cancel()
        told.assertNothing()
    }

    /** Loore's own address gets the sign-in, any other one doesn't. */
    @Test
    fun theSpeechIsLoadedAndDecoded() {
        val told = Told<CallLoaded>()
        backend.client.cookieJar.saveFromResponse(
            backend.client.buildRequest(org.loore.core.net.ApiRequest("GET", "/api/x")).url,
            listOf(Cookie.Builder().name("session").value("s").domain("127.0.0.1").path("/").build()),
        )
        backend.server.enqueue(MockResponse().setBody("abcd"))
        network.loadSound("/media/tts/1.mp3?sig=a%2Bb", told::tell)
        assertArrayEquals(FloatArray(4), (told.next() as CallLoaded.Samples).samples, 0f)
        val own = request()
        assertEquals("/media/tts/1.mp3?sig=a%2Bb", own.path)
        assertEquals("session=s", own.getHeader("Cookie"))

        TestBackend().use { other ->
            other.server.enqueue(MockResponse().setBody("ab"))
            network.loadSound("${other.origin}/part.mp3", told::tell)
            assertTrue(told.next() is CallLoaded.Samples)
            assertNull(other.server.takeRequest(5, TimeUnit.SECONDS)?.getHeader("Cookie"))
        }

        backend.server.enqueue(MockResponse().setResponseCode(503))
        network.loadSound("/media/2.mp3", told::tell)
        assertEquals(CallLoaded.Failed(mayPass = true), told.next())
        backend.server.enqueue(MockResponse().setResponseCode(404))
        network.loadSound("/media/3.mp3", told::tell)
        assertEquals(CallLoaded.Failed(mayPass = false), told.next())
        network.loadSound("no address", told::tell)
        assertEquals(CallLoaded.Failed(mayPass = false), told.next())
    }

    @Test
    fun theTranscriptionGetsItsKeyAndNoCookie() {
        val heard = LinkedBlockingQueue<String>()
        val server = object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                heard.put(text)
                webSocket.send("answer to $text")
                if (text == "bye") webSocket.close(1000, null)
            }
        }
        backend.server.enqueue(MockResponse().withWebSocketUpgrade(server))
        val socket = network.socket(backend.origin.replace("http", "ws") + "/transcription", "key-1")
        assertTrue(socket.isOpen)
        val told = Told<String>()
        socket.onMessage = told::tell
        socket.onClose = { told.tell("closed") }
        // Sent before the connection stands.
        socket.send("hello")
        assertEquals("answer to hello", told.next())
        val opened = request()
        assertEquals("realtime, openai-insecure-api-key.key-1", opened.getHeader("Sec-WebSocket-Protocol"))
        assertNull(opened.getHeader("Cookie"))
        socket.send("bye")
        assertEquals("answer to bye", told.next())
        assertEquals("closed", told.next())
        assertFalse(socket.isOpen)
    }

    @Test
    fun aSocketThatWasClosedSaysNothing() {
        val gone = LinkedBlockingQueue<Int>()
        val server = object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) = Unit
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                gone.put(code)
                webSocket.close(code, null)
            }
        }
        backend.server.enqueue(MockResponse().withWebSocketUpgrade(server))
        val told = Told<String>()
        val socket = network.socket(backend.origin.replace("http", "ws") + "/transcription", "key-1")
        socket.onClose = { told.tell("closed") }
        request()
        socket.close()
        assertEquals("the paid connection goes at once", 1000, gone.poll(5, TimeUnit.SECONDS))
        told.assertNothing()

        val none = network.socket("no address", "key-1")
        none.onClose = { told.tell("closed") }
        assertEquals("closed", told.next())
        assertFalse(none.isOpen)
    }
}
