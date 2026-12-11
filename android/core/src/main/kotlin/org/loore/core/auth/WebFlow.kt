package org.loore.core.auth

import okhttp3.Cookie
import org.loore.core.model.AccountDeletion
import org.loore.core.net.ApiPath
import org.loore.core.net.LooseUrl
import org.loore.core.state.AppEnvironment

/**
 * A web page shown in the app's web view (design §3.5): Sign in with X,
 * Connect X, the X bookmarks connect and the signed-in pages (Admin). The
 * web view shell in `:app` loads [startUrl] and asks [decide] about every
 * navigation of the page; everything it decides is here, without Android.
 */
data class WebFlow(val kind: Kind, val startUrl: String, val title: String) {
    enum class Kind {
        /** `<backend>/auth/login?next=/profile`, with no cookies of the app; ends on the first frontend page. */
        X_SIGN_IN,

        /** `<backend>/auth/x/connect` with the app's sign-in; ends on the first frontend page. */
        X_CONNECT,

        /** `<backend>/api/external/twitter/connect` with the app's sign-in; ends on the first frontend page. */
        X_BOOKMARKS_CONNECT,

        /** A page of the web app with the app's sign-in (Admin); the person closes it with Done. */
        SESSION_PAGE,
    }

    /** What the web view does with one navigation. */
    sealed interface Navigation {
        /** Load it. */
        data object Allow : Navigation

        /** Do not load it, and do nothing else (a scheme a web view cannot open). */
        data object Block : Navigation

        /** Do not load it: the flow has ended on this frontend page. */
        data class Finish(val url: String) : Navigation

        /** Do not load it here: another site, opened in the browser (signed-in pages only). */
        data class Leave(val url: String) : Navigation
    }

    /** Whether the web view starts with the app's `session` and `remember_token` (all but Sign in with X). */
    val carriesSignIn: Boolean get() = kind != Kind.X_SIGN_IN

    /** Whether the flow ends by itself on a frontend page. */
    val endsOnLanding: Boolean get() = kind != Kind.SESSION_PAGE

    /**
     * What the sheet says once a step of an X flow opened in the browser
     * (it left the flow's sites): the flow cannot finish there. Null for a
     * signed-in page, whose links to other sites are the person's own.
     */
    val leftMessage: String?
        get() = when (kind) {
            Kind.X_SIGN_IN -> "This step opened in your browser. Come back and try again, or sign in by email link."
            Kind.X_CONNECT, Kind.X_BOOKMARKS_CONNECT -> "This step opened in your browser. Come back and try again."
            Kind.SESSION_PAGE -> null
        }

    /** The button that closes it: Cancel for a flow, Done for a page. */
    val closeTitle: String get() = if (kind == Kind.SESSION_PAGE) "Done" else "Cancel"

    /**
     * What to do with a navigation to [url]. [isMainFrame] is false for a
     * frame inside the page, which is left alone. A flow ends on its first
     * frontend page ([WebLoginRouting.isFrontendLanding]) and otherwise stays
     * on the environment's hosts and X's OAuth hosts
     * ([SessionWebFlowHosts.X_OAUTH]); a signed-in page stays on the
     * environment's hosts and the sites a flow it starts goes through
     * ([SessionWebFlowHosts.ALL]). Any other site opens in the browser: the
     * web view shows no address, so it never shows a page of another site.
     */
    fun decide(url: String, isMainFrame: Boolean, environment: AppEnvironment): Navigation {
        val scheme = SessionWebView.scheme(url)
        if (scheme != "http" && scheme != "https") {
            // about:, data: and blob: belong to the page; any other scheme (an
            // app's own, intent:, mailto:) cannot load in a web view.
            return if (scheme in PAGE_SCHEMES) Navigation.Allow else Navigation.Block
        }
        if (!isMainFrame) return Navigation.Allow
        if (endsOnLanding && WebLoginRouting.isFrontendLanding(url, environment)) return Navigation.Finish(url)
        // The X flows: any page of x.com or twitter.com over https (X's sign-in
        // steps move between their subdomains); nobody can try them against X here.
        if (kind != Kind.SESSION_PAGE && scheme == "https" && SessionWebFlowHosts.isX(LooseUrl.parse(url).host)) return Navigation.Allow
        val flowHosts = if (kind == Kind.SESSION_PAGE) SessionWebFlowHosts.ALL else SessionWebFlowHosts.X_OAUTH
        return if (SessionWebView.leaves(url, inFrame = false, hosts = environment.sessionHosts, flowHosts = flowHosts)) {
            Navigation.Leave(url)
        } else {
            Navigation.Allow
        }
    }

    companion object {
        private val PAGE_SCHEMES = setOf("about", "data", "blob")

        /** The X bookmarks connect's start (`backend/routes/external.py` `twitter_connect`). */
        const val TWITTER_CONNECT_PATH = "/api/external/twitter/connect"

        fun xSignIn(environment: AppEnvironment) = WebFlow(Kind.X_SIGN_IN, WebLoginRouting.startUrl(environment), "Sign in with X")

        fun xConnect(environment: AppEnvironment) = WebFlow(Kind.X_CONNECT, environment.url(ApiPath.X_CONNECT), "Connect X")

        fun xBookmarksConnect(environment: AppEnvironment) =
            WebFlow(Kind.X_BOOKMARKS_CONNECT, environment.url(TWITTER_CONNECT_PATH), "Connect X")

        fun sessionPage(url: String, title: String?) = WebFlow(Kind.SESSION_PAGE, url, title.orEmpty())
    }
}

/**
 * Where a web sign-in has landed (port of `WebLoginRouting` in
 * `WebLoginView.swift`). Every X sign-in and Connect X, success or failure,
 * ends with a redirect to `FRONTEND_URL…`.
 */
object WebLoginRouting {
    const val DID_NOT_FINISH = "Sign in with X did not finish. Please try again."

    /** The cookie every sign-in sets (`login_user(user, remember=True)`); `session` exists either way. */
    const val REMEMBER_COOKIE = "remember_token"

    /**
     * Reading the web view's store on the landing (the iPhone's
     * `WebLoginView.readCookies`): the answer that sends the browser there
     * also sets the sign-in cookies, which the store may show a moment
     * later. Up to 20 reads 150 ms apart (3 s) until [REMEMBER_COOKIE] is
     * there; the restore landing, which comes without it, up to 3.
     */
    const val SIGN_IN_READS = 20
    const val RESTORE_READS = 3
    const val READ_INTERVAL_MS = 150L

    /** Whether a cookie header holds [REMEMBER_COOKIE] with a value. */
    fun holdsSignIn(header: String?): Boolean =
        header.orEmpty().split(';').any { part ->
            val (name, value) = part.trim().split('=', limit = 2).let { it[0] to it.getOrElse(1) { "" } }
            name == REMEMBER_COOKIE && value.isNotEmpty()
        }

    /** `<backend>/auth/login?next=/profile`. */
    fun startUrl(environment: AppEnvironment): String = environment.url(ApiPath.X_LOGIN) + "?next=/profile"

    /** True when [url] is a frontend page: the frontend origin, a path not under `/auth` or `/api/`. */
    fun isFrontendLanding(url: String, environment: AppEnvironment): Boolean {
        val u = LooseUrl.parse(url)
        val frontend = LooseUrl.parse(environment.frontendOrigin)
        if (u.scheme == null || u.scheme != frontend.scheme || u.host != frontend.host) return false
        if ((u.port ?: defaultPort(u.scheme)) != (frontend.port ?: defaultPort(frontend.scheme))) return false
        val path = u.path
        return !(path.startsWith("/auth/") || path == "/auth" || path.startsWith("/api/"))
    }

    /** `/login?error=<code>` → code. */
    fun loginErrorCode(url: String): String? {
        val u = LooseUrl.parse(url)
        if (u.path != "/login") return null
        return u.queryItem("error")
    }

    /**
     * The app's landing after a finished X sign-in: the restore question for
     * an account in its deletion grace period (#269), else null (the app
     * opens Home; the web's `/profile` is not followed).
     */
    fun appLanding(url: String): String? = if (AccountDeletion.isRestoreLanding(url)) AccountDeletion.RESTORE_PATH else null

    /**
     * The `session` and `remember_token` in a web view's cookie header for the
     * backend (`CookieManager.getCookie`, "a=1; b=2": names and values only),
     * as cookies of [host]. Without an expiry, the store dates the sign-in
     * now + 30 days ([CookieVault.FALLBACK_LIFETIME]).
     */
    fun authCookies(header: String?, host: String, secure: Boolean): List<Cookie> {
        if (header.isNullOrBlank() || host.isEmpty()) return emptyList()
        return header.split(';').mapNotNull { part ->
            val eq = part.indexOf('=')
            if (eq <= 0) return@mapNotNull null
            val name = part.substring(0, eq).trim()
            val value = part.substring(eq + 1).trim()
            if (name !in CookieVault.AUTH_COOKIE_NAMES || value.isEmpty()) return@mapNotNull null
            runCatching {
                val b = Cookie.Builder().name(name).value(value).hostOnlyDomain(host).path("/").httpOnly()
                if (secure) b.secure()
                b.build()
            }.getOrNull()
        }.distinctBy { it.name }
    }

    /**
     * The app's cookies as `Set-Cookie` values for the web view's store,
     * set for the backend URL. Without a `Domain` they are host-only: the
     * web view sends them to the backend's host and no other (a cookie the
     * server set for a domain is narrowed to the backend's host). No expiry
     * (session cookies); the web view may still write them to its store on
     * disk, so the flow removes them when it ends, and a launch after a flow
     * the process ended removes them then.
     */
    fun cookieStrings(cookies: List<Cookie>): List<String> = cookies.map { c ->
        buildString {
            append(c.name).append('=').append(c.value)
            append("; Path=").append(c.path)
            if (c.secure) append("; Secure")
            if (c.httpOnly) append("; HttpOnly")
            append("; SameSite=Lax")
        }
    }

    private fun defaultPort(scheme: String?): Int = if (scheme == "https") 443 else 80
}

/**
 * The signed-in web page (Admin) stays on Loore's own hosts; a link to
 * another site opens in the browser (port of `AuthenticatedWebView.leaves`).
 */
object SessionWebView {
    /**
     * Whether a navigation takes the page (not a frame inside it) to a web
     * address outside [hosts] and [flowHosts]. Other schemes (about:, blob:,
     * data:) are not web addresses. [flowHosts] count over https only; hosts
     * match exactly.
     */
    fun leaves(url: String, inFrame: Boolean, hosts: Set<String>, flowHosts: Set<String> = emptySet()): Boolean {
        val scheme = scheme(url)
        if (inFrame || (scheme != "http" && scheme != "https")) return false
        val host = LooseUrl.parse(url).host ?: return true
        if (host in hosts.map { it.lowercase() }) return false
        return !(scheme == "https" && host in flowHosts)
    }

    /** The URL's scheme, lowercased ("blob" for `blob:https://…`). */
    fun scheme(url: String): String? {
        val colon = url.indexOf(':')
        if (colon <= 0) return null
        val s = url.substring(0, colon)
        return if (s.all { it.isLetterOrDigit() || it in "+-." }) s.lowercase() else null
    }
}

/**
 * Sites outside Loore that a signed-in web page sends the person through and
 * that send them back to Loore (port of `SessionWebFlowHosts`): the round trip
 * completes inside the web view, where the session is. Exact hosts, https
 * only; any other site opens in the browser.
 */
object SessionWebFlowHosts {
    /** Subscribing on the web Account page: Stripe's checkout page. */
    const val STRIPE_CHECKOUT = "checkout.stripe.com"

    /** "Manage subscription" on the web Account page: Stripe's billing portal. */
    const val STRIPE_BILLING_PORTAL = "billing.stripe.com"

    /** Connect X on the web Import page: where the backend sends the browser (`X_AUTHORIZE_URL`). */
    const val X_AUTHORIZE = "twitter.com"

    /** Connect X: the host X continues the authorisation on. */
    const val X_AUTHORIZE_CONTINUED = "x.com"

    val ALL: Set<String> = setOf(STRIPE_CHECKOUT, STRIPE_BILLING_PORTAL, X_AUTHORIZE, X_AUTHORIZE_CONTINUED)

    /**
     * Sign in with X and Connect X: flask-dance's authorization page
     * (`https://api.twitter.com/oauth/authorize`, `make_twitter_blueprint`).
     */
    const val X_OAUTH1_AUTHORIZE = "api.twitter.com"

    /** The same page on X's own domain, where api.twitter.com may send it. */
    const val X_OAUTH1_AUTHORIZE_CONTINUED = "api.x.com"

    /**
     * The sites the X flows (Sign in with X, Connect X, the bookmarks connect)
     * go through besides Loore: X's OAuth 1 page for the first two
     * (`backend/oauth.py`), `X_AUTHORIZE_URL` for the bookmarks
     * (`backend/routes/external.py`), and x.com, where X signs the person in
     * and continues. Exact hosts over https; no subdomain is needed.
     */
    val X_OAUTH: Set<String> = setOf(X_OAUTH1_AUTHORIZE, X_OAUTH1_AUTHORIZE_CONTINUED, X_AUTHORIZE, X_AUTHORIZE_CONTINUED)

    /**
     * The X flows' rule: x.com, twitter.com and any subdomain of either
     * (the caller requires https). Not t.co, X's link shortener, whose
     * links lead anywhere.
     */
    fun isX(host: String?): Boolean {
        val h = host?.lowercase()?.trimEnd('.') ?: return false
        return h == X_AUTHORIZE_CONTINUED || h.endsWith(".$X_AUTHORIZE_CONTINUED") || h == X_AUTHORIZE || h.endsWith(".$X_AUTHORIZE")
    }
}
