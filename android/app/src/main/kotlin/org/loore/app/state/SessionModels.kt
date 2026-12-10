package org.loore.app.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.launch
import org.loore.core.feature.LogModel
import org.loore.core.feature.NodePrefetch
import org.loore.core.feature.SignInModel
import org.loore.core.feature.ThreadModel
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.SseClient
import org.loore.core.state.AppState

/**
 * The screens' models for one sign-in session. They outlive configuration
 * changes (they belong to the process, not to an Activity) and end at
 * sign-out, so the next account starts with empty screens, as the iPhone's
 * screens start over.
 */
class SessionModels(val app: AppState) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    val signIn: SignInModel by lazy { SignInModel(app, scope) }

    /** The Log; reloads on `nodeCreated` and `logChanged`. */
    val log: LogModel by lazy {
        LogModel(app.api, scope).also { model ->
            scope.launch {
                merge(app.signals.nodeCreated.drop(1), app.signals.logChanged.drop(1)).collect { model.refresh() }
            }
        }
    }

    /** Opening a node without a loading page. */
    val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })

    /** Opens [id]'s thread once its node is in. */
    fun openThread(id: Int) = prefetch.openThread(id, app.router, app::open)

    private val threads = mutableMapOf<String, ThreadModel>()

    /** Server-sent events (a reply being written). */
    val sse = SseClient(app.api)

    /** The model of the thread page at [index] of [tab]'s stack: one per page, kept while the page is on the stack. */
    fun thread(tab: AppTab, index: Int, route: AppRoute.Thread): ThreadModel = threads.getOrPut("${tab.name}/$index/${route.id}") {
        ThreadModel(route.id, route.awaitLLM, app, prefetch, scope, sse)
    }

    /** Drops the models of pages no longer on any stack. */
    fun prune(paths: Map<AppTab, List<AppRoute>>) {
        val live = paths.flatMap { (tab, path) ->
            path.withIndex().mapNotNull { (i, route) -> (route as? AppRoute.Thread)?.let { "${tab.name}/$i/${it.id}" } }
        }.toSet()
        threads.keys.retainAll { key ->
            (key in live).also { kept -> if (!kept) threads[key]?.stop() }
        }
    }

    fun close() {
        prefetch.reset()
        scope.cancel()
    }
}
