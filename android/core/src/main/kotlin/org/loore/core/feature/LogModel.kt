package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.LogCard
import org.loore.core.model.LogPage
import org.loore.core.model.NodeDeleteResponse
import org.loore.core.model.ThreadNameResponse
import org.loore.core.text.JsText
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath

/**
 * The Log's list (port of `LogView.swift`'s logic; web `Log.js`): the user's
 * thread roots, newest first, `GET /api/log?per_page=20[&cursor=]`; the next
 * page loads when the last card appears; ids already shown are dropped.
 */
class LogModel(private val api: ApiClient, private val scope: CoroutineScope) {
    data class State(
        val cards: List<LogCard> = emptyList(),
        val loading: Boolean = true,
        val loadingMore: Boolean = false,
        /** Pull to refresh is under way. */
        val refreshing: Boolean = false,
        val error: String? = null,
        val loadMoreError: Boolean = false,
        val hasMore: Boolean = false,
        val nextCursor: String? = null,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** Raised by every first-page load, so a later page from before it is not appended. */
    private var generation = 0

    /** The first load, when the screen appears. */
    fun appear() {
        if (_state.value.loading) scope.launch { fetch(first = true) }
    }

    /** Pull to refresh; also a new node or a changed log (`nodeCreated`, `logChanged`). */
    fun refresh(pulled: Boolean = false) {
        if (pulled) _state.update { it.copy(refreshing = true) }
        scope.launch { fetch(first = true) }
    }

    /** The card [id] appeared: the next page loads when it is the last one. */
    fun cardAppeared(id: Int) {
        val s = _state.value
        if (id != s.cards.lastOrNull()?.id) return
        if (!s.hasMore || s.loading || s.loadingMore || s.loadMoreError) return
        scope.launch { fetch(first = false) }
    }

    /** "Retry" after "Couldn't load more entries.", and "Load more...". */
    fun loadMore() {
        if (_state.value.loadingMore) return
        scope.launch { fetch(first = false) }
    }

    suspend fun fetch(first: Boolean) {
        val gen = if (first) ++generation else generation
        _state.update {
            if (first) it.copy(loading = it.cards.isEmpty(), loadMoreError = false)
            else it.copy(loadingMore = true, loadMoreError = false)
        }
        val query = buildList {
            add("per_page" to "20")
            if (!first) _state.value.nextCursor?.let { add("cursor" to it) }
        }
        try {
            val page = api.get(ApiPath.LOG, query, read = LogPage::from)
            if (gen != generation) return
            _state.update { s ->
                val held = if (first) mutableSetOf() else s.cards.map { it.id }.toMutableSet()
                val fresh = page.nodes.filter { held.add(it.id) }
                s.copy(
                    cards = if (first) fresh else s.cards + fresh,
                    hasMore = page.hasMore,
                    nextCursor = page.nextCursor,
                    error = null,
                    loading = false,
                    loadingMore = false,
                    refreshing = if (first) false else s.refreshing,
                )
            }
        } catch (e: ApiError) {
            if (e.isCancelled) return
            _state.update { s ->
                when {
                    first && s.cards.isEmpty() -> s.copy(error = "Error loading log.", loading = false, refreshing = false)
                    !first -> s.copy(loadMoreError = true, loadingMore = false)
                    else -> s.copy(loading = false, refreshing = false)
                }
            }
        }
    }

    /** Takes a renamed thread's name into its cards. */
    fun renamed(threadRootId: Int, name: String?) = _state.update { s ->
        s.copy(cards = s.cards.map { if (it.threadRootId == threadRootId) it.copy(threadName = name) else it })
    }

    /** Drops a deleted thread's cards (and pinned cards deleted with it). */
    fun deleted(threadRootId: Int, pinnedIds: Collection<Int>) = _state.update { s ->
        val gone = pinnedIds.toSet()
        s.copy(cards = s.cards.filterNot { it.threadRootId == threadRootId || it.id in gone || it.threadRootId in gone })
    }

    /**
     * "Rename thread": `PUT /api/nodes/<root>/thread-name` (at most 120
     * characters; empty clears it). Null when saved, else the toast.
     */
    suspend fun renameThread(threadRootId: Int, name: String): String? = try {
        val answer = api.put(ApiPath.threadName(threadRootId), buildJsonObject { put("thread_name", JsText.prefix(name, MAX_THREAD_NAME)) },
            ThreadNameResponse::from)
        renamed(threadRootId, answer.threadName?.takeIf { it.isNotEmpty() })
        null
    } catch (e: ApiError) {
        e.userMessage("Error renaming thread.")
    }

    /**
     * "Delete the whole thread?": `DELETE /api/nodes/<root>?delete_descendants=true`. Returns the toast.
     * [isThread] false: a reply pinned in somebody else's thread.
     */
    suspend fun deleteThread(threadRootId: Int, isThread: Boolean = true): String = try {
        val answer = api.delete(ApiPath.node(threadRootId), listOf("delete_descendants" to "true"), NodeDeleteResponse::from)
        deleted(threadRootId, answer.deletedPinnedIds)
        if (isThread) DeleteWords.THREAD_DELETED else DeleteWords.note(1, promptDeleted = false)
    } catch (e: ApiError) {
        e.userMessage(DeleteWords.FAILED)
    }

    companion object {
        const val MAX_THREAD_NAME = 120
    }
}
