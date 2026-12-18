package org.loore.core.feature

import kotlinx.coroutines.delay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.LogCard
import org.loore.core.net.ApiError
import java.time.LocalDate

/** Port of `SearchAccessTests` (#684) and `SearchSnippetTests`. */
class SearchAccessTest {
    private fun refusal(body: String, status: Int = 403) = ApiError.from(status, "application/json", body)

    @Test
    fun anAccountSetToNoneHasNoSearch() {
        assertEquals(SearchAccess.NeedsAI, SearchAccess.decide(AIUsage.OFF, isAdmin = false))
        assertEquals(SearchAccess.NeedsAI, SearchAccess.decide(AIUsage("odd"), isAdmin = false))
    }

    @Test
    fun anAdminSetToNoneKeepsKeywordSearch() {
        assertEquals(SearchAccess.KeywordOnly, SearchAccess.decide(AIUsage.OFF, isAdmin = true))
    }

    @Test
    fun chatAndTrainAccountsSearchByMeaning() {
        assertEquals(SearchAccess.Semantic, SearchAccess.decide(AIUsage.CHAT, isAdmin = false))
        assertEquals(SearchAccess.Semantic, SearchAccess.decide(AIUsage.TRAIN, isAdmin = false))
        assertEquals(SearchAccess.Semantic, SearchAccess.decide(AIUsage.CHAT, isAdmin = true))
        assertEquals(SearchAccess.Semantic, SearchAccess.decide(null, isAdmin = false))
    }

    @Test
    fun theServersRefusalClosesSearch() {
        assertTrue(SearchAccess.isRefusal(refusal("""{"error":"x","code":"ai_usage_none","scope":"account"}""")))
        assertFalse(SearchAccess.isRefusal(refusal("""{"error":"Provide a query (q)."}""", 400)))
        assertFalse(SearchAccess.isRefusal(refusal("""{"error":"Embedding the query failed."}""", 502)))
        assertFalse(SearchAccess.isRefusal(ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline")))
        assertFalse(SearchAccess.isRefusal(IllegalStateException("x")))
    }

    @Test
    fun copyMatchesTheWeb() {
        assertEquals("Search needs AI", SearchAccess.TITLE)
        assertEquals(
            "Search needs AI to find things by meaning. Your Default AI usage is set to None, so Loore " +
                "keeps your entries away from AI. You can change it in Account settings.",
            SearchAccess.BODY,
        )
    }

    @Test
    fun anAccountThatKeepsToAnthropicHasNoSearch() {
        assertEquals(SearchAccess.OneProvider("anthropic"), SearchAccess.decide(AIUsage.CHAT, false, "anthropic"))
        assertEquals(SearchAccess.KeywordOnly, SearchAccess.decide(AIUsage.CHAT, true, "anthropic"))
        assertEquals(SearchAccess.NeedsAI, SearchAccess.decide(AIUsage.OFF, false, "anthropic"))
        assertEquals(SearchAccess.Semantic, SearchAccess.decide(AIUsage.CHAT, false, null))
        assertEquals(SearchAccess.Semantic, SearchAccess.decide(AIUsage.CHAT, false, ""))
    }

    @Test
    fun theServersOneProviderRefusalNamesTheProvider() {
        assertEquals("anthropic", SearchAccess.oneProviderRefusal(refusal("""{"error":"x","code":"search_one_provider","provider":"anthropic"}""")))
        assertEquals("unknown", SearchAccess.oneProviderRefusal(refusal("""{"error":"x","code":"search_one_provider"}""")))
        assertNull(SearchAccess.oneProviderRefusal(refusal("""{"error":"x","code":"ai_usage_none","scope":"account"}""")))
    }

    @Test
    fun markRunsAreHighlightedAndOtherTagsDropped() {
        assertEquals(
            listOf(
                SearchSnippet.Run("the ", false), SearchSnippet.Run("river", true),
                SearchSnippet.Run(" bends slowly & wide", false),
            ),
            SearchSnippet.runs("the <mark>river</mark> bends <b>slowly</b> &amp; wide"),
        )
        assertEquals(listOf(SearchSnippet.Run("a < b", false)), SearchSnippet.runs("a < b"))
        assertEquals(listOf(SearchSnippet.Run("one\ntwo", false)), SearchSnippet.runs("one<br>two"))
    }

    @Test
    fun searchResultsDecodeNodesAndReferences() {
        val answer = SearchResponse.from(LooreJson.parseObject("""
            {"results":[{"id":1,"preview":"p","node_type":"user","child_count":2,"score":0.83},
                        {"kind":"external","id":4,"source":"web_clip","author_handle":"Ann","title":"T"}],
             "total":2,"mode":"semantic"}
        """.trimIndent()))
        assertEquals(listOf("node-1", "external-4"), answer.results.map { it.id })
        assertEquals("Page", answer.results[1].sourceLabel)
        assertEquals("Ann", answer.results[1].authorLabel)
    }
}

/** The search sheet's requests: one per pause in typing, with the same words and dates as the web. */
class SearchModelTest : StubbedAppTest() {
    @Test
    fun typingSearchesOnceAfterThePause() = test {
        backend.stub { json(200, """{"results":[{"id":3,"preview":"river"}],"total":1}""") }
        val model = SearchModel(app, scope, external = false, debounceMs = 100)
        model.setQuery("ri")
        model.setQuery("river ")
        assertTrue(eventually { model.state.value.results.isNotEmpty() })
        assertEquals(listOf("GET /api/search/semantic"), calls)
        assertEquals("q=river&per_page=20&page=1", backend.seen.single().query)
    }

    @Test
    fun keywordPagesAndDatesForAnAdmin() = test {
        app.useForTesting(USER.copy(isAdmin = true))
        backend.stub { r ->
            if (r.query?.contains("&page=2&") == true) json(200, """{"results":[{"id":4}],"total":2}""")
            else json(200, """{"results":[{"id":3}],"total":2}""")
        }
        val model = SearchModel(app, scope, external = true, debounceMs = 50)
        assertTrue(model.showsKindSwitch)
        model.toggleKind()
        model.setDates(LocalDate.of(2026, 1, 2), null)
        model.setQuery("x")
        assertTrue(eventually { model.state.value.results.size == 1 })
        assertEquals("GET /api/search", calls.last())
        assertEquals("q=x&from=2026-01-02&per_page=20&page=1&scope=external", backend.seen.last().query)
        model.loadMore()
        assertTrue(eventually { model.state.value.results.size == 2 })
    }

    @Test
    fun aRefusalClosesSearch() = test {
        backend.stub { json(403, """{"error":"x","code":"ai_usage_none","scope":"account"}""") }
        val model = SearchModel(app, scope, external = false, debounceMs = 10)
        model.setQuery("x")
        assertTrue(eventually { model.searchOff })
    }

    @Test
    fun anAccountSetToNoneSendsNothing() = test {
        app.useForTesting(USER.copy(defaultAIUsage = AIUsage.OFF))
        val model = SearchModel(app, scope, external = false, debounceMs = 10)
        assertTrue(model.searchOff)
        assertEquals(SearchAccess.NeedsAI, model.access)
    }
}

/** The Log's menu: Rename thread and Delete thread (`LogView.swift`). */
class LogMenuTest : StubbedAppTest() {
    private fun cards(model: LogModel) = model.state.value.cards

    private suspend fun loaded(): LogModel {
        backend.stub { r ->
            when (r.call) {
                "GET /api/log" -> json(200, """{"nodes":[{"id":1,"preview":"a"},{"id":2,"preview":"b"}],"has_more":false}""")
                "PUT /api/nodes/1/thread-name" -> json(200, """{"thread_name":"Named"}""")
                "DELETE /api/nodes/2" -> json(200, """{"scheduled":3,"deleted_pinned_ids":[]}""")
                else -> json(200, "{}")
            }
        }
        return LogModel(app.api, scope).also { it.fetch(first = true) }
    }

    @Test
    fun renamingAThreadSendsItsNameAndShowsIt() = test {
        val model = loaded()
        assertNull(model.renameThread(1, "Named"))
        assertEquals("Named", body("PUT /api/nodes/1/thread-name")?.get("thread_name")?.let { (it as kotlinx.serialization.json.JsonPrimitive).content })
        assertEquals("Named", cards(model).first { it.id == 1 }.threadName)
    }

    @Test
    fun deletingAThreadRemovesItsCardAndSaysHowMany() = test {
        val model = loaded()
        assertEquals("Deleted 3 nodes", model.deleteThread(2))
        assertEquals("delete_descendants=true", backend.seen.last().query)
        assertEquals(listOf(1), cards(model).map(LogCard::id))
    }

    @Test
    fun aFailedRenameSaysWhy() = test {
        val model = loaded()
        backend.stub { json(500, "{}") }
        assertEquals("Error renaming thread.", model.renameThread(1, "x"))
        delay(1)
    }
}
