package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.model.QuotesNotPublic
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat
import java.time.Instant

/** One share (`GET /api/share`). */
data class ShareItem(
    val id: Int,
    val content: String,
    val shareType: String,
    val status: String,
    val sourceNodeId: Int? = null,
    val publicNodeId: Int? = null,
    val permalink: String? = null,
    val createdAt: Instant? = null,
    val publishedAt: Instant? = null,
    val revokedAt: Instant? = null,
) {
    /** "published <date>", "revoked <date>", or the draft's date. */
    val dateLabel: String
        get() = when (status) {
            "published" -> "published ${LooreDateFormat.date(publishedAt)}"
            "revoked" -> "revoked ${LooreDateFormat.date(revokedAt)}"
            else -> LooreDateFormat.date(createdAt)
        }

    /** A published share's card opens its public thread. */
    val threadId: Int? get() = if (status == "published") publicNodeId else null

    companion object {
        fun from(o: JsonObject): ShareItem? {
            val id = o.int("id") ?: return null
            return ShareItem(
                id, o.string("content", ""), o.string("share_type", "other"), o.string("status", "draft"), o.int("source_node_id"),
                o.int("public_node_id"), o.string("permalink"), o.instant("created_at"), o.instant("published_at"), o.instant("revoked_at"),
            )
        }
    }
}

/**
 * Share (port of `ShareView`, the web's `SharePage`): drafts of writing to
 * give outward, grouped Drafts / Published / Revoked. Nothing is public until
 * "Publish to Loore" in the inline confirmation, and publishing can be
 * revoked. Calls are expected on one thread.
 */
class ShareModel(private val api: ApiClient) {
    data class State(val loading: Boolean = true, val shares: List<ShareItem> = emptyList(), val saving: Boolean = false)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    val groups: List<Pair<String, List<ShareItem>>>
        get() {
            val shares = _state.value.shares
            return listOf(
                // Drafts first: what was just saved is what the person came for (A.241).
                "Drafts" to shares.filter { it.status == "draft" },
                "Published" to shares.filter { it.status == "published" },
                "Revoked" to shares.filter { it.status == "revoked" },
            )
        }

    suspend fun fetch() {
        try {
            val shares = api.get(ApiPath.SHARE) { o -> o.objects("shares").mapNotNull(ShareItem::from) }
            _state.update { it.copy(shares = shares) }
        } catch (e: ApiError) {
            // The list stays.
        }
        _state.update { it.copy(loading = false) }
    }

    /** New (`POST /api/share`) when [id] is null, else `PATCH /api/share/<id>`. True when saved. */
    suspend fun save(id: Int?, content: String, type: String): Boolean {
        if (JsText.trim(content).isEmpty() || _state.value.saving) return false
        _state.update { it.copy(saving = true) }
        val body = buildJsonObject {
            put("content", content)
            put("share_type", type)
        }
        val saved = try {
            api.send(ApiRequest.json(if (id == null) "POST" else "PATCH", if (id == null) ApiPath.SHARE else ApiPath.shareItem(id), body))
            fetch()
            true
        } catch (e: ApiError) {
            false // Logged only on the web; the form stays open.
        }
        _state.update { it.copy(saving = false) }
        return saved
    }

    /** "Publish to Loore". A 409 `quotes_not_public` comes back for the dialog (the share stays a draft). */
    private val publishing = mutableSetOf<Int>()

    /** One publish per share at a time (review 3, finding 4); the model is kept for the session. */
    suspend fun publish(id: Int): QuotesNotPublic? {
        if (!publishing.add(id)) return null
        val refusal = try {
            api.send(ApiRequest("POST", ApiPath.sharePublish(id)))
            null
        } catch (e: ApiError) {
            QuotesNotPublic.from(e)
        } finally {
            publishing.remove(id)
        }
        fetch()
        return refusal
    }

    suspend fun revoke(id: Int) {
        try {
            api.send(ApiRequest("POST", ApiPath.shareRevoke(id)))
        } catch (e: ApiError) {
            // The list shows what is so.
        }
        fetch()
    }

    suspend fun delete(id: Int) {
        try {
            api.send(ApiRequest("DELETE", ApiPath.shareItem(id)))
        } catch (e: ApiError) {
            // The list shows what is so.
        }
        fetch()
    }

    companion object {
        val SHARE_TYPES = listOf("need", "offering", "insight", "exploration", "intention", "other")
    }
}

/** One public root of the Commons. */
data class CommonsItem(val id: Int, val username: String, val permalink: String?, val content: String, val createdAt: Instant?, val replyCount: Int) {
    val responsesLabel: String? get() = if (replyCount > 0) "$replyCount ${if (replyCount == 1) "response" else "responses"}" else null

    companion object {
        fun from(o: JsonObject): CommonsItem? {
            val id = o.int("id") ?: return null
            return CommonsItem(id, o.string("username", ""), o.string("permalink"), o.string("content", ""), o.instant("created_at"), o.int("reply_count") ?: 0)
        }
    }
}

/** The Commons feed (port of `CommonsModel`): `GET /api/commons/feed?page=N`, click to load more. */
class CommonsModel(private val api: ApiClient) {
    data class State(
        val items: List<CommonsItem> = emptyList(),
        val loading: Boolean = true,
        val loadingMore: Boolean = false,
        val error: String? = null,
        val hasMore: Boolean = false,
        val page: Int = 1,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    suspend fun fetch(page: Int) {
        val first = page == 1
        _state.update { if (first) it.copy(loading = it.items.isEmpty()) else it.copy(loadingMore = true) }
        try {
            val (items, hasMore) = api.get(ApiPath.COMMONS_FEED, listOf("page" to "$page")) { o ->
                o.objects("items").mapNotNull(CommonsItem::from) to o.bool("has_more", false)
            }
            _state.update { s -> s.copy(items = if (first) items else s.items + items, hasMore = hasMore, page = page, error = null) }
        } catch (e: ApiError) {
            _state.update { it.copy(error = "Error loading the commons.") }
        }
        _state.update { it.copy(loading = false, loadingMore = false) }
    }
}
