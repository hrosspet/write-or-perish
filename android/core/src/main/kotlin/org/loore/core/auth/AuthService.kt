package org.loore.core.auth

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Cookie
import org.loore.core.json.string
import org.loore.core.model.AccountDeletion
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppEnvironment
import java.time.Instant

/** A sign-in step that failed, with the text to show. */
class AuthFailure(override val message: String) : Exception(message)

/** The pasted link came with an invite made for someone else (#439): the sign-in waits for the person's choice. */
class InviteMismatch(val kind: String?) : Exception("invite mismatch") {
    val text: String get() = MagicLink.inviteMismatchText(kind)
}

/**
 * Sign-in, cookie persistence and sign-out (port of `AuthService.swift`).
 * Auth is cookie-only: the Flask `session` and `remember_token` cookies live in
 * the client's in-memory jar while the app runs and in the encrypted store
 * ([CookieVault]) between launches.
 */
class AuthService(val api: ApiClient, val vault: CookieVault) {
    val environment: AppEnvironment get() = api.environment

    /** Keeps the stored copy current whenever the server sets new cookies. */
    fun startObservingCookies() {
        api.cookieJar.onChanged = { captureCookies() }
    }

    /** False once a debug session cookie was put in the jar: that sign-in lives in this process only. */
    var storesSignIn = true
        private set

    /**
     * False from a sign-out until the next sign-in begins (review of PR 876,
     * finding 3; the iPhone behaves as before). Meanwhile an answer to a
     * request made before the sign-out cannot set a sign-in cookie: the jar
     * rejects it, so it is neither used for the rest of the process nor
     * stored for the next launch.
     */
    @Volatile
    private var capturing = true

    init {
        api.cookieJar.rejects = { cookie -> !capturing && isBackendAuthCookie(cookie) }
    }

    private fun isBackendAuthCookie(cookie: Cookie): Boolean =
        cookie.name in CookieVault.AUTH_COOKIE_NAMES && CookieVault.appliesTo(cookie, vault.host)

    /**
     * True while a sign-in attempt is on its way: its cookies stay in the jar
     * and are stored only when it succeeds (review 3, finding 7). So a failed
     * attempt never touches the stored record, which may be one an earlier
     * launch could not read (keystore trouble) and kept for a later one.
     */
    @Volatile
    private var attempting = false

    fun captureCookies() {
        if (!storesSignIn || !capturing || attempting) return
        vault.capture(api.backendCookies())
    }

    /**
     * A sign-in starts: its cookies are taken (and stored once it succeeds). A
     * pasted link or a web sign-in starts from an empty jar ([fresh]); the
     * invite choice keeps the held sign-in the link's answer set.
     */
    private fun beginSignIn(fresh: Boolean) {
        if (fresh) api.cookieJar.clear()
        capturing = true
        attempting = true
    }

    /** The attempt succeeded: its cookies are stored now. */
    private fun signInSucceeded() {
        attempting = false
        captureCookies()
    }

    /**
     * A sign-in attempt failed: back to signed out, without any sign-in cookie
     * it collected. Nothing was stored during the attempt, so the stored
     * record stays as it was.
     */
    private fun signInFailed() {
        attempting = false
        capturing = false
        api.cookieJar.removeAll(::isBackendAuthCookie)
    }

    /** Puts the stored cookies back into the jar. False when there is no valid sign-in. */
    fun restoreStoredCookies(now: Instant = Instant.now()): Boolean {
        val cookies = vault.cookiesToRestore(now)
        cookies.forEach(api.cookieJar::set)
        return cookies.isNotEmpty()
    }

    /** Whether the jar holds a sign-in cookie for the backend. */
    val hasAuthCookies: Boolean
        get() = api.backendCookies().any { it.name in CookieVault.AUTH_COOKIE_NAMES }

    /**
     * Debug `loore.sessionCookie` (local backend only): a Flask `session`
     * cookie signed in the backend container. It is never stored, and neither
     * is any cookie this process collects afterwards.
     */
    fun injectSessionCookie(value: String) {
        storesSignIn = false
        val cookie = StoredCookie(name = "session", value = value, domain = vault.host, isSecure = environment.usesHttps)
            .toCookie(sessionOnly = true)
        api.cookieJar.set(cookie)
    }

    /** `POST /auth/magic-link/send`. Returns the server's message (200 for any valid address). */
    suspend fun sendMagicLink(email: String): String {
        val body = buildJsonObject { put("email", email.trim()) }
        return try {
            api.post(ApiPath.MAGIC_LINK_SEND, body) { it.string("message") ?: "" }
        } catch (e: ApiError) {
            if (e.isOffline) throw AuthFailure("Network error. Please try again.")
            throw AuthFailure(e.userMessage("Something went wrong. Please try again."))
        }
    }

    /**
     * Verifies a pasted link or token: `GET /auth/magic-link/verify` with
     * redirects off, then reads the 302's `Location`. On success the auth
     * cookies are in the jar and the store; returns the link's landing path
     * when it is not the default ([MagicLink.landingPath]).
     */
    suspend fun verifyMagicLink(pasted: String): String? {
        val token = MagicLink.extractToken(pasted) ?: throw AuthFailure(MagicLink.NOT_A_LINK)
        beginSignIn(fresh = true)
        return try {
            verify(pasted, token)
        } catch (e: InviteMismatch) {
            // The held sign-in rides in the session cookie this answer set: kept for the choice.
            throw e
        } catch (e: Throwable) {
            signInFailed()
            throw e
        }
    }

    private suspend fun verify(pasted: String, token: String): String? {
        val request = ApiRequest(
            "GET", ApiPath.MAGIC_LINK_VERIFY, listOf("token" to token),
            accept = "text/html,application/json;q=0.9,*/*;q=0.8",
        )
        val response = try {
            api.execute(request)
        } catch (e: ApiError) {
            if (e.isOffline) throw AuthFailure("Couldn't reach Loore. Check your connection and try again.")
            throw AuthFailure(MagicLink.GENERIC_FAILURE)
        }
        val location = response.header("Location")
        return when (val outcome = MagicLink.outcome(response.status, location)) {
            MagicLink.VerifyOutcome.Success -> {
                if (!hasAuthCookies) {
                    throw AuthFailure("Loore accepted the link but the sign-in cookie didn't arrive. Please try again.")
                }
                signInSucceeded()
                MagicLink.landingPath(location)
            }
            is MagicLink.VerifyOutcome.Failure -> {
                var message = MagicLink.message(outcome.code)
                val host = MagicLink.linkHost(pasted)
                if (host != null && host != environment.host && host != environment.frontendHost) {
                    message += " (This link is for $host; the app is using ${environment.displayName}.)"
                }
                throw AuthFailure(message)
            }
            // The held sign-in rides in the session cookie this 302 set; nothing was made.
            is MagicLink.VerifyOutcome.InviteMismatch -> throw InviteMismatch(outcome.kind)
        }
    }

    /** Continue without the invitation: the held sign-in finishes. Returns the landing path. */
    suspend fun continueWithoutInvite(): String? {
        beginSignIn(fresh = false)
        try {
            val redirect = try {
                api.post(ApiPath.INVITE_CHOICE_CONTINUE, JsonObject(emptyMap())) { it.string("redirect") }
            } catch (e: ApiError) {
                if (e.isOffline) throw AuthFailure("Couldn't reach Loore. Check your connection and try again.")
                throw AuthFailure(e.userMessage("This sign-in has expired. Please sign in again."))
            }
            if (!hasAuthCookies) {
                throw AuthFailure("Loore accepted the link but the sign-in cookie didn't arrive. Please try again.")
            }
            signInSucceeded()
            return MagicLink.landingPath(redirect)
        } catch (e: Throwable) {
            signInFailed()
            throw e
        }
    }

    /** Sign in differently: the held sign-in is forgotten; nothing was made. */
    suspend fun cancelInviteChoice() {
        runCatching { api.send(ApiRequest.json("POST", ApiPath.INVITE_CHOICE_CANCEL, JsonObject(emptyMap()))) }
        signInFailed()
    }

    /**
     * Sign in with X: the web view's cookie header for the backend
     * (`CookieManager.getCookie`, names and values only). Its `session` and
     * `remember_token` become the app's sign-in; the store dates it now + 30
     * days, as no expiry is known (§3.5).
     */
    fun adoptWebLoginCookieHeader(header: String?, landing: String? = null) =
        adoptWebLoginCookies(WebLoginRouting.authCookies(header, vault.host, environment.usesHttps), landing)

    /**
     * Copies the auth cookies a web sign-in collected into the jar (Sign in
     * with X; the iPhone's `adoptWebLoginCookies(_:landing:)`). A sign-in
     * always sets the remember cookie (`login_user(user, remember=True)`);
     * the `session` cookie is there either way, since it carries the OAuth
     * state. So a login that ends on a page of the app without
     * `remember_token` signed nobody in, and is said here. Only the restore
     * question ([landing] `/account-restore`) comes with the session alone.
     */
    fun adoptWebLoginCookies(cookies: List<Cookie>, landing: String? = null) {
        val auth = CookieVault.authCookies(cookies, vault.host)
        val signedIn = auth.any { it.name == WebLoginRouting.REMEMBER_COOKIE }
        val restoreQuestion = AccountDeletion.isRestoreLanding(landing)
        if (!signedIn && !(restoreQuestion && auth.isNotEmpty())) throw AuthFailure(WebLoginRouting.DID_NOT_FINISH)
        beginSignIn(fresh = true)
        auth.forEach(api.cookieJar::set)
        attempting = false
        if (storesSignIn) vault.capture(auth)
    }

    /**
     * `GET /auth/logout` with redirects off and a 10 s timeout, only when
     * sign-in cookies exist; errors ignored. Then everything local is cleared,
     * unless another sign-in took this one's place meanwhile ([current]).
     */
    suspend fun signOut(current: () -> Boolean = { true }) {
        if (hasAuthCookies) {
            runCatching {
                api.send(ApiRequest("GET", ApiPath.LOGOUT, accept = "text/html,*/*", timeoutSeconds = 10))
            }
        }
        if (!current()) return
        clearLocalSession()
    }

    /** Forgets every credential on this device (the app also clears web view data). */
    fun clearLocalSession() {
        capturing = false
        vault.clear()
        api.cookieJar.clear()
    }
}
