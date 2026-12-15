package org.loore.core.auth

import org.loore.core.net.LooseUrl

/** Parsing for the pasted sign-in link and the verify endpoint's redirect (port of `MagicLink.swift`). */
object MagicLink {
    /** Error codes the backend puts on `/login?error=`, with the web's wording (`LoginPage.js`). */
    val errorMessages: Map<String, String> = mapOf(
        "invalid_or_expired" to "This sign-in link is invalid or has expired. Please request a new one.",
        "link_already_used" to "This sign-in link has already been used. Please request a new one.",
        "confirm_needs_account" to
            "No Loore account signs in that way yet. Sign in to the account you asked from, not with the address you are confirming.",
        "x_try_again" to "Sign in with X did not finish in this browser. Please try again.",
        "x_cancelled" to "Sign in with X was cancelled.",
        "x_failed" to "Sign in with X did not finish. Please try again.",
        "x_wait" to
            "Sign in with X was started many times from this network. Please wait a few minutes, then try again.",
    )

    const val GENERIC_FAILURE = "That link didn't sign you in. Please request a new one."
    const val NOT_A_LINK =
        "That doesn't look like a sign-in link. Copy the whole link from the email and paste it here."

    fun message(code: String?): String = code?.let { errorMessages[it] } ?: GENERIC_FAILURE

    private val tokenRegex = Regex("^[A-Za-z0-9._-]{16,}$")
    private val urlRegex = Regex("https?://[^\\s\"'<>\\u00A0\\u2028\\u2029]+")

    fun isPlausibleToken(s: String): Boolean = tokenRegex.matches(s)

    /** The token from whatever was pasted: the full verify URL (with or without text around it), or the bare token. */
    fun extractToken(pasted: String): String? {
        val text = pasted.trim()
        if (text.isEmpty()) return null
        firstUrl(text)?.queryItem("token")?.let { if (isPlausibleToken(it)) return it }
        val at = text.indexOf("token=")
        if (at >= 0) {
            val tail = text.substring(at + "token=".length)
            val token = tail.takeWhile { !it.isWhitespace() && it != '&' && it != '"' && it != '\'' && it != '>' }
            val decoded = LooseUrl.percentDecode(token) ?: token
            if (isPlausibleToken(decoded)) return decoded
        }
        if (isPlausibleToken(text)) return text
        return null
    }

    /** The host of a pasted URL, to warn when a link belongs to another environment. */
    fun linkHost(pasted: String): String? = firstUrl(pasted.trim())?.host

    private fun firstUrl(text: String): LooseUrl? {
        var candidate = urlRegex.find(text)?.value ?: return null
        // Trailing punctuation copied with the link from prose.
        while (candidate.isNotEmpty() && candidate.last() in ".,;)]") candidate = candidate.dropLast(1)
        candidate = candidate.replace("&amp;", "&")
        return LooseUrl.parse(candidate)
    }

    sealed interface VerifyOutcome {
        data object Success : VerifyOutcome
        data class Failure(val code: String?) : VerifyOutcome
        /**
         * The link came with an invite made for someone else (#439): the
         * server holds the sign-in until the person chooses. [kind] is what the
         * invite names ("x" or "email"), never whom.
         */
        data class InviteMismatch(val kind: String?) : VerifyOutcome
    }

    /**
     * Interprets `GET /auth/magic-link/verify` fetched with redirects off:
     * `/login?error=<code>` is a failure, `/invite-mismatch?for=<kind>` a held
     * sign-in, any other redirect a success.
     */
    fun outcome(status: Int, location: String?): VerifyOutcome {
        if (status !in 300..399 || location.isNullOrEmpty()) return VerifyOutcome.Failure(null)
        val url = LooseUrl.parse(location)
        val path = url.path
        if (path == "/login" || path.endsWith("/login")) return VerifyOutcome.Failure(url.queryItem("error"))
        if (path == "/invite-mismatch" || path.endsWith("/invite-mismatch")) {
            return VerifyOutcome.InviteMismatch(url.queryItem("for"))
        }
        return VerifyOutcome.Success
    }

    /** The notice for a held sign-in (web `InviteMismatchPage`): the kind of sign-in, never for whom. */
    fun inviteMismatchText(kind: String?): String {
        var text = "This invitation was made for a different email address or X account."
        when (kind) {
            "x" -> text += " It was made for an X account."
            "email" -> text += " It was made for an email address."
        }
        return "$text If it was meant for you, sign in with that one. You can also continue without the invitation."
    }

    /**
     * Where a successful verify sends the browser (the link's `next_url`, such
     * as `/welcome` or `/confirm-email?token=…`), as an in-app path; null for
     * the backend's default target (`/dashboard`), `/` and `/login`.
     */
    fun landingPath(location: String?): String? {
        if (location == null) return null
        val url = LooseUrl.parse(location)
        val path = url.path
        if (path.isEmpty() || path in setOf("/", "/dashboard", "/login")) return null
        var result = path
        url.rawQuery?.takeIf { it.isNotEmpty() }?.let { result += "?$it" }
        url.fragment?.takeIf { it.isNotEmpty() }?.let { result += "#${LooseUrl.percentDecode(it) ?: it}" }
        return result
    }
}
