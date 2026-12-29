package org.loore.core.nav

import org.loore.core.state.AppEnvironment

/**
 * The tabs' stacks as the Activity's saved state keeps them (§3.1): after
 * Android ends the process in the background, the person comes back to the
 * screens they left, and each screen loads its data again. Kept: the selected
 * tab, each tab's stack as web paths, the Artifacts document, and the account
 * they belong to (another account, or none, gets Home).
 *
 * Not kept: Voice and a call (opening them would start listening), Glean screens (opening
 * one starts a request that costs money), the confirm pages (their tokens stay
 * out of saved state and are not posted a second time), and web pages, which
 * are not screens of a stack.
 */
data class RouterSnapshot(
    val userId: Int,
    val tab: AppTab,
    val paths: Map<AppTab, List<String>>,
    val workspace: String?,
) {
    /** Lines for a `Bundle`'s string list: `user`, `tab`, `workspace`, then one line per screen. */
    fun encode(): ArrayList<String> {
        val lines = arrayListOf("user=$userId", "tab=${tab.name}")
        workspace?.let { lines += "workspace=$it" }
        for ((t, list) in paths) for (path in list) lines += "${t.name}=$path"
        return lines
    }

    companion object {
        fun decode(lines: List<String>?): RouterSnapshot? {
            if (lines.isNullOrEmpty()) return null
            var user: Int? = null
            var tab: AppTab? = null
            var workspace: String? = null
            val paths = linkedMapOf<AppTab, MutableList<String>>()
            for (line in lines) {
                val key = line.substringBefore('=', "")
                val value = line.substringAfter('=', "")
                when (key) {
                    "user" -> user = value.toIntOrNull()
                    "tab" -> tab = AppTab.entries.firstOrNull { it.name == value }
                    "workspace" -> workspace = value
                    else -> AppTab.entries.firstOrNull { it.name == key }?.let { t ->
                        if (value.startsWith("/")) paths.getOrPut(t) { mutableListOf() } += value
                    }
                }
            }
            return RouterSnapshot(user ?: return null, tab ?: return null, paths, workspace)
        }

        /** The path a screen is saved as, or null when it is not brought back. */
        fun restorablePath(route: AppRoute): String? = when (route) {
            is AppRoute.Voice, is AppRoute.Call, is AppRoute.ConfirmEmail, is AppRoute.ConfirmAccountDeletion,
            is AppRoute.WebPage, is AppRoute.BrowserPage, is AppRoute.External, AppRoute.Admin, AppRoute.VoiceChoice,
            AppRoute.Waitlist, AppRoute.Home -> null
            is AppRoute.TextMode -> if (route.glean) null else "/textmode"
            is AppRoute.Thread -> "/node/${route.id}" + (route.awaitLLM?.let { "?awaitLlm=$it" } ?: "")
            is AppRoute.Account -> "/account" + (route.anchor?.let { "#$it" } ?: "")
            is AppRoute.ImportData -> "/import" + (route.anchor?.let { "#$it" } ?: "")
            else -> route.webPath
        }

        private fun workspacePath(document: WorkspaceDocument): String = when (document) {
            WorkspaceDocument.Profile -> "/profile"
            WorkspaceDocument.Todo -> "/todo"
            is WorkspaceDocument.Artifact -> "/artifacts/${document.kind}"
            WorkspaceDocument.Create -> "/artifacts?create=1"
        }

        internal fun of(router: Router, userId: Int) = RouterSnapshot(
            userId = userId,
            tab = router.selectedTab.value,
            paths = router.paths.value.mapValues { (_, list) -> list.mapNotNull(::restorablePath) }
                .filterValues { it.isNotEmpty() },
            workspace = workspacePath(router.workspace.value),
        )

        internal fun routes(paths: List<String>, environment: AppEnvironment): List<AppRoute> =
            paths.mapNotNull { AppRoute.parse(it, environment) }.filter { restorablePath(it) != null }

        internal fun document(path: String?, environment: AppEnvironment): WorkspaceDocument? =
            path?.let { AppRoute.parse(it, environment)?.workspaceDocument }
    }
}

/** What the Activity saves for [userId]: see [RouterSnapshot]. */
fun Router.snapshot(userId: Int): RouterSnapshot = RouterSnapshot.of(this, userId)

/** Brings saved stacks back. [commonsAvailable] false: the Commons tab and its stack are not restored. */
fun Router.restore(snapshot: RouterSnapshot, environment: AppEnvironment, commonsAvailable: Boolean) {
    for ((tab, paths) in snapshot.paths) {
        if (tab == AppTab.COMMONS && !commonsAvailable) continue
        val routes = RouterSnapshot.routes(paths, environment)
        if (routes.isNotEmpty()) setPath(tab, routes)
    }
    RouterSnapshot.document(snapshot.workspace, environment)?.let { workspace.value = it }
    select(if (snapshot.tab == AppTab.COMMONS && !commonsAvailable) AppTab.REFLECT else snapshot.tab)
}
