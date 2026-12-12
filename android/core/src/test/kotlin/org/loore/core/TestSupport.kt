package org.loore.core

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExecutorCoroutineDispatcher
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.QueueDispatcher
import okhttp3.mockwebserver.RecordedRequest
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.junit.After
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.Plan
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.net.ApiClient
import org.loore.core.net.MemoryCookieJar
import org.loore.core.state.AppEnvironment
import java.io.File
import java.net.InetAddress
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Reads a JSON fixture from the iPhone app's `ios/LooreTests/Fixtures`
 * (captured from the local backend as test user 5), shared by both apps.
 */
fun fixture(name: String): String {
    val dir = System.getProperty("loore.fixtures") ?: error("loore.fixtures is not set (see core/build.gradle.kts)")
    val file = File(dir, name)
    check(file.exists()) { "Missing fixture $name in $dir" }
    return file.readText()
}

/** A request a stubbed test server answered. */
data class Seen(val method: String, val path: String, val query: String?, val body: String) {
    val call: String get() = "$method $path"
    val json: JsonObject? get() = runCatching { LooreJson.parseObject(body) }.getOrNull()
}

/** A local test server on 127.0.0.1 (never `localhost`) and a client pointed at it. */
class TestBackend : AutoCloseable {
    val server = MockWebServer().apply {
        // A request with no answer queued gets a 404 at once instead of waiting.
        (dispatcher as? QueueDispatcher)?.setFailFast(true)
        start(InetAddress.getByName("127.0.0.1"), 0)
    }
    /** The server's address as 127.0.0.1 (its own URL names `localhost`). */
    val origin: String = "http://127.0.0.1:${server.port}"
    val jar = MemoryCookieJar()
    val client = ApiClient(
        environment = AppEnvironment.PRODUCTION,
        cookieJar = jar,
        userAgent = "Loore-Android/test (Android test)",
        timeZone = { "Europe/Prague" },
        originOverride = origin,
    )
    val store = InMemorySecureStore()
    val vault = CookieVault(store, AppEnvironment.PRODUCTION, host = "127.0.0.1")
    val auth = AuthService(client, vault)

    fun json(status: Int, body: String, vararg headers: Pair<String, String>): MockResponse {
        val r = MockResponse().setResponseCode(status).setHeader("Content-Type", "application/json").setBody(body)
        headers.forEach { (k, v) -> r.addHeader(k, v) }
        return r
    }

    fun enqueue(response: MockResponse) = server.enqueue(response)

    /** The next request the server received; fails after 5 s instead of waiting forever. */
    fun take(): RecordedRequest = server.takeRequest(5, TimeUnit.SECONDS) ?: error("no request reached the test server")

    /** Requests [stub] answered, in the order they arrived. */
    val seen = CopyOnWriteArrayList<Seen>()

    /** Answers every request with [handler] and keeps each one (the iPhone's `StubURLProtocol`). */
    fun stub(handler: (Seen) -> MockResponse) {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val url = request.requestUrl
                val seen = Seen(request.method ?: "", url?.encodedPath ?: "", url?.encodedQuery, request.body.readUtf8())
                this@TestBackend.seen += seen
                return handler(seen)
            }
        }
    }

    /** Requests seen so far as "METHOD /path". */
    val calls: List<String> get() = seen.map { it.call }

    /** The JSON body of the last request seen as [call] ("METHOD /path"). */
    fun body(call: String): JsonObject? = seen.lastOrNull { it.call == call }?.json

    override fun close() {
        runCatching { server.shutdown() }
    }
}

/**
 * Shared setup (the iPhone's `StubbedAppTestCase`): an [AppState] signed in
 * as test user 5 whose API goes to a stubbed [TestBackend]. Screens' models
 * run on one thread, as the iPhone's run on the main actor: [main] stands in
 * for the app's main dispatcher, and [test] runs a test body on it.
 */
abstract class StubbedAppTest {
    protected val backend = TestBackend()
    protected val main: ExecutorCoroutineDispatcher = Executors.newSingleThreadExecutor().asCoroutineDispatcher()
    protected val scope = CoroutineScope(SupervisorJob() + main)
    protected val prefs = InMemoryPrefs()
    protected val app = AppState(backend.client, backend.auth, prefs, scope, deviceZone = { "UTC" }).apply {
        skipUpdates = true
        useForTesting(USER)
    }

    protected val calls: List<String> get() = backend.calls
    protected fun body(call: String): JsonObject? = backend.body(call)

    protected fun json(status: Int, body: String): MockResponse = backend.json(status, body)

    protected fun test(block: suspend CoroutineScope.() -> Unit) = runBlocking(main) { block() }

    /** Waits up to 3 s for [condition], checking on the test's thread. */
    protected suspend fun eventually(condition: () -> Boolean): Boolean {
        repeat(150) {
            if (condition()) return true
            delay(20)
        }
        return condition()
    }

    @After
    fun closeStubbedApp() {
        scope.cancel()
        main.close()
        backend.close()
    }

    companion object {
        val USER = CurrentUser(
            id = 5, username = "seowriter", approved = true, termsUpToDate = true, plan = Plan.ALPHA, craftMode = true,
            preferredModel = "gpt-6-luna", defaultPrivacyLevel = PrivacyLevel.PRIVATE, defaultAIUsage = AIUsage.CHAT,
            shareV1Enabled = true, voiceModeEnabled = true, timezone = "UTC",
        )
    }
}
