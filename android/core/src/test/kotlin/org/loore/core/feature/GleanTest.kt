package org.loore.core.feature

import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.GleanSourceRow
import org.loore.core.model.GleanSources
import org.loore.core.nav.AppRoute

/** Glean on a thread page (#435): who sees it, what it sends, and the gleaning's head. */
class GleanTest : StubbedAppTest() {
    private val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })
    private val path: List<AppRoute> get() = app.router.path(app.router.selectedTab.value)

    private fun entry(gleanThread: Boolean = true, extra: String = "") = """
        {"id":10,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
         "ai_usage":"chat","child_count":0,"children":[],"glean_thread":$gleanThread$extra,"ancestors":[]}
    """.trimIndent()

    private suspend fun loaded(json: String, glean: (org.loore.core.Seen) -> okhttp3.mockwebserver.MockResponse = { json(202, """{"llm_node_id":30,"prompt_node_id":29}""") }): ThreadModel {
        app.useForTesting(USER.copy(gleanEnabled = true, gleanAvailable = true))
        backend.stub { r ->
            when {
                r.call == "GET /api/nodes/10" -> json(200, json)
                r.path.startsWith("/api/read/") -> glean(r)
                r.path == "/api/nodes/10/feed-picks/read" -> json(200, """{"read_at":{"4":"2026-12-10T10:00:00Z"}}""")
                r.path == "/api/nodes/10/resolve-quotes" -> json(200, """{"quotes":{},"external_quotes":{"4":{"id":4,"content":"t","source":"read_pick"},"5":{"id":5,"content":"u","source":"read_pick","read_at":"2026-12-09T10:00:00Z"}}}""")
                else -> json(200, "{}")
            }
        }
        return ThreadModel(10, null, app, prefetch, scope).also { it.load() }
    }

    @Test
    fun theGleanButtonShowsOnAGleanCardThreadAndStartsAGleanThere() = test {
        val model = loaded(entry())
        assertTrue(model.readActions())
        assertEquals("Glean", model.readLabel)
        model.readModelPicked("gpt-6-luna")
        model.gleanHere()
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(30) })
        val sent = body("POST /api/read/from-node/10")
        assertEquals("gpt-6-luna", sent?.get("model")?.jsonPrimitive?.content)
        assertEquals("true", sent?.get("model_picked")?.jsonPrimitive?.content)
    }

    @Test
    fun aDefaultThePickerFilledInIsNotSent() = test {
        // Second review of PR 960: the server takes the default at the time of the
        // Glean, which follows the both-providers answer, also one given later.
        val model = loaded(entry())
        model.readModelSuggested("gpt-5.6-luna")
        assertNull(model.gleanRequestModel)
        model.readModelPicked("claude-haiku-5.5")
        assertEquals("claude-haiku-5.5", model.gleanRequestModel)
        model.readModelSuggested("gpt-5.6-luna")
        assertNull("the picker no longer shows the pick", model.gleanRequestModel)
        model.gleanHere()
        assertTrue(eventually { calls.contains("POST /api/read/from-node/10") })
        assertNull(body("POST /api/read/from-node/10")?.get("model"))
        assertNull(body("POST /api/read/from-node/10")?.get("model_picked"))
    }

    @Test
    fun outsideAGleanCardThreadTheMenuOffersItWithoutAModel() = test {
        val model = loaded(entry(gleanThread = false))
        assertFalse(model.readActions())
        assertTrue(model.offersGleanInMenu(owned = true, deleted = false, isSystemPrompt = false, aiUsage = org.loore.core.model.AIUsage.CHAT))
        assertFalse(model.offersGleanInMenu(owned = true, deleted = false, isSystemPrompt = false, aiUsage = org.loore.core.model.AIUsage.OFF))
        assertFalse(model.offersGleanInMenu(owned = false, deleted = false, isSystemPrompt = false, aiUsage = org.loore.core.model.AIUsage.CHAT))
        model.gleanFromMenu(10)
        assertTrue(eventually { calls.contains("POST /api/read/from-node/10") })
        assertNull(body("POST /api/read/from-node/10")?.get("model"))
    }

    /** Review 3, finding 4: a page opened again while a gleaning is starting does not start a second (paid) one. */
    @Test
    fun aGleanStartingIsNotStartedAgainFromThePageOpenedAgain() = test {
        val inFlight = LLMRequestsInFlight()
        app.useForTesting(USER.copy(gleanEnabled = true, gleanAvailable = true))
        backend.stub { r ->
            when {
                r.call == "GET /api/nodes/10" -> json(200, entry())
                r.path.startsWith("/api/read/") -> json(202, """{"llm_node_id":30,"prompt_node_id":29}""").setHeadersDelay(400, java.util.concurrent.TimeUnit.MILLISECONDS)
                else -> json(200, "{}")
            }
        }
        val first = ThreadModel(10, null, app, prefetch, scope, inFlight = inFlight).also { it.load() }
        first.gleanHere()
        assertTrue(eventually { "glean/10" in inFlight.keys.value })
        val again = ThreadModel(10, null, app, prefetch, scope, inFlight = inFlight).also { it.load() }
        again.gleanHere()
        assertTrue(eventually { "glean/10" !in inFlight.keys.value })
        assertEquals(1, calls.count { it == "POST /api/read/from-node/10" })
        assertTrue("ended: a later glean may start", inFlight.begin("glean/10"))
    }

    @Test
    fun aRefusedGleanSaysWhy() = test {
        val model = loaded(entry(), glean = { json(409, """{"error":"Glean is busy."}""") })
        model.gleanHere()
        assertTrue(eventually { app.toasts.toasts.value.lastOrNull()?.message == "Glean is busy." })
        assertFalse(model.readLoading.value)
    }

    @Test
    fun aNewsSourceGleansThroughItsOwnRoute() {
        assertEquals("/api/read/news/from-node/7", GleanSources.path(GleanSources.NEWS, 7))
        assertEquals("/api/read/world-risks/from-node/7", GleanSources.path(GleanSources.WORLD_RISKS, 7))
        assertEquals("/api/read/from-node/7", GleanSources.path(null, 7))
        assertEquals("Glean: News", GleanSources.label(listOf(GleanSourceRow("people"), GleanSourceRow("news")), "news"))
        assertEquals("Glean", GleanSources.label(listOf(GleanSourceRow("people")), "people"))
    }

    @Test
    fun theGleaningsHeadCountsItsPicksAndMarksThemRead() = test {
        val reply = """
            {"id":10,"content":"Two picks {quote_ext:4} {quote_ext:5}","node_type":"llm","llm_model":"m","llm_task_status":"completed",
             "user":{"id":99,"username":"m"},"parent_user_id":5,"privacy_level":"private","ai_usage":"chat","read_reply":true,
             "children":[],"ancestors":[{"id":9,"content":"e","node_type":"user","user_id":5}]}
        """.trimIndent()
        val model = loaded(reply)
        assertTrue(model.gleaningDone)
        assertEquals(listOf(4, 5), model.readPickIds)
        assertEquals("2 tweets from today, chosen for what you said.", model.gleaningsSubline)
        assertTrue(eventually { model.readPicksLoaded })
        assertEquals(1, model.readPicksUnread)
        assertEquals("1 of 2 unread", ThreadModel.readStateText(model.readPicksUnread, 2, true))
        model.markAllPicksRead()
        assertTrue(eventually { model.readPicksUnread == 0 })
        assertEquals("All read.", ThreadModel.readStateText(0, 2, true))
        assertNotNull(model.state.value.quotes.external[4]?.readAt)
    }

    @Test
    fun theEmptyDaysLine() {
        assertEquals("Loore read all 1,204 of today's tweets in the archive.", ThreadModel.emptyDayDetail(1204))
        assertEquals("The archive had no new tweets today.", ThreadModel.emptyDayDetail(0))
        assertNull(ThreadModel.gleaningsSubline(0))
        assertEquals("1 article from today, chosen for what you said.", ThreadModel.gleaningsSubline(1, "article"))
    }
}
