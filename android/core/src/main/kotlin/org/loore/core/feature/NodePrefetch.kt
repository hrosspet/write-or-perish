package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.loore.core.model.NodeDetail
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.nav.Router

/**
 * Opening a node without a loading page (port of `NodePrefetch.swift`,
 * #447/#448): the node is fetched while the current screen stays, with a
 * spinner over the tabs; its page opens when it arrives or after [maxWaitMs]
 * (then it waits for the same request). Opening another node cancels the
 * first fetch; nothing opens if the tab or its screens changed meanwhile;
 * the page takes the fetched node once if it is younger than [freshForMs].
 */
class NodePrefetch(
    private val scope: CoroutineScope,
    private val fetch: suspend (Int) -> NodeDetail,
    private val maxWaitMs: Long = 2_000,
    private val freshForMs: Long = 10_000,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    sealed interface Handoff {
        data class Arrived(val node: NodeDetail) : Handoff
        data class InFlight(val request: Deferred<NodeDetail>) : Handoff
    }

    private class Move(
        val generation: Int,
        val id: Int,
        val request: Deferred<NodeDetail>,
        val router: Router,
        val tab: AppTab,
        val path: List<AppRoute>,
        val open: () -> Unit,
    )

    private val fetched = mutableMapOf<Int, Pair<Handoff, Long>>()
    private var move: Move? = null
    private var timer: Job? = null
    private var generation = 0

    private val _isPending = MutableStateFlow(false)
    /** A node is loading while the current screen stays: the shell shows the spinner. */
    val isPending: StateFlow<Boolean> = _isPending.asStateFlow()

    fun open(id: Int, router: Router, open: () -> Unit) {
        val current = move
        // The same node again from the same screen (a double tap): the first request goes on.
        if (current != null && current.id == id && current.tab == router.selectedTab.value &&
            current.path == router.path(current.tab)
        ) {
            return
        }
        cancel()
        generation += 1
        val gen = generation
        val request = scope.async { fetch(id) }
        val tab = router.selectedTab.value
        move = Move(gen, id, request, router, tab, router.path(tab), open)
        _isPending.value = true
        timer = scope.launch {
            delay(maxWaitMs)
            finish(gen, Handoff.InFlight(request))
        }
        scope.launch {
            val handoff = try {
                Handoff.Arrived(request.await())
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException && !request.isCancelled) throw e
                Handoff.InFlight(request)
            }
            finish(gen, handoff)
        }
    }

    /** Opens the thread of [id] once its node is in. */
    fun openThread(id: Int, router: Router, openRoute: (AppRoute) -> Unit, awaitLLM: Int? = null) =
        open(id, router) { openRoute(AppRoute.Thread(id, awaitLLM)) }

    private fun finish(gen: Int, handoff: Handoff) {
        val m = move ?: return
        if (m.generation != gen) return
        move = null
        timer?.cancel()
        timer = null
        _isPending.value = false
        if (m.router.selectedTab.value != m.tab || m.router.path(m.tab) != m.path) {
            m.request.cancel()
            return
        }
        fetched[m.id] = handoff to clock()
        m.open()
    }

    fun cancel() {
        move?.request?.cancel()
        move = null
        timer?.cancel()
        timer = null
        _isPending.value = false
    }

    /** The node fetched for [id], once, while it is fresh. */
    fun take(id: Int): Handoff? {
        val (handoff, at) = fetched.remove(id) ?: return null
        return if (clock() - at < freshForMs) handoff else null
    }

    fun reset() {
        cancel()
        fetched.clear()
    }
}
