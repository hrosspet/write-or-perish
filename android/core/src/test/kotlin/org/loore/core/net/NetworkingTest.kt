package org.loore.core.net

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.json.LooreJson
import org.loore.core.json.string
import org.loore.core.model.DeletedAccount
import org.loore.core.model.LooreDate
import org.loore.core.text.SpendCap
import java.net.ConnectException
import java.net.UnknownHostException

/** Port of `APIErrorMappingTests` (ios/LooreTests/NetworkingTests.swift). */
class ApiErrorTest {
    private fun map(status: Int, body: String, contentType: String = "application/json") =
        ApiError.from(status, contentType, body)

    @After
    fun reset() {
        SpendCap.liftsWithPayment = false
        ApiError.paymentsEnabled = false
    }

    @Test
    fun unauthorized() {
        assertEquals(ApiError.Unauthorized(), map(401, """{"error":"Unauthorized"}"""))
        assertEquals(ApiError.Unauthorized(), map(401, "<html>", contentType = "text/html"))
    }

    @Test
    fun unauthorizedForADeletedAccount() {
        assertEquals(
            ApiError.Unauthorized(DeletedAccount(5, LooreDate.parse("2026-12-23T10:00:00Z"), true)),
            map(401, """{"error":"Unauthorized","code":"account_deleted","user_id":5,"delete_on":"2026-12-23T10:00:00Z","restorable":true}"""),
        )
        val gone = map(401, """{"error":"Unauthorized","code":"account_deleted","user_id":5,"delete_on":null,"restorable":false}""")
        assertEquals(ApiError.Unauthorized(DeletedAccount(5, null, false)), gone)
        assertEquals(401, gone.status)
        assertEquals(ApiError.Unauthorized(), map(401, """{"error":"Unauthorized","code":"other","user_id":5}"""))
        assertEquals(ApiError.Unauthorized(), map(401, """{"error":"Unauthorized","code":"account_deleted"}"""))
        assertEquals(ApiError.Unauthorized(), map(401, """{"code":"account_deleted","user_id":5}""", contentType = "text/html"))
        assertEquals(
            ApiError.Unauthorized(DeletedAccount(5, LooreDate.parse("2026-12-23T10:00:00Z"), true)),
            map(401, """{"code":"account_deleted","user_id":5,"delete_on":"2026-12-23T10:00:00Z"}"""),
        )
    }

    @Test
    fun spendCap() {
        val text = "You've reached your monthly usage limit for the free alpha. It resets at the start of next month."
        assertEquals(ApiError.SpendCapReached(text), map(402, """{"error":"monthly_spend_limit_reached","message":"$text"}"""))
        assertEquals(
            ApiError.SpendCapReached(ApiError.DEFAULT_SPEND_CAP_MESSAGE),
            map(402, """{"error":"monthly_spend_limit_reached"}"""),
        )
        // A cap only the first payment lifts (#438).
        map(402, """{"error":"monthly_spend_limit_reached","lifts_with_payment":true}""")
        assertTrue(SpendCap.liftsWithPayment)
        assertEquals(
            ApiError.SpendCapReached(SpendCap.UNTIL_PAYMENT_MESSAGE),
            map(402, """{"error":"monthly_spend_limit_reached","lifts_with_payment":true}"""),
        )
    }

    @Test
    fun subscriptionRequiredAndNoSubscription() {
        assertEquals(
            ApiError.SubscriptionRequired(ApiError.DEFAULT_SUBSCRIPTION_MESSAGE),
            map(402, """{"error":"subscription_required"}"""),
        )
        val none = map(402, """{"error":"no_subscription","message":"No subscription."}""")
        assertTrue(none.isNoSubscription)
        assertEquals(402, none.status)
    }

    @Test
    fun notApprovedVersusOther403() {
        assertEquals(
            ApiError.NotApproved("Your account is not approved. Please wait for approval."),
            map(403, """{"error":"Your account is not approved. Please wait for approval."}"""),
        )
        assertEquals(
            ApiError.NotApproved("This account is not active."),
            map(403, """{"error":"This account is not active.","code":"account_not_active"}"""),
        )
        val other = map(403, """{"error":"Not authorized"}""")
        assertEquals(403, other.status)
        assertEquals("Not authorized", other.serverMessage)
    }

    @Test
    fun htmlBodiesAreNotDecoded() {
        val error = map(404, "<!doctype html><title>404 Not Found</title>", contentType = "text/html; charset=utf-8")
        assertEquals(ApiError.Server(404, null), error)
        assertTrue(error.isNotFound)
        assertNull(error.serverMessage)
        assertEquals("fallback", error.userMessage("fallback"))
    }

    @Test
    fun jsonBodyFields() {
        val error = map(400, """{"error":"Could not parse init segment from first chunk","detail":"x","code":"init_parse_failed"}""")
        assertEquals("init_parse_failed", error.code)
        assertEquals("Could not parse init segment from first chunk", error.serverMessage)
        val confirm = map(403, """{"error":"This confirmation link was requested from a different Loore account.","reason":"other_account"}""")
        assertEquals("other_account", confirm.reason)
        val charCap = map(422, """{"error":"Content exceeds…","char_cap":100000}""")
        assertEquals(JsonPrimitive(100000), charCap.body?.extra?.get("char_cap"))
    }

    @Test
    fun transportErrors() {
        val offline = ApiError.fromTransport(UnknownHostException("loore.org"))
        assertTrue(offline.isOffline)
        assertNull(offline.status)
        assertTrue(ApiError.fromTransport(ConnectException("refused")).isOffline)
        // Cut before the headers' end and in the body, in OkHttp's words.
        assertTrue(ApiError.fromTransport(java.io.IOException("unexpected end of stream on http://127.0.0.1/...", java.io.EOFException())).isOffline)
        assertTrue(ApiError.fromTransport(java.net.ProtocolException("unexpected end of stream")).isOffline)
        assertTrue(ApiError.fromTransport(java.io.EOFException()).isOffline)
        assertTrue(ApiError.fromTransport(java.io.IOException("Canceled")).isCancelled)
        assertEquals(ApiError.Unauthorized(), ApiError.fromTransport(ApiError.Unauthorized()))
        assertFalse(ApiError.fromTransport(java.io.IOException("other")).isOffline)
    }
}

/** Port of `APIPathTests`. */
class ApiPathTest {
    @Test
    fun slashRootsGetTheirSlash() {
        assertEquals("/api/dashboard/", ApiPath.canonical("/api/dashboard"))
        assertEquals("/api/nodes/", ApiPath.canonical("/api/nodes"))
        assertEquals("/api/drafts/?parent_id=12", ApiPath.canonical("/api/drafts?parent_id=12"))
        assertEquals("/api/todo/", ApiPath.canonical("/api/todo"))
        assertEquals("/api/voice/", ApiPath.canonical("/api/voice"))
        assertEquals("/api/dashboard/", ApiPath.canonical("/api/dashboard/"))
    }

    @Test
    fun noSlashRootsLoseIt() {
        assertEquals("/api/updates", ApiPath.canonical("/api/updates/"))
        assertEquals("/api/share", ApiPath.canonical("/api/share/"))
        assertEquals("/api/updates", ApiPath.canonical("/api/updates"))
        assertEquals("/api/tool-approvals", ApiPath.canonical("/api/tool-approvals/"))
    }

    @Test
    fun otherPathsUntouched() {
        assertEquals("/api/log", ApiPath.canonical("/api/log"))
        assertEquals("/api/nodes/12/llm-status", ApiPath.canonical("/api/nodes/12/llm-status"))
        assertEquals("/api/dashboard/user", ApiPath.canonical("/api/dashboard/user"))
    }

    @Test
    fun declaredConstantsAreCanonical() {
        for (path in listOf(ApiPath.DASHBOARD, ApiPath.NODES, ApiPath.DRAFTS, ApiPath.TODO, ApiPath.ARTIFACTS,
            ApiPath.PROFILE, ApiPath.PROMPTS, ApiPath.VOICE, ApiPath.UPDATES, ApiPath.SHARE)) {
            assertEquals(path, ApiPath.canonical(path))
        }
    }

    @Test
    fun sessionIdsAreEscaped() {
        assertEquals("/api/drafts/streaming/a%20b%2Fc/status", ApiPath.streamingStatus("a b/c"))
        assertEquals("/api/commons/permalink/ana/a-first-entry", ApiPath.commonsPermalink("ana", "a-first-entry"))
    }

    @Test
    fun redirectPolicy() {
        assertTrue(ApiClient.shouldFollowRedirect("/api/dashboard"))
        assertFalse(ApiClient.shouldFollowRedirect("/auth/logout"))
        assertFalse(ApiClient.shouldFollowRedirect("/auth/magic-link/verify"))
    }
}

/** Port of `APIClientTests`, against a local test server. */
class ApiClientTest {
    private val backend = TestBackend()

    @After
    fun close() = backend.close()

    /** Review B7: a request that changes something is never sent again by OkHttp's connection retry. */
    @Test
    fun requestsThatChangeSomethingAreNotRetriedSilently() {
        for (method in listOf("POST", "PUT", "PATCH", "DELETE")) {
            assertEquals(method, false, backend.client.clientFor(ApiRequest(method, "/api/nodes/")).retryOnConnectionFailure)
        }
        assertEquals(true, backend.client.clientFor(ApiRequest("GET", "/api/log")).retryOnConnectionFailure)
        assertEquals(false, backend.client.clientFor(ApiRequest("POST", "/api/x", timeoutSeconds = 300)).retryOnConnectionFailure)
    }

    @Test
    fun standardHeadersAndCanonicalUrl() = runBlocking {
        backend.enqueue(backend.json(200, """{"timezone":"Europe/Prague"}"""))
        val zone = backend.client.get("/api/dashboard") { it.string("timezone") }
        assertEquals("Europe/Prague", zone)
        val request = backend.take()
        assertEquals("/api/dashboard/", request.path)
        assertEquals("Europe/Prague", request.getHeader("X-Timezone"))
        assertEquals("application/json", request.getHeader("Accept"))
        assertEquals("android", request.getHeader("X-Loore-Client"))
        assertEquals("Loore-Android/test (Android test)", request.getHeader("User-Agent"))
        assertNull(request.getHeader("Cache-Control"))
    }

    @Test
    fun pollsSendNoCache() = runBlocking {
        backend.enqueue(backend.json(200, """{"node_id":5,"status":"processing"}"""))
        backend.client.get(ApiPath.llmStatus(5), poll = true) { it.string("status") }
        assertEquals("no-cache", backend.take().getHeader("Cache-Control"))
    }

    @Test
    fun jsonBodyAndQueryEncoding() = runBlocking {
        backend.enqueue(backend.json(200, "{}"))
        backend.client.put(ApiPath.USER, buildJsonObject { put("craft_mode", true); put("username", "a b") }) { it }
        val request = backend.take()
        assertEquals("PUT", request.method)
        assertEquals("application/json", request.getHeader("Content-Type"))
        val body = LooreJson.parseObject(request.body.readUtf8())
        assertEquals(JsonPrimitive(true), body["craft_mode"])
        assertEquals(JsonPrimitive("a b"), body["username"])

        val cursor = "2026-09-30T10:11:12.345678+00:00|98765"
        val url = backend.client.buildRequest(ApiRequest("GET", ApiPath.LOG, listOf("cursor" to cursor))).url
        assertEquals(cursor, url.queryParameter("cursor"))
        assertTrue("a + is sent as %2B: $url", url.toString().contains("%2B00"))
    }

    @Test
    fun apiRedirectsAreFollowedAndAuthRedirectsComeBack() = runBlocking {
        backend.enqueue(MockResponse().setResponseCode(308).addHeader("Location", "/api/log/"))
        backend.enqueue(backend.json(200, """{"nodes":[]}"""))
        backend.client.get(ApiPath.LOG) { it }
        assertEquals("/api/log", backend.take().path)
        assertEquals("/api/log/", backend.take().path)

        backend.enqueue(MockResponse().setResponseCode(302).addHeader("Location", "https://api.x.com/oauth"))
        val answer = backend.client.execute(ApiRequest("GET", ApiPath.LOGOUT))
        assertEquals(302, answer.status)
        assertEquals("https://api.x.com/oauth", answer.header("Location"))
        assertEquals(3, backend.server.requestCount)
    }

    @Test
    fun errorsRaiseEvents() = runBlocking {
        val events = mutableListOf<ApiEvent>()
        backend.client.eventHandler = { event, _ -> events.add(event) }
        backend.enqueue(backend.json(401, """{"error":"Unauthorized"}"""))
        backend.enqueue(backend.json(402, """{"error":"monthly_spend_limit_reached","message":"capped"}"""))
        backend.enqueue(backend.json(403, """{"error":"Your account is not approved. Please wait for approval."}"""))
        backend.enqueue(MockResponse().setResponseCode(404).setHeader("Content-Type", "text/html").setBody("<html>"))
        backend.enqueue(backend.json(402, """{"error":"no_subscription","message":"No subscription."}"""))
        for (path in listOf("/api/a", "/api/b", "/api/c", "/api/d", "/api/e")) {
            try {
                backend.client.get(path) { it }
                fail("expected an error for $path")
            } catch (_: ApiError) {
            }
        }
        assertEquals(
            listOf(ApiEvent.Unauthorized(), ApiEvent.SpendCapped("capped"), ApiEvent.NotApproved, ApiEvent.NotLetIn),
            events,
        )
        SpendCap.liftsWithPayment = false
    }

    @Test
    fun anAnswerThatSetsACookieUpdatesTheStoredSignIn() = runBlocking {
        backend.auth.startObservingCookies()
        backend.enqueue(backend.json(200, "{}", "Set-Cookie" to "session=refreshed; Path=/; HttpOnly"))
        backend.client.get(ApiPath.DASHBOARD) { it }
        assertEquals("refreshed", backend.vault.load()?.cookie("session")?.value)
        // And the jar sends it back.
        backend.enqueue(backend.json(200, "{}"))
        backend.client.get(ApiPath.LOG) { it }
        backend.take()
        assertEquals("session=refreshed", backend.take().getHeader("Cookie"))
    }

    @Test
    fun decodingFailureIsReported() = runBlocking {
        backend.enqueue(backend.json(200, "[1, 2]"))
        try {
            backend.client.get("/api/x") { it }
            fail("expected a decoding error")
        } catch (e: ApiError.Decoding) {
            assertTrue(e.detail, e.detail.startsWith("/api/x"))
        }
    }

    @Test
    fun offlineIsATransportError() = runBlocking {
        backend.server.shutdown()
        try {
            backend.client.get(ApiPath.LOG) { it }
            fail("expected a transport error")
        } catch (e: ApiError) {
            assertTrue(e.toString(), e.isOffline)
        }
    }
}
