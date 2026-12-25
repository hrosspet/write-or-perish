package org.loore.core.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asExecutor
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Cookie
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.ResponseBody
import org.loore.core.auth.CookieVault
import org.loore.core.json.LooreJson
import org.loore.core.state.AppEnvironment
import java.io.IOException
import java.time.ZoneId
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** One request, described independently of OkHttp. */
data class ApiRequest(
    val method: String = "GET",
    val path: String,
    val query: List<Pair<String, String>> = emptyList(),
    val body: ByteArray? = null,
    val contentType: String? = null,
    /** Seconds; null = 60 s, or 10 s for a poll. */
    val timeoutSeconds: Long? = null,
    /** Status polls: `Cache-Control: no-cache` and a 10 s timeout. */
    val isPoll: Boolean = false,
    val accept: String = "application/json",
    val extraHeaders: Map<String, String> = emptyMap(),
) {
    companion object {
        fun json(method: String, path: String, body: JsonElement?): ApiRequest =
            if (body == null) {
                ApiRequest(method, path)
            } else {
                ApiRequest(method, path, body = body.toString().toByteArray(Charsets.UTF_8), contentType = "application/json")
            }
    }
}

/** A 2xx answer, or a 3xx one for a path whose redirects are not followed. */
class ApiResponse(val status: Int, val headers: okhttp3.Headers, val body: String, val url: HttpUrl) {
    fun header(name: String): String? = headers[name]
}

/**
 * The app's HTTP client (port of `APIClient.swift`, design §3.3):
 * - one OkHttp client with the in-memory [MemoryCookieJar] and no disk cache;
 * - `Accept`, `X-Timezone`, `X-Loore-Client: android` and the app's
 *   `User-Agent` on every request; `Cache-Control: no-cache` on polls;
 * - canonical trailing slashes ([ApiPath.canonical]);
 * - redirects followed only for `/api/` paths (the slash rule's 308s); every
 *   other answer (the `/auth/` redirects) comes back to the caller;
 * - non-2xx answers become [ApiError]; 401, 402 and 403-not-approved also
 *   raise an [ApiEvent].
 */
class ApiClient(
    val environment: AppEnvironment,
    val cookieJar: MemoryCookieJar = MemoryCookieJar(),
    private val userAgent: String = "Loore-Android",
    baseClient: OkHttpClient? = null,
    private val timeZone: () -> String = { ZoneId.systemDefault().id },
    /** Overrides the backend origin (tests point it at a local server). */
    private val originOverride: String? = null,
) {
    val http: OkHttpClient = (baseClient?.newBuilder() ?: OkHttpClient.Builder())
        .cookieJar(cookieJar)
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(DEFAULT_TIMEOUT, TimeUnit.SECONDS)
        .readTimeout(DEFAULT_TIMEOUT, TimeUnit.SECONDS)
        .writeTimeout(DEFAULT_TIMEOUT, TimeUnit.SECONDS)
        .callTimeout(RESOURCE_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        .build()

    private val clientsByTimeout = ConcurrentHashMap<Long, OkHttpClient>()

    /** Hears of each [ApiEvent], and which [signIn] had asked. */
    @Volatile
    var eventHandler: ((ApiEvent, Int) -> Unit)? = null

    /** Which sign-in of the app asks now: the answer is for that one, also when it comes after another began. */
    @Volatile
    var signIn: () -> Int = { 0 }

    val origin: String get() = originOverride ?: environment.backendOrigin

    /**
     * The OkHttp request for [request], with the app's standard headers.
     * [streamed] replaces [ApiRequest.body] with a body read from its source
     * as it is sent (an import's files), never held in memory whole.
     */
    fun buildRequest(request: ApiRequest, streamed: okhttp3.RequestBody? = null): Request {
        val builder = (origin.trimEnd('/') + ApiPath.canonical(request.path)).toHttpUrl().newBuilder()
        // addQueryParameter sends `+` as %2B, so cursors and ISO dates survive.
        request.query.forEach { (name, value) -> builder.addQueryParameter(name, value) }
        val url = builder.build()
        val body = streamed ?: request.body?.toRequestBody(request.contentType?.toMediaType())
        val r = Request.Builder()
            .url(url)
            .method(request.method, body ?: if (request.method in BODY_METHODS) ByteArray(0).toRequestBody() else null)
            .header("Accept", request.accept)
            .header("X-Timezone", timeZone())
            .header(CLIENT_HEADER, CLIENT_NAME)
            .header("User-Agent", userAgent)
        if (request.isPoll) r.header("Cache-Control", "no-cache")
        request.extraHeaders.forEach { (k, v) -> r.header(k, v) }
        return r.build()
    }

    /**
     * The client for [request]: its timeout, and for a request that changes
     * something (POST, PUT, PATCH, DELETE) no silent retry on a failed
     * connection, which could send it twice (review B7; URLSession does not
     * repeat them either).
     */
    fun clientFor(request: ApiRequest): OkHttpClient {
        val seconds = request.timeoutSeconds ?: if (request.isPoll) POLL_TIMEOUT else DEFAULT_TIMEOUT
        val retries = request.method !in NON_IDEMPOTENT
        if (seconds == DEFAULT_TIMEOUT && retries) return http
        return clientsByTimeout.getOrPut(seconds * 2 + if (retries) 0 else 1) {
            http.newBuilder()
                .connectTimeout(seconds, TimeUnit.SECONDS)
                .readTimeout(seconds, TimeUnit.SECONDS)
                .writeTimeout(seconds, TimeUnit.SECONDS)
                .retryOnConnectionFailure(retries)
                .build()
        }
    }

    /**
     * Sends [request]; returns a 2xx answer, or a 3xx answer for paths whose
     * redirects are not followed. Throws [ApiError] otherwise.
     */
    suspend fun execute(request: ApiRequest): ApiResponse = execute(request, null)

    /**
     * Sends [request] with [body] streamed from its files (the import's
     * multipart uploads and its confirm), never the whole file in memory.
     * Answers as [execute].
     */
    suspend fun upload(request: ApiRequest, body: okhttp3.RequestBody): ApiResponse = execute(request, body)

    private suspend fun execute(request: ApiRequest, streamed: okhttp3.RequestBody?): ApiResponse {
        val client = clientFor(request)
        val asked = signIn()
        var okRequest = buildRequest(request, streamed)
        var hops = 0
        while (true) {
            val (response, text) = try {
                client.newCall(okRequest).answer { r -> r to r.body.string() }
            } catch (e: IOException) {
                throw ApiError.fromTransport(e)
            }
            val status = response.code
            val headers = response.headers
            if (status in 300..399 && shouldFollowRedirect(request.path) && hops < MAX_REDIRECTS) {
                val location = headers["Location"]
                val next = location?.let { okRequest.url.resolve(it) }
                if (next != null) {
                    okRequest = redirected(okRequest, next, status)
                    hops += 1
                    continue
                }
            }
            if (status in 200..399) return ApiResponse(status, headers, text, okRequest.url)
            val error = ApiError.from(status, headers["Content-Type"], text)
            emitFor(error, asked)
            throw error
        }
    }

    /**
     * Sends [request] and streams a 2xx answer into [target] without holding
     * it in memory (the data export). A failure leaves no partial file.
     */
    suspend fun download(request: ApiRequest, target: java.io.File) {
        val asked = signIn()
        val (response, refusal) = try {
            clientFor(request).newCall(buildRequest(request)).answer { r ->
                r to if (r.code in 200..299) { r.body.saveTo(target); null } else r.body.string()
            }
        } catch (e: IOException) {
            throw ApiError.fromTransport(e)
        }
        if (refusal != null) {
            val error = ApiError.from(response.code, response.headers["Content-Type"], refusal)
            emitFor(error, asked)
            throw error
        }
    }

    private fun ResponseBody.saveTo(target: java.io.File) = try {
        byteStream().use { input -> target.outputStream().use { input.copyTo(it) } }
    } catch (e: IOException) {
        target.delete()
        throw e
    }

    /**
     * POSTs [file] to the absolute [url] as the request body (a recorded
     * chunk's prepared multipart body), streamed from disk, with the app's
     * headers and cookies; no silent retry. Returns the status and body of
     * any answer; throws [IOException] only when no whole answer came.
     */
    suspend fun uploadFile(url: String, contentType: String, file: java.io.File, timeoutSeconds: Long = 120): Pair<Int, ByteArray> =
        upload(url, file.asRequestBody(contentType.toMediaType()), timeoutSeconds)

    /** As [uploadFile], for a body held in memory (a chunk the full storage could not take). */
    suspend fun uploadBytes(url: String, contentType: String, bytes: ByteArray, timeoutSeconds: Long = 120): Pair<Int, ByteArray> =
        upload(url, bytes.toRequestBody(contentType.toMediaType()), timeoutSeconds)

    private suspend fun upload(url: String, body: okhttp3.RequestBody, timeoutSeconds: Long): Pair<Int, ByteArray> {
        // A path (the Voice backend's upload URL) is on this client's backend.
        val absolute = if (url.startsWith("/")) origin.trimEnd('/') + url else url
        val request = Request.Builder()
            .url(absolute)
            .post(body)
            .header("Accept", "application/json")
            .header("X-Timezone", timeZone())
            .header(CLIENT_HEADER, CLIENT_NAME)
            .header("User-Agent", userAgent)
            .build()
        val client = clientFor(ApiRequest("POST", "/upload", timeoutSeconds = timeoutSeconds))
        return client.newCall(request).answer { r -> r.code to r.body.bytes() }
    }

    private fun redirected(previous: Request, url: HttpUrl, status: Int): Request {
        val keepMethod = status == 307 || status == 308
        val b = previous.newBuilder().url(url)
        if (!keepMethod && previous.method != "GET" && previous.method != "HEAD") {
            b.method("GET", null).removeHeader("Content-Type")
        }
        return b.build()
    }

    private fun emitFor(error: ApiError, asked: Int) {
        val event = when {
            error is ApiError.Unauthorized -> ApiEvent.Unauthorized(error.deleted)
            error is ApiError.SpendCapReached -> ApiEvent.SpendCapped(error.text)
            error is ApiError.SubscriptionRequired -> ApiEvent.SubscriptionRequired(error.text)
            error is ApiError.NotApproved -> ApiEvent.NotApproved
            error.isNoSubscription -> ApiEvent.NotLetIn
            error.isFreePeriodNotStarted -> ApiEvent.FreePeriodNotStarted
            else -> null
        }
        if (event != null) eventHandler?.invoke(event, asked)
    }

    /** Sends [request] and reads the answer as a JSON object with [read]. */
    suspend fun <T> send(request: ApiRequest, read: (JsonObject) -> T): T {
        val response = execute(request)
        return decode(response.body, request.path, read)
    }

    fun <T> decode(text: String, path: String, read: (JsonObject) -> T): T = try {
        read(LooreJson.parseObject(text))
    } catch (e: ApiError) {
        throw e
    } catch (e: Exception) {
        throw ApiError.Decoding("$path: ${e.message}")
    }

    // Conveniences

    suspend fun <T> get(
        path: String,
        query: List<Pair<String, String>> = emptyList(),
        poll: Boolean = false,
        read: (JsonObject) -> T,
    ): T = send(ApiRequest("GET", path, query, isPoll = poll), read)

    suspend fun <T> post(path: String, json: JsonElement? = null, read: (JsonObject) -> T): T =
        send(ApiRequest.json("POST", path, json), read)

    suspend fun <T> put(path: String, json: JsonElement?, read: (JsonObject) -> T): T =
        send(ApiRequest.json("PUT", path, json), read)

    suspend fun <T> patch(path: String, json: JsonElement?, read: (JsonObject) -> T): T =
        send(ApiRequest.json("PATCH", path, json), read)

    suspend fun <T> delete(path: String, query: List<Pair<String, String>> = emptyList(), read: (JsonObject) -> T): T =
        send(ApiRequest("DELETE", path, query), read)

    /** For answers the app ignores (any body, or none). */
    suspend fun send(request: ApiRequest) {
        execute(request)
    }

    /** The cookies the app holds for its backend (to seed web views and media requests). */
    fun backendCookies(): List<Cookie> {
        val host = LooseUrl.parse(origin).host ?: return emptyList()
        return cookieJar.all().filter { CookieVault.appliesTo(it, host) }
    }

    companion object {
        const val DEFAULT_TIMEOUT = 60L
        const val POLL_TIMEOUT = 10L
        const val RESOURCE_TIMEOUT_SECONDS = 2L * 60 * 60
        const val MAX_REDIRECTS = 5
        const val CLIENT_HEADER = "X-Loore-Client"
        const val CLIENT_NAME = "android"
        private val BODY_METHODS = setOf("POST", "PUT", "PATCH")
        private val NON_IDEMPOTENT = setOf("POST", "PUT", "PATCH", "DELETE")

        /** Redirects are followed only for `/api/` paths; `/auth/` ones come back to the caller. */
        fun shouldFollowRedirect(path: String): Boolean = path.startsWith("/api/")

        /** `Loore-Android/<version> (Android <release>)`. */
        fun userAgent(version: String, androidRelease: String) = "Loore-Android/$version (Android $androidRelease)"
    }
}

/**
 * Runs the call and reads its answer with [read] on an IO thread; the answer
 * is closed afterwards. The connection can be lost up to the last byte of the
 * body, so everything that reads one goes through here, inside the caller's
 * `catch (e: IOException)` (#1004: outside it, the exception ended the app).
 * Cancelling the coroutine cancels the call, also in the middle of the body:
 * the caller gets its cancellation at once, never the closed connection's error.
 */
suspend fun <T> Call.answer(read: (Response) -> T): T {
    val response = await()
    return suspendCancellableCoroutine { cont ->
        cont.invokeOnCancellation { cancel() }
        Dispatchers.IO.asExecutor().execute { cont.resumeWith(runCatching { response.use(read) }) }
    }
}

/** The answer's headers, from OkHttp's dispatcher; cancelling the coroutine cancels the call. */
private suspend fun Call.await(): Response = suspendCancellableCoroutine { cont ->
    enqueue(object : Callback {
        override fun onResponse(call: Call, response: Response) {
            cont.resume(response) { _, value, _ -> value.close() }
        }

        override fun onFailure(call: Call, e: IOException) {
            if (!cont.isCancelled) cont.resumeWithException(e)
        }
    })
    cont.invokeOnCancellation { runCatching { cancel() } }
}
