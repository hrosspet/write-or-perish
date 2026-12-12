package org.loore.core.net

import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl

/**
 * The app's cookie jar: in memory only (§3.3). The encrypted session store is
 * the only place the sign-in cookies persist; [onChanged] tells it when an
 * answer set cookies, as `APIClient.cookiesChanged` does on the iPhone.
 */
class MemoryCookieJar(private val now: () -> Long = System::currentTimeMillis) : CookieJar {
    private val jar = mutableListOf<Cookie>()

    /** Called after an answer set cookies (any `Set-Cookie`). */
    @Volatile
    var onChanged: (() -> Unit)? = null

    /** Cookies an answer may not set now (while signed out: the sign-in cookies, review of PR 876). */
    @Volatile
    var rejects: ((Cookie) -> Boolean)? = null

    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        val reject = rejects
        val kept = if (reject == null) cookies else cookies.filterNot(reject)
        if (kept.isEmpty()) return
        synchronized(this) { kept.forEach(::putLocked) }
        onChanged?.invoke()
    }

    override fun loadForRequest(url: HttpUrl): List<Cookie> = synchronized(this) {
        removeExpiredLocked()
        jar.filter { it.matches(url) }
    }

    /** Puts one cookie into the jar (restore at launch, a web sign-in, a debug cookie). */
    fun set(cookie: Cookie) = synchronized(this) { putLocked(cookie) }

    /** Every live cookie. */
    fun all(): List<Cookie> = synchronized(this) {
        removeExpiredLocked()
        jar.toList()
    }

    fun clear() = synchronized(this) { jar.clear() }

    /** Removes the cookies [predicate] picks. */
    fun removeAll(predicate: (Cookie) -> Boolean) = synchronized(this) { jar.removeAll(predicate) }

    private fun putLocked(cookie: Cookie) {
        jar.removeAll {
            it.name == cookie.name && it.domain == cookie.domain && it.path == cookie.path && it.hostOnly == cookie.hostOnly
        }
        // An expiry in the past is how a server deletes a cookie.
        if (cookie.expiresAt > now()) jar.add(cookie)
    }

    private fun removeExpiredLocked() {
        val t = now()
        jar.removeAll { it.expiresAt <= t }
    }
}
