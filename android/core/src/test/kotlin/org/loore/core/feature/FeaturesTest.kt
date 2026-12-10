package org.loore.core.feature

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.fixture
import org.loore.core.json.LooreJson
import org.loore.core.model.NodeDetail
import org.loore.core.model.UpdatesPayload
import org.loore.core.nav.AppTab
import org.loore.core.nav.Router
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.Phase
import org.loore.core.text.TermsBlock
import org.loore.core.text.TermsText

private suspend fun eventually(condition: () -> Boolean): Boolean {
    repeat(150) {
        if (condition()) return true
        delay(20)
    }
    return condition()
}

/** Port of `NodePrefetchTests`: open after arrival or after the wait, never on a screen that changed. */
class NodePrefetchTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val node = NodeDetail.parse(fixture("node_detail.json"))

    @After
    fun tearDown() = scope.cancel()

    @Test
    fun opensWhenTheNodeArrivesAndHandsItOver() = runBlocking {
        val router = Router()
        val prefetch = NodePrefetch(scope, fetch = { node }, maxWaitMs = 5_000)
        var opened = 0
        prefetch.open(node.id, router) { opened += 1 }
        assertTrue(eventually { opened == 1 })
        assertFalse(prefetch.isPending.value)
        val handoff = prefetch.take(node.id)
        assertTrue(handoff is NodePrefetch.Handoff.Arrived)
        assertNull("handed over once", prefetch.take(node.id))
    }

    @Test
    fun opensAfterTheWaitWithTheRequestStillInFlight() = runBlocking {
        val gate = CompletableDeferred<NodeDetail>()
        val prefetch = NodePrefetch(scope, fetch = { gate.await() }, maxWaitMs = 50)
        var opened = 0
        prefetch.open(node.id, Router()) { opened += 1 }
        assertTrue(prefetch.isPending.value)
        assertTrue(eventually { opened == 1 })
        val handoff = prefetch.take(node.id) as NodePrefetch.Handoff.InFlight
        gate.complete(node)
        assertEquals(node.id, handoff.request.await().id)
    }

    @Test
    fun nothingOpensWhenTheScreenChanged() = runBlocking {
        val gate = CompletableDeferred<NodeDetail>()
        val router = Router()
        val prefetch = NodePrefetch(scope, fetch = { gate.await() }, maxWaitMs = 5_000)
        var opened = 0
        prefetch.open(node.id, router) { opened += 1 }
        router.select(AppTab.MORE)
        gate.complete(node)
        delay(200)
        assertEquals(0, opened)
        assertFalse(prefetch.isPending.value)
    }

    @Test
    fun anotherNodeCancelsTheFirst() = runBlocking {
        val first = CompletableDeferred<NodeDetail>()
        val prefetch = NodePrefetch(scope, fetch = { id -> if (id == 1) first.await() else node }, maxWaitMs = 5_000)
        val opened = mutableListOf<Int>()
        val router = Router()
        prefetch.open(1, router) { opened += 1 }
        prefetch.open(node.id, router) { opened += node.id }
        assertTrue(eventually { opened == listOf(node.id) })
        first.complete(node)
        delay(100)
        assertEquals(listOf(node.id), opened)
    }

    @Test
    fun aStaleHandoffIsNotUsed() = runBlocking {
        var now = 0L
        val prefetch = NodePrefetch(scope, fetch = { node }, maxWaitMs = 5_000, freshForMs = 10_000, clock = { now })
        var opened = false
        prefetch.open(node.id, Router()) { opened = true }
        assertTrue(eventually { opened })
        now = 10_001
        assertNull(prefetch.take(node.id))
    }
}

/** The thread page's loading and its error texts (#704). */
class ThreadModelTest {
    private val backend = TestBackend()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
    }

    @Test
    fun anEntryNotSharedSaysSoPlainly() = runBlocking {
        backend.enqueue(backend.json(404, """{"error":"Node not found"}"""))
        val model = ThreadModel(41, backend.client, null, scope) { 5 }
        model.start()
        assertTrue(eventually { model.state.value.pageError != null })
        assertEquals("This entry isn't shared with you. It may be private, or it may have been deleted.", model.state.value.pageError)
    }

    @Test
    fun otherFailuresSayTheFetchFailed() = runBlocking {
        backend.enqueue(backend.json(500, "{}"))
        val model = ThreadModel(41, backend.client, null, scope) { 5 }
        model.start()
        assertTrue(eventually { model.state.value.pageError != null })
        assertEquals(ThreadModel.FETCH_FAILED, model.state.value.pageError)
    }

    @Test
    fun aLoadedThreadHasItsRowsAndItsOwner() = runBlocking {
        backend.enqueue(backend.json(200, fixture("node_detail.json")))
        val model = ThreadModel(201084, backend.client, null, scope) { 5 }
        model.start()
        assertTrue(eventually { model.state.value.node != null })
        assertEquals(5, model.state.value.rows.size)
        assertTrue(model.isOwner)
        assertEquals("/api/nodes/201084", backend.take().path)
    }
}

/** The restore question (#269) and the Account basics. */
class AccountPagesTest {
    private val backend = TestBackend()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val app = AppState(backend.client, backend.auth, InMemoryPrefs(), scope, deviceZone = { "UTC" }).apply { skipUpdates = true }

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
    }

    private fun serve(routes: Map<String, () -> MockResponse>) {
        backend.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                routes["${request.method} ${request.requestUrl?.encodedPath}"]?.invoke() ?: backend.json(200, "{}")
        }
    }

    @Test
    fun theRestoreOfferSaysUntilWhen() = runBlocking {
        serve(mapOf("GET /api/account/restore" to { backend.json(200, """{"username":"ana","delete_on":"2026-12-23T12:00:00Z","restorable":true}""") }))
        val model = AccountRestoreModel(app)
        model.load()
        assertEquals("Restore your account?", model.state.value.heading)
        assertTrue(model.state.value.message.startsWith("You deleted @ana. You can restore it until December 23, 2026"))
    }

    @Test
    fun noOfferMeansNothingToRestore() = runBlocking {
        serve(mapOf("GET /api/account/restore" to { backend.json(404, """{"error":"none"}""") }))
        val model = AccountRestoreModel(app)
        model.load()
        assertEquals("Nothing to restore here", model.state.value.heading)
    }

    @Test
    fun restoringSignsIn() = runBlocking {
        serve(
            mapOf(
                "GET /api/account/restore" to { backend.json(200, """{"username":"ana","restorable":true}""") },
                "POST /api/account/restore" to { backend.json(200, """{"user_id":5}""", "Set-Cookie" to "session=restored; Path=/; HttpOnly") },
                "GET /api/dashboard/" to { backend.json(200, """{"user":{"id":5,"username":"ana","approved":true,"terms_up_to_date":true,"timezone":"UTC"}}""") },
            ),
        )
        app.auth.startObservingCookies()
        val model = AccountRestoreModel(app)
        model.load()
        model.restore()
        assertEquals(Phase.SignedIn, app.phase.value)
        assertEquals("ana", app.user.value?.username)
    }

    @Test
    fun keepingItDeleted() = runBlocking {
        serve(mapOf("GET /api/account/restore" to { backend.json(200, """{"username":"ana","restorable":true}""") }))
        val model = AccountRestoreModel(app)
        model.load()
        model.keepDeleted()
        assertEquals("Your account stays deleted", model.state.value.heading)
        assertEquals("You are signed out. Nothing else changes.", model.state.value.message)
    }

    @Test
    fun usernameRulesAndSave() = runBlocking {
        app.useForTesting(org.loore.core.model.CurrentUser(id = 5, username = "old", approved = true, termsUpToDate = true))
        assertEquals("Username cannot be empty.", AccountModel.usernameError("  "))
        assertEquals("Only letters, numbers, and underscores allowed.", AccountModel.usernameError("a b"))
        assertEquals("Username must be 64 characters or fewer.", AccountModel.usernameError("a".repeat(65)))
        serve(mapOf("PUT /api/dashboard/user" to { backend.json(200, """{"user":{"id":5,"username":"new_name","approved":true,"terms_up_to_date":true}}""") }))
        val model = AccountModel(app)
        model.setUsername("new_name")
        model.saveUsername()
        assertEquals(AccountModel.Message(AccountModel.Kind.SUCCESS, "Username updated."), model.state.value.usernameMessage)
        assertEquals("new_name", app.user.value?.username)
        assertEquals("""{"username":"new_name"}""", backend.take().body.readUtf8())
    }

    @Test
    fun craftModeFlipsAtOnceAndIsSaved() = runBlocking {
        app.useForTesting(org.loore.core.model.CurrentUser(id = 5, approved = true, termsUpToDate = true, craftMode = false))
        serve(mapOf("PUT /api/dashboard/user" to { backend.json(200, """{"user":{"id":5,"approved":true,"terms_up_to_date":true,"craft_mode":true}}""") }))
        app.setCraftMode(true)
        assertTrue(app.capabilities.craftMode)
        assertEquals("""{"craft_mode":true}""", backend.take().body.readUtf8())
    }

    @Test
    fun thePlanNamesTheStateOnly() {
        app.useForTesting(org.loore.core.model.CurrentUser(id = 5, plan = org.loore.core.model.Plan.ALPHA))
        assertEquals("Plan", AccountModel(app).planLabel)
        assertEquals("Alpha", AccountModel(app).planText)
    }
}

/** The Updates channel: decoding and what each button sends. */
class UpdatesTest {
    private val backend = TestBackend()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
    }

    @Test
    fun emptyAndFullPayloads() {
        assertTrue(UpdatesPayload.from(LooreJson.parseObject(fixture("updates_empty.json"))).isEmpty)
        val payload = UpdatesPayload.from(
            LooreJson.parseObject(
                """{"changelog":[{"id":"glean","title":"Glean","date":"2026-09-28","body":"See /account#model"}],
                "notifications":[{"id":3,"type":"profile_ready","title":"Your profile is ready","link":"/profile","meta":{"version":"7","created_at":"2026-08-09T10:00:00Z"}}],
                "polls":[{"id":9,"question":"How is it?","draft_terms":{"model":"Opus","data_source":"recent_window"},"response":{"status":"drafting","content":""}}]}""",
            ),
        )
        assertEquals(3, payload.totalCount)
        assertEquals("v7 · Aug 9, 2026", UpdatesModel.stamp(payload.notifications[0]))
        assertEquals("drafting", payload.polls[0].response?.status)
    }

    @Test
    fun laterAndGotItSendTheirMarkAndLeaveTheList() = runBlocking {
        backend.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) = backend.json(200, "{}")
        }
        val payload = UpdatesPayload.from(
            LooreJson.parseObject("""{"notifications":[{"id":3,"type":"fix_ready","title":"Fixed"}],"changelog":[{"id":"a b","title":"A"}]}"""),
        )
        val model = UpdatesModel(payload, backend.client, scope)
        assertFalse(model.startsHalfHeight)
        model.markNotification(payload.notifications[0], "read")
        model.markChangelog(payload.changelog[0], "skip")
        assertTrue(model.items.value.isEmpty)
        val paths = setOf(backend.take().path, backend.take().path)
        assertEquals(setOf("/api/updates/notifications/3/read", "/api/updates/changelog/a%20b/skip"), paths)
    }
}

/** The Terms text (`TermsText.swift`), checked word for word against the web by android/scripts/check_terms_text.py. */
class TermsTextTest {
    @Test
    fun versionAndShape() {
        assertEquals("2.0", TermsText.VERSION)
        assertEquals(TermsBlock.Title("Terms & Conditions"), TermsText.blocks.first())
        val last = TermsText.blocks.last() as TermsBlock.Paragraph
        assertTrue(last.text.startsWith("By clicking \"I Agree\""))
        assertTrue(TermsText.blocks.any { it is TermsBlock.Table })
        assertTrue(TermsText.blocks.filterIsInstance<TermsBlock.Footnote>().single().text.contains("Terms Version: 2.0"))
    }
}
