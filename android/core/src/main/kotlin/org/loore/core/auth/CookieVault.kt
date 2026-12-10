package org.loore.core.auth

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Cookie
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.model.LooreDate
import org.loore.core.state.AppEnvironment
import java.time.Duration
import java.time.Instant

/** A cookie in a form the encrypted store can hold. */
data class StoredCookie(
    val name: String,
    val value: String,
    val domain: String,
    val path: String = "/",
    val expires: Instant? = null,
    val isSecure: Boolean = false,
    val isHttpOnly: Boolean = true,
    val sameSite: String? = "Lax",
    /** A cookie set without a Domain attribute applies to its host only. */
    val hostOnly: Boolean = true,
) {
    /**
     * Rebuilds the cookie. [sessionOnly] drops the expiry (the Flask `session`
     * cookie is a browser-session cookie and is restored as one).
     */
    fun toCookie(sessionOnly: Boolean = false): Cookie {
        val b = Cookie.Builder().name(name).value(value).path(path)
        if (hostOnly) b.hostOnlyDomain(domain) else b.domain(domain)
        if (isSecure) b.secure()
        if (isHttpOnly) b.httpOnly()
        if (!sessionOnly && expires != null) b.expiresAt(expires.toEpochMilli())
        return b.build()
    }

    fun toJson(): JsonObject = buildJsonObject {
        put("name", name)
        put("value", value)
        put("domain", domain)
        put("path", path)
        expires?.let { put("expires", LooreDate.isoString(it)) }
        put("isSecure", isSecure)
        put("isHTTPOnly", isHttpOnly)
        sameSite?.let { put("sameSite", it) }
        put("hostOnly", hostOnly)
    }

    companion object {
        fun of(cookie: Cookie) = StoredCookie(
            name = cookie.name,
            value = cookie.value,
            domain = cookie.domain,
            path = cookie.path,
            expires = if (cookie.persistent) Instant.ofEpochMilli(cookie.expiresAt) else null,
            isSecure = cookie.secure,
            isHttpOnly = cookie.httpOnly,
            sameSite = null,
            hostOnly = cookie.hostOnly,
        )

        fun from(o: JsonObject): StoredCookie? {
            val name = o.string("name") ?: return null
            val domain = o.string("domain") ?: return null
            return StoredCookie(
                name = name,
                value = o.string("value", ""),
                domain = domain,
                path = o.string("path", "/"),
                expires = o.instant("expires"),
                isSecure = o.bool("isSecure", false),
                isHttpOnly = o.bool("isHTTPOnly", true),
                sameSite = o.string("sameSite"),
                hostOnly = o.bool("hostOnly", true),
            )
        }
    }
}

/** What the vault keeps per environment (the iPhone's JSON, dates as ISO strings). */
data class VaultRecord(
    val cookies: List<StoredCookie>,
    /** When this sign-in happened (a new `remember_token` value is a new sign-in). */
    val signedInAt: Instant,
    /** When the app stops restoring the cookies: the `remember_token`'s expiry, else sign-in + 30 days. */
    val expiresAt: Instant,
) {
    fun cookie(name: String): StoredCookie? = cookies.firstOrNull { it.name == name }

    fun toJsonText(): String = buildJsonObject {
        put("cookies", JsonArray(cookies.map { it.toJson() }))
        put("signedInAt", LooreDate.isoString(signedInAt))
        put("expiresAt", LooreDate.isoString(expiresAt))
    }.toString()

    companion object {
        fun parse(text: String): VaultRecord? {
            val o = runCatching { LooreJson.parseObject(text) }.getOrNull() ?: return null
            val signedInAt = o.instant("signedInAt") ?: return null
            val expiresAt = o.instant("expiresAt") ?: return null
            return VaultRecord(o.objects("cookies").mapNotNull(StoredCookie::from), signedInAt, expiresAt)
        }
    }
}

/** Minimal key → bytes storage, so the vault can be tested with an in-memory fake. */
interface SecureStore {
    fun data(key: String): ByteArray?
    fun set(key: String, data: ByteArray): Boolean
    fun remove(key: String)
}

class InMemorySecureStore : SecureStore {
    val items = mutableMapOf<String, ByteArray>()
    override fun data(key: String): ByteArray? = items[key]
    override fun set(key: String, data: ByteArray): Boolean {
        items[key] = data
        return true
    }
    override fun remove(key: String) {
        items.remove(key)
    }
}

/**
 * Keeps the Flask `session` and `remember_token` cookies in the encrypted
 * store and puts them back into the cookie jar at launch (port of
 * `CookieVault.swift`). It honours the cookie's own expiry: 30 days after
 * sign-in it stops restoring them, so a sign-in lasts a month, as on the web.
 */
class CookieVault(
    val store: SecureStore,
    val environment: AppEnvironment,
    /** The backend host whose cookies are kept (the environment's; a test server's in tests). */
    val host: String = environment.host,
) {
    private val key: String get() = "cookies.${environment.id}"

    fun load(): VaultRecord? = store.data(key)?.let { VaultRecord.parse(String(it, Charsets.UTF_8)) }

    private fun save(record: VaultRecord) {
        store.set(key, record.toJsonText().toByteArray(Charsets.UTF_8))
    }

    fun clear() = store.remove(key)

    val hasRecord: Boolean get() = load() != null

    /**
     * Updates the stored record from the jar's cookies. Returns true when the
     * store changed. Does nothing when there is no auth cookie (sign-out clears explicitly).
     */
    fun capture(cookies: List<Cookie>, now: Instant = Instant.now()): Boolean {
        val fresh = authCookies(cookies, host)
        if (fresh.isEmpty()) return false
        val existing = load()

        val byName = linkedMapOf<String, StoredCookie>()
        existing?.cookies?.forEach { byName[it.name] = it }
        fresh.forEach { byName[it.name] = StoredCookie.of(it) }

        val newRemember = fresh.firstOrNull { it.name == "remember_token" }
        val isNewSignIn = when {
            existing == null -> true
            newRemember == null -> false
            else -> existing.cookie("remember_token")?.value != newRemember.value
        }
        val signedInAt = if (isNewSignIn) now else existing?.signedInAt ?: now
        val expiresAt = byName["remember_token"]?.expires
            ?: if (!isNewSignIn && existing != null) existing.expiresAt else signedInAt.plus(FALLBACK_LIFETIME)

        val record = VaultRecord(byName.values.sortedBy { it.name }, signedInAt, expiresAt)
        if (record == existing) return false
        save(record)
        return true
    }

    /** The cookies to put back into the jar, or none when the sign-in is over (an expired record is deleted). */
    fun cookiesToRestore(now: Instant = Instant.now()): List<Cookie> {
        val record = load() ?: return emptyList()
        if (!now.isBefore(record.expiresAt)) {
            clear()
            return emptyList()
        }
        return record.cookies.mapNotNull { stored ->
            if (stored.expires != null && !stored.expires.isAfter(now)) return@mapNotNull null
            runCatching { stored.toCookie(sessionOnly = stored.name == "session") }.getOrNull()
        }
    }

    companion object {
        val AUTH_COOKIE_NAMES = setOf("session", "remember_token")
        val FALLBACK_LIFETIME: Duration = Duration.ofDays(30)

        /** The auth cookies among [cookies] that belong to [host]. */
        fun authCookies(cookies: List<Cookie>, host: String): List<Cookie> =
            cookies.filter { it.name in AUTH_COOKIE_NAMES && appliesTo(it, host) }

        /** Whether [cookie] is sent to [host]: its own host, or a subdomain when it was set with a Domain. */
        fun appliesTo(cookie: Cookie, host: String): Boolean =
            domainMatches(if (cookie.hostOnly) cookie.domain else ".${cookie.domain}", host)

        /** The iPhone's rule on a domain string: a leading dot also matches subdomains. */
        fun domainMatches(cookieDomain: String, host: String): Boolean {
            val d = cookieDomain.lowercase()
            val h = host.lowercase()
            if (d == h) return true
            if (d.startsWith(".")) {
                val bare = d.drop(1)
                return h == bare || h.endsWith(d)
            }
            return false
        }
    }
}
