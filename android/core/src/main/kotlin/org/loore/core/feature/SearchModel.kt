package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.loore.core.json.bool
import org.loore.core.json.double
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.model.AIUsage
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.time.Instant
import java.time.LocalDate

/** A result of `GET /api/search[/semantic]`: an entry, or a saved reference (`kind: external`). */
data class SearchResult(
    val rawId: Int,
    val kind: String? = null,
    val preview: String? = null,
    val snippet: String? = null,
    val nodeType: String? = null,
    val createdAt: Instant? = null,
    val username: String? = null,
    val childCount: Int = 0,
    val score: Double? = null,
    val source: String? = null,
    val authorHandle: String? = null,
    val title: String? = null,
) {
    val id: String get() = "${kind ?: "node"}-$rawId"
    val isReference: Boolean get() = kind == "external"

    /** `utils/references.js` labels. */
    val sourceLabel: String
        get() = mapOf("web_clip" to "Page", "twitter_bookmark" to "Tweet", "community_archive" to "Archive tweet",
            "read_pick" to "Archive tweet")[source ?: ""] ?: source ?: ""

    val authorLabel: String?
        get() = authorHandle?.takeIf { it.isNotEmpty() }?.let { if (source == "web_clip") it else "@$it" }

    companion object {
        fun from(o: JsonObject) = SearchResult(
            rawId = o.requireInt("id"),
            kind = o.string("kind"),
            preview = o.string("preview"),
            snippet = o.string("snippet"),
            nodeType = o.string("node_type"),
            createdAt = o.instant("created_at"),
            username = o.string("username"),
            childCount = o.int("child_count", 0),
            score = o.double("score"),
            source = o.string("source"),
            authorHandle = o.string("author_handle"),
            title = o.string("title"),
        )
    }
}

data class SearchResponse(val results: List<SearchResult>, val total: Int, val hasMore: Boolean) {
    companion object {
        fun from(o: JsonObject) = SearchResponse(o.list("results", SearchResult::from), o.int("total", 0), o.bool("has_more", false))
    }
}

/**
 * Search snippets arrive with `<mark>` around matches; the server escapes the
 * text itself. Keep the text, highlight the marked runs, decode the
 * entities, `<br>` as a newline, and drop any other tag (`SearchSnippet`).
 */
object SearchSnippet {
    data class Run(val text: String, val marked: Boolean)

    private val tag = Regex("""(<\s*/?\s*[A-Za-z][^>]*>)""")
    private val tagName = Regex("""^<\s*(/?)\s*([a-z0-9]+)""")

    fun runs(html: String): List<Run> {
        val runs = mutableListOf<Run>()
        var marked = false
        fun add(text: String) {
            if (text.isEmpty()) return
            val last = runs.lastOrNull()
            if (last != null && last.marked == marked) runs[runs.size - 1] = last.copy(text = last.text + text) else runs += Run(text, marked)
        }
        var at = 0
        for (m in tag.findAll(html)) {
            add(decodeEntities(html.substring(at, m.range.first)))
            val name = tagName.find(m.value.lowercase())
            when (name?.groupValues?.get(2)) {
                "mark" -> marked = name.groupValues[1] != "/"
                "br" -> add("\n")
            }
            at = m.range.last + 1
        }
        add(decodeEntities(html.substring(at)))
        return runs
    }

    fun decodeEntities(s: String): String = s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"")
        .replace("&#39;", "'").replace("&#x27;", "'").replace("&nbsp;", " ").replace("&amp;", "&")
}

/** Who may search how (#684): an account whose Default AI usage is None has no search by meaning. */
sealed interface SearchAccess {
    data object Semantic : SearchAccess
    data object KeywordOnly : SearchAccess
    data object NeedsAI : SearchAccess
    data class OneProvider(val provider: String) : SearchAccess

    companion object {
        const val TITLE = "Search needs AI"
        const val BODY = "Search needs AI to find things by meaning. Your Default AI usage is set to None, " +
            "so Loore keeps your entries away from AI. You can change it in Account settings."
        const val ONE_PROVIDER_CODE = "search_one_provider"
        const val ONE_PROVIDER_TITLE = "Search is off"

        fun oneProviderBody(provider: String): String {
            val own = mapOf("anthropic" to "Anthropic", "openai" to "OpenAI")[provider] ?: "your default model's provider"
            return "Search by meaning is off for this account, in the app and in the AI's search of your " +
                "archive. Search data would be computed by OpenAI, and you chose to keep your background work " +
                "with $own. You can change this under Background tasks in Account settings on loore.org."
        }

        /** No user loaded yet: search by meaning, which the server refuses if it must. */
        fun decide(accountAIUsage: AIUsage?, isAdmin: Boolean, keptToProvider: String? = null): SearchAccess = when {
            accountAIUsage != null && !accountAIUsage.allowsAI -> if (isAdmin) KeywordOnly else NeedsAI
            !keptToProvider.isNullOrEmpty() -> if (isAdmin) KeywordOnly else OneProvider(keptToProvider)
            else -> Semantic
        }

        /** The provider of the server's one-provider refusal (403 `search_one_provider`). */
        fun oneProviderRefusal(error: Throwable): String? {
            val api = error as? ApiError ?: return null
            if (api.code != ONE_PROVIDER_CODE) return null
            return (api.body?.extra?.get("provider") as? JsonPrimitive)?.takeIf { it.isString }?.content ?: "unknown"
        }

        /** The server's refusal (403 `ai_usage_none`): the setting changed elsewhere. */
        fun isRefusal(error: Throwable): Boolean = (error as? ApiError)?.code == "ai_usage_none"
    }
}

/**
 * The search sheet's model (port of `SearchView.swift`, the web's
 * `SearchModal`): a 300 ms debounce (every semantic search is billed), the
 * admins' Semantic / Keyword switch, a date range, keyword pages of 20.
 */
class SearchModel(private val app: AppState, private val scope: CoroutineScope, val external: Boolean, private val debounceMs: Long = 300) {
    data class State(
        val query: String = "",
        val chosenSemantic: Boolean = true,
        val from: LocalDate? = null,
        val to: LocalDate? = null,
        val showDates: Boolean = false,
        val results: List<SearchResult> = emptyList(),
        val total: Int = 0,
        val loading: Boolean = false,
        val loadingMore: Boolean = false,
        val hasSearched: Boolean = false,
        val page: Int = 1,
        val refused: Boolean = false,
        val refusedProvider: String? = null,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    private var job: Job? = null

    val access: SearchAccess
        get() {
            val user = app.user.value
            val decided = SearchAccess.decide(user?.defaultAIUsage, user?.isAdmin ?: false, user?.searchKeptToProvider)
            val refusedProvider = _state.value.refusedProvider
            return if (refusedProvider != null && decided != SearchAccess.NeedsAI) SearchAccess.OneProvider(refusedProvider) else decided
        }

    /** No search at all: the sheet says why. */
    val searchOff: Boolean get() = _state.value.refused || access == SearchAccess.NeedsAI || access is SearchAccess.OneProvider

    /** The admins' switch shows only where both kinds are allowed. */
    val showsKindSwitch: Boolean get() = app.user.value?.isAdmin == true && access == SearchAccess.Semantic

    val semantic: Boolean get() = _state.value.chosenSemantic && access == SearchAccess.Semantic

    fun setQuery(query: String) {
        _state.update { it.copy(query = query) }
        schedule()
    }

    fun toggleKind() {
        _state.update { it.copy(chosenSemantic = !it.chosenSemantic) }
        schedule()
    }

    fun toggleDates() = _state.update { it.copy(showDates = !it.showDates) }

    fun setDates(from: LocalDate?, to: LocalDate?) {
        _state.update { it.copy(from = from, to = to) }
        schedule()
    }

    private fun schedule() {
        job?.cancel()
        job = scope.launch {
            delay(debounceMs)
            search()
        }
    }

    private fun params(page: Int): List<Pair<String, String>> = buildList {
        val s = _state.value
        JsText.trim(s.query).takeIf { it.isNotEmpty() }?.let { add("q" to it) }
        s.from?.let { add("from" to it.toString()) }
        s.to?.let { add("to" to it.toString()) }
        add("per_page" to "20")
        add("page" to "$page")
        if (external) add("scope" to "external")
    }

    suspend fun search() {
        val s = _state.value
        if (JsText.trim(s.query).isEmpty() && s.from == null && s.to == null) {
            _state.update { it.copy(results = emptyList(), total = 0, hasSearched = false, page = 1) }
            return
        }
        _state.update { it.copy(loading = true, hasSearched = true, page = 1) }
        try {
            val answer = app.api.get(if (semantic) ApiPath.SEMANTIC_SEARCH else ApiPath.SEARCH, params(1), read = SearchResponse::from)
            _state.update { it.copy(results = answer.results, total = answer.total, loading = false) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiError) {
            if (e.isCancelled) return
            _state.update {
                it.copy(
                    loading = false, results = emptyList(), total = 0,
                    refused = it.refused || SearchAccess.isRefusal(e),
                    refusedProvider = SearchAccess.oneProviderRefusal(e) ?: it.refusedProvider,
                )
            }
        }
    }

    /** "Show more (x of y)": keyword search's next page. */
    fun loadMore() {
        val s = _state.value
        if (semantic || s.loadingMore) return
        _state.update { it.copy(loadingMore = true) }
        scope.launch {
            try {
                val answer = app.api.get(ApiPath.SEARCH, params(s.page + 1), read = SearchResponse::from)
                _state.update { it.copy(results = it.results + answer.results, total = answer.total, page = it.page + 1) }
            } catch (e: ApiError) {
                // The button stays to try again.
            } finally {
                _state.update { it.copy(loadingMore = false) }
            }
        }
    }
}
