package org.loore.core.nav

import org.loore.core.net.LooseUrl
import org.loore.core.state.AppEnvironment

/** The app's tabs: the web NavBar as a bottom bar. No badges or counts (`AppTab`). */
enum class AppTab(val title: String) {
    /** "Home", not "Reflect" (#436): the home screen has a Reflect card of its own. */
    REFLECT("Home"),
    ARTIFACTS("Artifacts"),
    LOG("Log"),
    COMMONS("Commons"),
    MORE("More"),
}

/**
 * Every in-app destination, parsed from the web's paths so links in markdown,
 * notifications and changelog entries open native screens (port of
 * `AppRoute.swift`).
 */
sealed interface AppRoute {
    data object Home : AppRoute
    data class Voice(val parentId: Int? = null, val resumeLLMId: Int? = null, val glean: Boolean = false) : AppRoute
    /** A live call (`docs/LIVE-CALL.md`): [nodeId] is the thread it goes on in, null for a new one. */
    data class Call(val nodeId: Int? = null) : AppRoute
    data class TextMode(val glean: Boolean = false) : AppRoute
    data object Log : AppRoute
    data class Thread(val id: Int, val awaitLLM: Int? = null) : AppRoute
    /** One errand's page (A.240). */
    data class Errand(val id: Int) : AppRoute
    data object Profile : AppRoute
    data object Todo : AppRoute
    /** null = the web's default kind (`memory`). */
    data class Artifacts(val kind: String? = null) : AppRoute
    data object NewArtifact : AppRoute
    /** [anchor] is the web hash: sources, x-bookmarks or clipper open "Add from other sources" (#870). */
    data class References(val anchor: String? = null) : AppRoute
    data class Reference(val id: Int, val fromNode: Int? = null) : AppRoute
    data object Prompts : AppRoute
    data class Prompt(val key: String) : AppRoute
    /** [anchor] is the web hash: email, x, model, references, ai-usage, craft. */
    data class Account(val anchor: String? = null) : AppRoute
    data class ImportData(val anchor: String? = null) : AppRoute
    data object Share : AppRoute
    data object Commons : AppRoute
    data object Admin : AppRoute
    data object Welcome : AppRoute
    data class ConfirmEmail(val token: String?) : AppRoute
    data class ConfirmAccountDeletion(val token: String?) : AppRoute
    data object Waitlist : AppRoute
    /** "Loore's voice" (`/account/voice`): a web page with the app's sign-in, like Admin. */
    data object VoiceChoice : AppRoute
    /**
     * Marketing and public pages shown as web pages (`/@user`, `/vision`, …).
     * [path] may end in the web hash of a part of the page.
     */
    data class WebPage(val path: String) : AppRoute
    /** A public page of Loore that opens in the phone's own browser, never over the app (`/pricing`). */
    data class BrowserPage(val url: String) : AppRoute
    /** A link to another site (or another scheme). */
    data class External(val url: String) : AppRoute

    /** The tab a route belongs to when opened from outside a stack; null keeps the current tab. */
    val preferredTab: AppTab?
        get() = when (this) {
            Home, is Voice, is Call, is TextMode, Welcome, Share -> AppTab.REFLECT
            Profile, Todo, is Artifacts, NewArtifact -> AppTab.ARTIFACTS
            Log -> AppTab.LOG
            Commons -> AppTab.COMMONS
            is Account, is ImportData, is References, is Reference, Prompts, is Prompt, Admin, is ConfirmEmail,
            is ConfirmAccountDeletion -> AppTab.MORE
            is Thread, is Errand, Waitlist, VoiceChoice, is WebPage, is BrowserPage, is External -> null
        }

    /** Opens outside the app: the sheet or screen the link was tapped in stays as it is (the changelog). */
    val opensOutside: Boolean
        get() = this is BrowserPage || this is External

    /** Voice on a thread opened from another tab: Home takes over that tab's screens, so Back returns to the thread. */
    val carriesItsThreadToReflect: Boolean
        get() = this is Voice && (parentId != null || resumeLLMId != null)

    /** A tab's root screen: opening it pops that tab to its root. */
    val isTabRoot: Boolean
        get() = this == Home || this == Profile || this == Todo || this is Artifacts || this == NewArtifact ||
            this == Log || this == Commons

    /** The Artifacts workspace document a Profile/Todo/artifact route selects. */
    val workspaceDocument: WorkspaceDocument?
        get() = when (this) {
            Profile -> WorkspaceDocument.Profile
            Todo -> WorkspaceDocument.Todo
            is Artifacts -> WorkspaceDocument.Artifact(kind ?: "memory")
            NewArtifact -> WorkspaceDocument.Create
            else -> null
        }

    /** Title the screen shows (the web's page titles). */
    val screenTitle: String
        get() = when (this) {
            Home -> "Home"
            is Voice -> "Voice"
            is Call -> "Call"
            is TextMode -> "Text"
            Log -> "Log"
            is Thread -> "Thread"
            is Errand -> "Errand"
            Profile -> "Profile"
            Todo -> "Todo"
            is Artifacts -> "Artifacts"
            NewArtifact -> "New artifact"
            is References -> "References"
            is Reference -> "Reference"
            Prompts -> "Prompts"
            is Prompt -> "Prompt"
            is Account -> "Account"
            is ImportData -> "Import"
            Share -> "Share"
            Commons -> "Commons"
            Admin -> "Admin"
            Welcome -> "Welcome"
            is ConfirmEmail -> "Confirm email"
            is ConfirmAccountDeletion -> "Delete account"
            Waitlist -> "Waitlist"
            VoiceChoice -> org.loore.core.model.VoiceChoice.TITLE
            is WebPage, is BrowserPage -> "Loore"
            is External -> "Link"
        }

    /** The web page for a screen the app does not have yet. */
    val webPath: String?
        get() = when (this) {
            Home -> "/"
            is Voice -> "/voice"
            is Call -> nodeId?.let { "/call?node=$it" } ?: "/call"
            is TextMode -> "/textmode"
            Log -> "/log"
            is Thread -> "/node/$id"
            is Errand -> "/errands/$id"
            Profile -> "/profile"
            Todo -> "/todo"
            is Artifacts -> kind?.let { "/artifacts/$it" } ?: "/artifacts"
            NewArtifact -> "/artifacts?create=1"
            is References -> "/references"
            is Reference -> "/references/$id"
            Prompts -> "/prompts"
            is Prompt -> "/prompts/$key"
            is Account -> "/account"
            is ImportData -> "/import"
            Share -> "/share"
            Commons -> "/commons"
            Welcome -> "/welcome"
            VoiceChoice -> "/account/voice"
            else -> null
        }

    companion object {
        /**
         * Parses a link: absolute http(s) URLs on Loore's own hosts and
         * relative paths become in-app routes; other URLs become [External].
         * Mirrors `utils/nodeLinks.js`.
         */
        fun parse(link: String, environment: AppEnvironment): AppRoute? {
            val trimmed = link.trim()
            if (trimmed.isEmpty()) return null
            if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
                return route(LooseUrl.parse(trimmed), environment.frontendUrl(trimmed))
            }
            val url = LooseUrl.parse(trimmed)
            val scheme = url.scheme ?: return schemeOnly(trimmed)
            if ((scheme == "http" || scheme == "https") && url.host != null && url.host in environment.ownHosts) {
                return route(url, trimmed)
            }
            return External(trimmed)
        }

        /** `mailto:` and other links without `//`. */
        private fun schemeOnly(link: String): AppRoute? {
            val colon = link.indexOf(':')
            if (colon <= 0) return null
            val scheme = link.substring(0, colon)
            if (!scheme.all { it.isLetterOrDigit() || it in "+-." }) return null
            return External(link)
        }

        /** `(username, slug)` of a public permalink path `/@username/slug`. */
        fun permalink(path: String): Pair<String, String>? {
            val parts = path.substringBefore('?').substringBefore('#').split('/').filter { it.isNotEmpty() }
            if (parts.size != 2 || !parts[0].startsWith("@") || parts[0].length <= 1 || parts[1].isEmpty()) return null
            return parts[0].drop(1) to parts[1]
        }

        /** The node id of a thread link, if [link] is one. */
        fun nodeId(link: String, environment: AppEnvironment): Int? = (parse(link, environment) as? Thread)?.id

        /** [address]: the link's full web address, for a page the phone's browser opens. */
        private fun route(url: LooseUrl, address: String): AppRoute {
            val parts = url.path.split('/').filter { it.isNotEmpty() }.map { LooseUrl.percentDecode(it) ?: it }
            fun query(key: String) = url.queryItem(key)
            fun int(key: String) = query(key)?.toIntOrNull()
            val anchor = url.fragment?.takeIf { it.isNotEmpty() }
            val first = parts.firstOrNull() ?: return Home
            if (first.startsWith("@")) return if (first.length > 1) WebPage(url.path) else Home
            return when {
                first == "node" && parts.size == 2 -> parts[1].toIntOrNull()?.let { Thread(it, int("awaitLlm")) } ?: Home
                first == "errands" && parts.size == 2 -> parts[1].toIntOrNull()?.let { Errand(it) } ?: Home
                first == "voice" && parts.size == 1 -> Voice(int("parent"), int("resume"), query("glean") == "1")
                first == "call" && parts.size == 1 -> Call(int("node"))
                first == "textmode" && parts.size == 1 -> TextMode(query("glean") == "1")
                (first == "log" || first == "feed") && parts.size == 1 -> Log
                (first == "profile" || first == "dashboard") && parts.size == 1 -> Profile
                first == "dashboard" && parts.size == 2 -> WebPage("/@${parts[1]}")
                first == "todo" && parts.size == 1 -> Todo
                first == "artifacts" && parts.size == 1 -> if (query("create") == "1") NewArtifact else Artifacts(null)
                first == "artifacts" && parts.size == 2 -> Artifacts(parts[1])
                first == "ai-preferences" && parts.size == 1 -> Artifacts("ai_preferences")
                first == "references" && parts.size == 1 -> References(anchor)
                first == "references" && parts.size == 2 -> parts[1].toIntOrNull()?.let { Reference(it) } ?: References()
                first == "prompts" && parts.size == 1 -> Prompts
                first == "prompts" && parts.size == 2 -> Prompt(parts[1])
                first == "account" && parts.size == 1 -> Account(anchor)
                first == "account" && parts.size == 2 && parts[1] == "voice" -> VoiceChoice
                // The X Bookmarks card moved to References (#870): old notices link to /import#x-bookmarks,
                // and an X connect started before that comes back to /import?x_connect=… (web `ImportPage`).
                first == "import" && parts.size == 1 && (anchor == "x-bookmarks" || query("x_connect") != null) -> References("x-bookmarks")
                first == "import" && parts.size == 1 -> ImportData(anchor)
                first == "share" && parts.size == 1 -> Share
                first == "commons" && parts.size == 1 -> Commons
                first == "admin" && parts.size == 1 -> Admin
                first == "welcome" && parts.size == 1 -> Welcome
                first == "confirm-email" && parts.size == 1 -> ConfirmEmail(query("token"))
                first == "confirm-account-deletion" && parts.size == 1 -> ConfirmAccountDeletion(query("token"))
                (first == "beta-thank-you" || first == "alpha-thank-you") && parts.size == 1 -> Waitlist
                // The terms and the privacy text are a public web page, as the About pages (the
                // sign-in screen's "Terms & privacy"). The hash is kept: the page opens at that part
                // (`/vision#find-your-people`).
                first in setOf("landing", "vision", "why-loore", "how-to", "terms", "privacy") && parts.size == 1 ->
                    WebPage("/$first" + (anchor?.let { "#$it" } ?: ""))
                first == "pricing" && parts.size == 1 -> BrowserPage(address)
                else -> Home // the web's catch-all redirects to "/"; /login too
            }
        }
    }
}

/** A document of the Artifacts workspace. */
sealed interface WorkspaceDocument {
    data object Profile : WorkspaceDocument
    data object Todo : WorkspaceDocument
    data class Artifact(val kind: String) : WorkspaceDocument
    /** The new-artifact form (`/artifacts?create=1`). */
    data object Create : WorkspaceDocument
}
