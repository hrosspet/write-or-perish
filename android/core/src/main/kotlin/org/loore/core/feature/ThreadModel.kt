package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.loore.core.model.ChildRow
import org.loore.core.model.NodeDetail
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest

/**
 * A thread page, read-only (the loading part of `ThreadModel.swift`): the
 * prefetched node or `GET /api/nodes/<id>`, its rows, and the page's error
 * texts. Writing, replies, pins, checklists and the AI parts come with the
 * full thread.
 */
class ThreadModel(
    val nodeId: Int,
    private val api: ApiClient,
    private val prefetch: NodePrefetch?,
    private val scope: CoroutineScope,
    private val viewerId: () -> Int?,
) {
    data class State(
        val loading: Boolean = true,
        val node: NodeDetail? = null,
        val rows: List<ChildRow> = emptyList(),
        val pageError: String? = null,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    private var job: Job? = null

    /** The first load; a node fetched before the page opened shows at once. */
    fun start() {
        if (_state.value.node != null || job?.isActive == true) return
        val handoff = prefetch?.take(nodeId)
        job = scope.launch {
            val node = when (handoff) {
                is NodePrefetch.Handoff.Arrived -> handoff.node
                is NodePrefetch.Handoff.InFlight -> try {
                    handoff.request.await()
                } catch (e: ApiError) {
                    fail(e)
                    return@launch
                } catch (e: IllegalStateException) {
                    null
                } catch (e: kotlinx.coroutines.CancellationException) {
                    null
                }
                null -> null
            }
            if (node != null) show(node) else load()
        }
    }

    /** The page appears again (back from another page): read the node again. */
    fun reload() {
        if (job?.isActive == true) return
        job = scope.launch { load() }
    }

    fun stop() {
        job?.cancel()
    }

    private suspend fun load() {
        try {
            show(fetch(api, nodeId))
        } catch (e: ApiError) {
            if (!e.isCancelled) fail(e)
        }
    }

    private fun show(node: NodeDetail) {
        _state.value = State(loading = false, node = node, rows = ChildRow.flatten(node.children, node.privacyLevel))
    }

    private fun fail(e: ApiError) {
        // Keep a page already shown (a failed reload); a first load says why.
        if (_state.value.node != null) return
        _state.update { it.copy(loading = false, pageError = pageError(e)) }
    }

    /** The owner of the focal node, as the iPhone tells it (an AI reply's owner asked for it). */
    val isOwner: Boolean
        get() {
            val node = _state.value.node ?: return false
            val me = viewerId() ?: return false
            return if (node.isLLM) node.parentUserId == me else node.user?.id == me
        }

    companion object {
        const val NOT_SHARED = "This entry isn't shared with you. It may be private, or it may have been deleted."
        const val FETCH_FAILED = "Error fetching node details."

        /** 404 or 403: not shared (#704); anything else: the fetch failed. */
        fun pageError(e: ApiError): String = if (e.status == 404 || e.status == 403) NOT_SHARED else FETCH_FAILED

        /** `GET /api/nodes/<id>`: the node with its whole reply tree, decoded at any depth. */
        suspend fun fetch(api: ApiClient, id: Int): NodeDetail {
            val path = ApiPath.node(id)
            val response = api.execute(ApiRequest("GET", path))
            return try {
                NodeDetail.parse(response.body)
            } catch (e: Exception) {
                throw ApiError.Decoding("$path: ${e.message}")
            }
        }

        /** Whether the thread is shared (its privacy is not private). */
        fun isShared(privacy: PrivacyLevel): Boolean = privacy != PrivacyLevel.PRIVATE
    }
}
