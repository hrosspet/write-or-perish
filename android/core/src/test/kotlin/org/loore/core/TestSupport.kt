package org.loore.core

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.QueueDispatcher
import okhttp3.mockwebserver.RecordedRequest
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.net.ApiClient
import org.loore.core.net.MemoryCookieJar
import org.loore.core.state.AppEnvironment
import java.io.File
import java.net.InetAddress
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

    override fun close() {
        runCatching { server.shutdown() }
    }
}
