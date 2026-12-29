package org.loore.core.nav

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import org.loore.core.net.LooseUrl
import org.loore.core.state.AppEnvironment

/** A page shown outside the app's screens: a public web page (Custom Tabs) or a signed-in web view. */
data class WebPresentation(val url: String, val kind: Kind, val title: String? = null) {
    enum class Kind {
        /** Custom Tabs, without the app's cookies. */
        BROWSER,
        /** A web view carrying the app's sign-in (Admin, Loore's voice, Connect X). */
        AUTHENTICATED,
        /** The system's handler: the mail app for `mailto:`, the phone's browser for a [AppRoute.BrowserPage]. */
        SYSTEM,
    }
}

/**
 * Tab selection and one back stack per tab (port of `Router.swift`). The
 * screens collect [selectedTab] and [paths]; system Back pops the current
 * tab's stack, and at the root of another tab selects Home (§3.1).
 */
class Router {
    private val _selectedTab = MutableStateFlow(AppTab.REFLECT)
    val selectedTab: StateFlow<AppTab> = _selectedTab.asStateFlow()

    private val _paths = MutableStateFlow<Map<AppTab, List<AppRoute>>>(emptyMap())
    val paths: StateFlow<Map<AppTab, List<AppRoute>>> = _paths.asStateFlow()

    /** A web page to show; the shell shows it and calls [webShown]. */
    val presentedWeb = MutableStateFlow<WebPresentation?>(null)

    /**
     * How many Voice pages were opened. "Voice Mode" pressed again on the same entry
     * leaves the stacks as they were, and is a new conversation all the same.
     */
    var voiceOpenings = 0
        private set

    /** The document the Artifacts tab's workspace shows. */
    val workspace = MutableStateFlow<WorkspaceDocument>(WorkspaceDocument.Profile)

    fun path(tab: AppTab): List<AppRoute> = _paths.value[tab] ?: emptyList()

    fun select(tab: AppTab) {
        _selectedTab.value = tab
    }

    fun setPath(tab: AppTab, path: List<AppRoute>) = _paths.update { it + (tab to path) }

    fun popToRoot(tab: AppTab = _selectedTab.value) = setPath(tab, emptyList())

    /** Pops the top screen of the current tab. */
    fun pop() {
        val tab = _selectedTab.value
        val path = path(tab)
        if (path.isNotEmpty()) setPath(tab, path.dropLast(1))
    }

    /**
     * System Back (§3.1): pops the current tab's stack; at the root of another
     * tab selects Home. Returns false at Home's root (the Activity closes).
     */
    fun back(): Boolean {
        val tab = _selectedTab.value
        if (path(tab).isNotEmpty()) {
            pop()
            return true
        }
        if (tab != AppTab.REFLECT) {
            _selectedTab.value = AppTab.REFLECT
            return true
        }
        return false
    }

    /** Pushes [route] on the current tab, whatever tab it would open in by itself. */
    fun push(route: AppRoute) = setPath(_selectedTab.value, path(_selectedTab.value) + route)

    /** The screen under the top of the current tab's stack, when it is a pushed one. */
    val previousRoute: AppRoute?
        get() = path(_selectedTab.value).let { if (it.size >= 2) it[it.size - 2] else null }

    /** Replaces the last [old] in the current tab's stack with [new] (a page dropping its `awaitLLM`). */
    fun replaceLast(old: AppRoute, new: AppRoute) {
        val tab = _selectedTab.value
        val path = path(tab)
        val i = path.lastIndexOf(old)
        if (i >= 0) setPath(tab, path.toMutableList().also { it[i] = new })
    }

    /** Replaces the top of the current tab's stack; on a tab root, pushes. */
    fun replaceTop(route: AppRoute) {
        val tab = _selectedTab.value
        val path = path(tab)
        setPath(tab, if (path.isEmpty()) listOf(route) else path.dropLast(1) + route)
    }

    fun webShown() {
        presentedWeb.value = null
    }

    fun reset() {
        _selectedTab.value = AppTab.REFLECT
        _paths.value = emptyMap()
        presentedWeb.value = null
        workspace.value = WorkspaceDocument.Profile
    }

    /**
     * Opens [route]: switches to its tab and pushes it, or presents it as a
     * web page. [commonsAvailable] hides the Commons tab without `share_v1_enabled`.
     */
    fun open(route: AppRoute, environment: AppEnvironment, commonsAvailable: Boolean) {
        when (route) {
            is AppRoute.WebPage -> {
                presentedWeb.value = WebPresentation(environment.frontendUrl(route.path), WebPresentation.Kind.BROWSER)
                return
            }
            is AppRoute.BrowserPage -> {
                presentedWeb.value = WebPresentation(route.url, WebPresentation.Kind.SYSTEM)
                return
            }
            is AppRoute.External -> {
                when (externalHandling(route.url)) {
                    ExternalHandling.BROWSER -> presentedWeb.value = WebPresentation(route.url, WebPresentation.Kind.BROWSER)
                    ExternalHandling.SYSTEM -> presentedWeb.value = WebPresentation(route.url, WebPresentation.Kind.SYSTEM)
                    ExternalHandling.IGNORE -> Unit
                }
                return
            }
            AppRoute.Admin -> {
                _selectedTab.value = AppTab.MORE
                presentedWeb.value = WebPresentation(environment.frontendUrl("/admin"), WebPresentation.Kind.AUTHENTICATED, "Admin")
                return
            }
            AppRoute.VoiceChoice -> {
                // Over the screen it was opened from: closing it returns there.
                presentedWeb.value =
                    WebPresentation(environment.frontendUrl("/account/voice"), WebPresentation.Kind.AUTHENTICATED, route.screenTitle)
                return
            }
            AppRoute.Waitlist -> return
            else -> Unit
        }
        if (route is AppRoute.Voice) voiceOpenings += 1
        val from = _selectedTab.value
        var tab = route.preferredTab ?: from
        if (tab == AppTab.COMMONS && !commonsAvailable) tab = AppTab.REFLECT
        _selectedTab.value = tab
        val document = route.workspaceDocument
        when {
            route.carriesItsThreadToReflect && tab != from -> setPath(tab, path(from) + route)
            document != null && tab == AppTab.ARTIFACTS -> {
                setPath(tab, emptyList())
                workspace.value = document
            }
            route.isTabRoot && route.preferredTab == tab -> setPath(tab, emptyList())
            else -> setPath(tab, path(tab) + route)
        }
    }

    enum class ExternalHandling { BROWSER, SYSTEM, IGNORE }

    companion object {
        /** How an outside link opens: http(s) with a host in the browser, `mailto:` by the system, the rest ignored. */
        fun externalHandling(url: String): ExternalHandling {
            val parsed = LooseUrl.parse(url)
            val scheme = parsed.scheme ?: url.substringBefore(':', "").lowercase()
            return when (scheme) {
                "http", "https" -> if (!parsed.host.isNullOrEmpty()) ExternalHandling.BROWSER else ExternalHandling.IGNORE
                "mailto" -> ExternalHandling.SYSTEM
                else -> ExternalHandling.IGNORE
            }
        }
    }
}
