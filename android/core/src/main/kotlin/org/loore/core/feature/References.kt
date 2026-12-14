package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.net.LooseUrl
import org.loore.core.state.AppState
import java.time.Instant

/** A saved reference (`ExternalItem`): a clipped page, a bookmarked tweet, a gleaning's pick. */
data class ExternalItem(
    val id: Int,
    val source: String = "",
    val authorHandle: String? = null,
    val authorName: String? = null,
    val title: String? = null,
    val preview: String = "",
    val url: String? = null,
    val postedAt: Instant? = null,
    val fetchedAt: Instant? = null,
    val readAt: Instant? = null,
    val feedback: String? = null,
    val surfacedCount: Int = 0,
    val lastSurfacedAt: Instant? = null,
    val content: String? = null,
    /** Its speech is stored (`has_tts`): it plays whatever the account's AI usage (Peter, 2026-12-14). */
    val hasTTS: Boolean = false,
) {
    /** `utils/references.js` labels: "Video" for a YouTube clip, else by source, else the raw source. */
    val sourceLabel: String
        get() {
            if (source == "web_clip" && url != null && isYouTube(url)) return "Video"
            return SOURCE_LABELS[source] ?: source
        }

    /** The card's tag: "Read · <source>" once read. */
    val tag: String get() = if (readAt != null) "Read · $sourceLabel" else sourceLabel

    val isTweet: Boolean get() = source in QuotedTweetSources

    /** "Shown by Loore N× · last …" or "Not yet shown by Loore in a conversation". */
    fun surfacedLine(date: (Instant?) -> String): String =
        if (surfacedCount > 0) "Shown by Loore $surfacedCount× · last ${date(lastSurfacedAt)}" else "Not yet shown by Loore in a conversation"

    companion object {
        val SOURCE_LABELS = mapOf(
            "web_clip" to "Page", "twitter_bookmark" to "Tweet", "twitter_like" to "Tweet", "community_archive" to "Archive tweet",
            "read_pick" to "Archive tweet", "news_pick" to "Article", "world_risk_pick" to "Item",
        )
        private val QuotedTweetSources = setOf("community_archive", "read_pick", "twitter_bookmark", "twitter_like")

        private fun isYouTube(url: String): Boolean {
            val host = LooseUrl.parse(url).host?.lowercase()?.removePrefix("www.")?.removePrefix("m.") ?: return false
            return host == "youtube.com" || host == "youtu.be"
        }

        fun from(o: JsonObject) = ExternalItem(
            id = o.requireInt("id"),
            source = o.string("source", ""),
            authorHandle = o.string("author_handle"),
            authorName = o.string("author_name"),
            title = o.string("title"),
            preview = o.string("preview", ""),
            url = o.string("url"),
            postedAt = o.instant("posted_at"),
            fetchedAt = o.instant("fetched_at"),
            readAt = o.instant("read_at"),
            feedback = o.string("feedback"),
            surfacedCount = o.int("surfaced_count", 0),
            lastSurfacedAt = o.instant("last_surfaced_at"),
            content = o.string("content"),
            hasTTS = o.bool("has_tts", false),
        )
    }
}

/**
 * References under More (port of `ReferencesView.swift`): saved references,
 * newest saved first, 20 a page; a card opens its page; the kebab opens the
 * source or deletes the reference.
 */
class ReferencesModel(private val app: AppState, private val scope: CoroutineScope) {
    data class State(
        val items: List<ExternalItem> = emptyList(),
        val loading: Boolean = true,
        val loadingMore: Boolean = false,
        val error: String? = null,
        val hasMore: Boolean = false,
        val page: Int = 0,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** `GET /api/external/items?sort=saved&page=N&per_page=20`. */
    suspend fun fetch(page: Int) {
        val first = page == 1
        _state.update { if (first) it.copy(loading = it.items.isEmpty()) else it.copy(loadingMore = true) }
        try {
            val (items, hasMore) = app.api.get(ApiPath.EXTERNAL_ITEMS, listOf("sort" to "saved", "page" to "$page", "per_page" to "20")) {
                it.list("items", ExternalItem::from) to it.bool("has_more", false)
            }
            _state.update { s ->
                // A card saved on top since (putOnTop) shifts the pages by one: what the list shows is left out.
                val shown = s.items.mapTo(HashSet()) { it.id }
                s.copy(
                    items = if (first) items else s.items + items.filterNot { it.id in shown },
                    hasMore = hasMore, page = page, error = null, loading = false, loadingMore = false,
                )
            }
        } catch (e: ApiError) {
            _state.update { it.copy(error = "Error loading references.", loading = false, loadingMore = false) }
        }
    }

    fun refresh() {
        scope.launch { fetch(1) }
    }

    /** A reference just saved: on top of the list, once. */
    fun putOnTop(item: ExternalItem) =
        _state.update { s -> s.copy(items = listOf(item) + s.items.filterNot { it.id == item.id }, loading = false) }

    /** A listed reference's newer copy (a save that filled in its text). */
    fun replace(item: ExternalItem) =
        _state.update { s -> s.copy(items = s.items.map { if (it.id == item.id) item else it }) }

    fun loadMore() {
        val s = _state.value
        if (!s.hasMore || s.loading || s.loadingMore) return
        scope.launch { fetch(s.page + 1) }
    }

    /** "Delete reference?": `DELETE /api/external/items/<id>`; the toast says what happened. */
    suspend fun delete(item: ExternalItem): String = try {
        app.api.send(ApiRequest("DELETE", ApiPath.externalItem(item.id)))
        _state.update { s -> s.copy(items = s.items.filterNot { it.id == item.id }) }
        app.signals.postReferencesChanged()
        "Reference deleted"
    } catch (e: ApiError) {
        e.userMessage("Error deleting reference.")
    }

    companion object {
        const val DELETE_TITLE = "Delete reference?"
        const val DELETE_BODY = "It leaves your saved references and search. The original stays where it is."
    }
}

/**
 * A reference's page (port of `ReferenceDetailView`'s requests): `GET
 * /api/external/items/<id>`, then the open is logged and an unread
 * reference marked read (`POST …/read {via:"open", node_id?}`); the read
 * toggle (`POST`/`DELETE …/read`); the verdict (`POST …/feedback`).
 */
class ReferenceModel(private val app: AppState, private val itemId: Int, private val fromNode: Int?, private val scope: CoroutineScope) {
    data class State(val item: ExternalItem? = null, val error: String? = null, val busy: Boolean = false)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    suspend fun load() {
        if (_state.value.item != null) return
        try {
            var item = app.api.get(ApiPath.externalItem(itemId), read = ExternalItem::from)
            // Opening the page is reading it (2026-10-14): once per open, before the card shows.
            val marked = try {
                app.api.post(ApiPath.externalItemRead(item.id), buildJsonObject {
                    put("via", "open")
                    fromNode?.let { put("node_id", it) }
                }) { it.instant("read_at") }
            } catch (e: ApiError) {
                null
            }
            if (marked != null) {
                item = item.copy(readAt = marked)
                app.signals.postReferencesChanged()
            }
            _state.update { it.copy(item = item, error = null) }
        } catch (e: ApiError) {
            _state.update { it.copy(error = if (e.isNotFound) "This reference does not exist or was deleted." else "Error loading reference.") }
        }
    }

    /** "Mark as read" / "Mark as unread". */
    fun toggleRead() {
        val item = _state.value.item ?: return
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                val path = ApiPath.externalItemRead(item.id)
                val readAt = if (item.readAt != null) {
                    app.api.delete(path) { it.instant("read_at") }
                } else {
                    app.api.post(path, buildJsonObject { put("via", "toggle") }) { it.instant("read_at") }
                }
                _state.update { s -> s.copy(item = s.item?.copy(readAt = readAt), busy = false) }
                app.signals.postReferencesChanged()
            } catch (e: ApiError) {
                _state.update { it.copy(busy = false) }
                app.toasts.show(e.userMessage("Could not save."), 4.0)
            }
        }
    }

    /** ⊕/⊖: `POST …/feedback {feedback: good|bad|null, node_id?}`; a lit glyph clears it. */
    fun setFeedback(value: String?) {
        val item = _state.value.item ?: return
        val next = if (item.feedback == value) null else value
        scope.launch {
            try {
                app.api.post(ApiPath.externalItemFeedback(item.id), buildJsonObject {
                    put("feedback", next)
                    fromNode?.let { put("node_id", it) }
                }) { it }
                _state.update { s -> s.copy(item = s.item?.copy(feedback = next)) }
            } catch (e: ApiError) {
                app.toasts.show(e.userMessage("Could not save your verdict."), 4.0)
            }
        }
    }
}
