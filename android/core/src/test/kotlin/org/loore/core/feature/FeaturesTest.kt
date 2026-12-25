package org.loore.core.feature

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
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
import org.loore.core.model.PendingPoll
import org.loore.core.model.UpdatesPayload
import org.loore.core.nav.AppTab
import org.loore.core.nav.Router
import org.loore.core.net.ApiError
import org.loore.core.net.ServerErrorBody
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.Phase
import org.loore.core.text.TermsAcceptance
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
    // One thread, as the app runs it on the main thread (a pool raced its state).
    private val main = java.util.concurrent.Executors.newSingleThreadExecutor().asCoroutineDispatcher()
    private val scope = CoroutineScope(SupervisorJob() + main)
    private val node = NodeDetail.parse(fixture("node_detail.json"))

    @After
    fun tearDown() {
        scope.cancel()
        main.close()
    }

    @Test
    fun opensWhenTheNodeArrivesAndHandsItOver() = runBlocking(main) {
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
    fun opensAfterTheWaitWithTheRequestStillInFlight() = runBlocking(main) {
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
    fun nothingOpensWhenTheScreenChanged() = runBlocking(main) {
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
    fun anotherNodeCancelsTheFirst() = runBlocking(main) {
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
    fun aStaleHandoffIsNotUsed() = runBlocking(main) {
        var now = 0L
        val prefetch = NodePrefetch(scope, fetch = { node }, maxWaitMs = 5_000, freshForMs = 10_000, clock = { now })
        var opened = false
        prefetch.open(node.id, Router()) { opened = true }
        assertTrue(eventually { opened })
        now = 10_001
        assertNull(prefetch.take(node.id))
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
        assertNull(payload.polls[0].response?.generatedByName)
    }

    /**
     * The first-visit stories (2026-12-14, the web's PR 910): "Drafted by" names the model
     * that wrote the draft (`generated_by_name`), not the one a new draft would use now.
     */
    @Test
    fun thePollDraftNamesTheModelThatWroteIt() {
        fun poll(response: String) = PendingPoll.from(
            LooreJson.parseObject(
                """{"id":9,"question":"How is it?","draft_terms":{"model":"Claude Opus 5.5","data_source":"recent_window"},"response":$response}""",
            ),
        )
        val written = PollModel(
            poll("""{"status":"draft","content":"Voice on walks.","generated_by":"gpt-5.6-astra","generated_by_name":"GPT-5.6 Astra"}"""),
            backend.client, scope, {},
        )
        assertEquals("GPT-5.6 Astra", written.draftedBy)
        assertEquals(
            "Drafted by GPT-5.6 Astra from your recent writing (as much as fits its context window) — please review and edit before sending.",
            written.draftedByNote,
        )
        // An older server sends no name: the model a new draft would use, as before.
        val older = PollModel(poll("""{"status":"draft","content":"x","generated_by":"claude-opus-5.5"}"""), backend.client, scope, {})
        assertEquals("Claude Opus 5.5", older.draftedBy)
        val blank = PollModel(poll("""{"status":"draft","content":"x","generated_by":"m","generated_by_name":" "}"""), backend.client, scope, {})
        assertEquals("Claude Opus 5.5", blank.draftedBy)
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

/** The Terms text, generated from frontend/src/legal/terms.json by android/scripts/check_terms_text.py (#440). */
class TermsTextTest {
    @Test
    fun versionAndShape() {
        assertEquals("3.0", TermsText.VERSION)
        assertEquals(TermsBlock.Title("Terms of Service"), TermsText.blocks.first())
        val sections = TermsText.blocks.filterIsInstance<TermsBlock.SectionTitle>().map { it.text }
        // "What Loore is for" comes before section 1, unnumbered.
        assertEquals("What Loore is for", sections.first())
        assertEquals("1. Who runs Loore", sections[1])
        assertTrue(TermsText.blocks.filterIsInstance<TermsBlock.Footnote>().single().text.contains("Terms version 3.0"))
        assertTrue(TermsText.ACCEPT_NOTE.contains("I Agree"))
        assertTrue(TermsText.ACCEPT_NOTE.contains("[Privacy Policy](https://loore.org/privacy)"))
    }

    @Test
    fun aBuildWithOlderTermsIsToldToUpdate() {
        val outdated = ApiError.Server(409, ServerErrorBody(error = "terms_version_mismatch"))
        assertTrue(TermsAcceptance.isOutdated(outdated))
        assertFalse(TermsAcceptance.isOutdated(ApiError.Server(500, ServerErrorBody(error = "boom"))))
        assertFalse(TermsAcceptance.isOutdated(ApiError.Server(409, ServerErrorBody(error = "conflict"))))
        assertTrue(TermsAcceptance.outdatedMessage(approved = true).contains("Update Loore"))
        // What this build can still do then stands below the message (A.250); without the export on the waiting list.
        assertTrue(TermsAcceptance.outdatedMessage(approved = true).endsWith("Until then you can still export your data, delete your account or sign out below."))
        assertTrue(TermsAcceptance.outdatedMessage(approved = false).endsWith("Until then you can still delete your account or sign out below."))
    }
}
