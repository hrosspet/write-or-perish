package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Dispatcher
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.loore.core.json.LooreJson
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiRequest
import org.loore.core.net.SseLineSplitter
import org.loore.core.net.SseParser
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * The live call's network: Loore's server through the app's own [ApiClient],
 * and the transcription service straight from the phone, with its own
 * short-lived key and without Loore's cookies.
 *
 * [languages]: the phone's, best first (tags like `cs-CZ`). [decode]: a speech
 * file as samples ([CallVoice.RATE]), null when it isn't one. [toThread] leads to
 * the call's thread; every answer comes there.
 */
class LiveCallNetwork(
    private val api: ApiClient,
    private val languages: () -> List<String>,
    private val decode: (ByteArray) -> FloatArray?,
    private val toThread: (() -> Unit) -> Unit,
) : CallController.Net {
    /** Signed out: the requests of the next account carry another sign-in. */
    @Volatile private var isClosed = false

    private fun onThread(act: () -> Unit) = toThread { if (!isClosed) act() }

    override fun close() {
        isClosed = true
        dispatcher.cancelAll()
    }

    /** Of its own: a reply that is followed and a long upload never keep a turn waiting. */
    private val dispatcher = Dispatcher().apply { maxRequestsPerHost = 16 }

    /** What is not Loore's server: no cookies. (No client of the app keeps anything on the phone.) */
    private val outside = OkHttpClient.Builder()
        .dispatcher(dispatcher)
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    private fun send(request: ApiRequest, streamed: RequestBody?, timeoutMs: Long, done: (CallAnswer) -> Unit) {
        if (isClosed) return
        // Tried again on a new connection when the kept one was closed meanwhile, as
        // browsers do. The rest of the app doesn't, because a POST could arrive twice:
        // here the server knows a turn and an end by their key.
        val client = api.clientFor(request).newBuilder().dispatcher(dispatcher).retryOnConnectionFailure(true)
            .readTimeout(timeoutMs, TimeUnit.MILLISECONDS)
            .writeTimeout(timeoutMs, TimeUnit.MILLISECONDS)
            .callTimeout(timeoutMs, TimeUnit.MILLISECONDS).build()
        val asked = api.signIn()
        client.newCall(api.buildRequest(request, streamed)).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = onThread { done(CallAnswer.Failed(CallFailure(null))) }

            override fun onResponse(call: Call, response: Response) {
                val answer = try {
                    response.use { read(it, asked) }
                } catch (_: IOException) {
                    CallAnswer.Failed(CallFailure(null))
                }
                onThread { done(answer) }
            }
        })
    }

    private fun read(response: Response, asked: Int): CallAnswer {
        val text = response.body.string()
        val body = runCatching { LooreJson.parseObject(text) }.getOrNull() ?: JsonObject(emptyMap())
        if (response.isSuccessful) return CallAnswer.Ok(body)
        // A refusal of the account that signed out says nothing about the next one.
        if (!isClosed) api.noteRefusal(response.code, response.header("Content-Type"), text, asked)
        return CallAnswer.Failed(CallFailure(response.code, body))
    }

    override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) {
        val request = ApiRequest.json("POST", path, body)
        val hint = if (path == CallPath.START || path == CallPath.SECRET) hint(languages()) else ""
        send(if (hint.isEmpty()) request else request.copy(extraHeaders = mapOf("Accept-Language" to hint)), null, timeoutMs, done)
    }

    override fun upload(upload: CallUpload, done: (CallAnswer) -> Unit) {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("call_id", upload.callId)
            .addFormDataPart("audio_file", "entry.wav", upload.file.toRequestBody("audio/wav".toMediaType()))
        if (upload.transcribe && !upload.reply) form.addFormDataPart("reply", "0")
        if (upload.transcribe && upload.silent) form.addFormDataPart("silent", "1")
        val query = if (upload.transcribe) listOf("transcribe" to "1") else emptyList()
        send(ApiRequest("POST", CallPath.audio(upload.entryId), query), form.build(), UPLOAD_MS, done)
    }

    /**
     * A part of Loore's speech, decoded at once: nothing of it is written to the
     * phone's storage. An address of Loore's own server gets the sign-in, any
     * other one doesn't.
     */
    override fun loadSound(url: String, done: (CallLoaded) -> Unit) {
        if (isClosed) return
        val call = try {
            if (url.startsWith("/")) {
                val request = ApiRequest("GET", url, accept = "*/*")
                api.clientFor(request).newBuilder().dispatcher(dispatcher).build().newCall(api.buildRequest(request))
            } else {
                outside.newCall(Request.Builder().url(url).build())
            }
        } catch (_: IllegalArgumentException) {
            return onThread { done(CallLoaded.Failed(mayPass = false)) }
        }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = onThread { done(CallLoaded.Failed(mayPass = true)) }

            override fun onResponse(call: Call, response: Response) {
                val loaded = try {
                    response.use { r ->
                        val code = r.code
                        if (r.isSuccessful) {
                            decode(r.body.bytes())?.let(CallLoaded::Samples) ?: CallLoaded.Failed(mayPass = false)
                        } else {
                            CallLoaded.Failed(mayPass = code == 408 || code == 429 || code >= 500)
                        }
                    }
                } catch (_: IOException) {
                    CallLoaded.Failed(mayPass = true)
                }
                onThread { done(loaded) }
            }
        })
    }

    /**
     * `GET /api/call/reply/<id>` once: no reconnecting here ([CallReplyFollower]
     * opens it again when it breaks).
     */
    override fun follow(replyId: Int, news: (CallStreamNews) -> Unit): CallStream {
        if (isClosed) return CallStream {}
        val request = ApiRequest(
            "GET", CallPath.reply(replyId), accept = "text/event-stream",
            extraHeaders = mapOf("Cache-Control" to "no-cache"),
        )
        val call = api.http.newBuilder().dispatcher(dispatcher)
            .readTimeout(STREAM_MS, TimeUnit.MILLISECONDS)
            .callTimeout(0, TimeUnit.MILLISECONDS).build()
            .newCall(api.buildRequest(request))
        var isCancelled = false
        fun tell(it: CallStreamNews) = onThread { if (!isCancelled) news(it) }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = tell(CallStreamNews.Closed(refused = false))

            override fun onResponse(call: Call, response: Response) {
                if (response.isSuccessful) {
                    tell(CallStreamNews.Open)
                    // Its end and a break are the same here: the follower knows which it was.
                    runCatching { response.use { read(it, ::tell) } }
                } else {
                    response.close()
                }
                tell(CallStreamNews.Closed(refused = !response.isSuccessful))
            }
        })
        return CallStream {
            isCancelled = true
            call.cancel()
        }
    }

    private fun read(response: Response, tell: (CallStreamNews) -> Unit) {
        val source = response.body.source()
        val splitter = SseLineSplitter()
        val parser = SseParser()
        while (!source.exhausted()) {
            val line = splitter.append(source.readByte()) ?: continue
            parser.feed(line)?.let { tell(CallStreamNews.Event(it.event, it.data)) }
        }
    }

    override fun socket(url: String, secret: String): CallSocket = Socket(url, secret)

    /**
     * To the transcription service, with the subprotocols it expects. What is
     * sent before the connection stands goes out with it.
     */
    private inner class Socket(url: String, secret: String) : WebSocketListener(), CallSocket {
        override var isOpen = false
            private set
        override var onMessage: ((String) -> Unit)? = null
        override var onClose: (() -> Unit)? = null
            set(value) {
                field = value
                if (!isWrong) return
                isWrong = false
                onThread { value?.invoke() }
            }
        private var isOver = false

        /** The address is none: said to the first who listens. */
        private var isWrong = false
        private var socket: WebSocket? = null

        init {
            try {
                val request = Request.Builder().url(url)
                    .header("Sec-WebSocket-Protocol", "realtime, openai-insecure-api-key.$secret").build()
                socket = outside.newWebSocket(request, this)
                isOpen = true
            } catch (_: IllegalArgumentException) {
                isOver = true
                isWrong = true
            }
        }

        private fun broke() = onThread {
            if (isOver) return@onThread
            isOver = true
            isOpen = false
            socket?.cancel()
            onClose?.invoke()
        }

        override fun send(message: String) {
            // False: it is closed already, or nothing gets through for a long time.
            if (!isOver && socket?.send(message) == false) broke()
        }

        override fun close() {
            if (isOver) return
            isOver = true
            isOpen = false
            socket?.close(1000, null)
        }

        override fun onMessage(webSocket: WebSocket, text: String) = onThread { if (!isOver) onMessage?.invoke(text) }
        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = broke()
        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = broke()
    }

    companion object {
        private const val UPLOAD_MS = 600_000L
        private const val STREAM_MS = 90_000L

        /**
         * The phone's languages, best first and without the country: a hint for the
         * transcription, as the browser's are (`live_call.hint_languages`).
         */
        fun hint(languages: List<String>): String =
            languages.map { tag -> tag.takeWhile { it != '-' && it != '_' }.lowercase() }
                .filter { it.isNotEmpty() }.distinct().take(4)
                .mapIndexed { i, code -> if (i == 0) code else "$code;q=0.${10 - i}" }.joinToString(", ")
    }
}
