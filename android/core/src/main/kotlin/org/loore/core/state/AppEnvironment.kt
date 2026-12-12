package org.loore.core.state

import org.loore.core.net.LooseUrl

/**
 * The backend the app talks to (port of `AppEnvironment.swift`). Release
 * builds always use production; debug builds choose (§3.2). The local origins
 * are the emulator's way to the Mac (`10.0.2.2`), and can be set to a Mac's
 * address on the same Wi-Fi for a phone.
 */
enum class AppEnvironment(val id: String, val displayName: String) {
    LOCAL("local", "Local"),
    STAGING("staging", "Staging"),
    PRODUCTION("production", "Production");

    /** Origin that serves `/api`, `/auth`, `/media` and `/api/sse`. */
    val backendOrigin: String
        get() = when (this) {
            PRODUCTION -> "https://loore.org"
            STAGING -> "https://staging.loore.org"
            LOCAL -> localBackendOverride ?: DEFAULT_LOCAL_BACKEND
        }

    /** Origin of the web frontend: where every auth redirect lands. Same as the backend outside local. */
    val frontendOrigin: String
        get() = when (this) {
            PRODUCTION, STAGING -> backendOrigin
            LOCAL -> localFrontendOverride ?: DEFAULT_LOCAL_FRONTEND
        }

    val host: String get() = LooseUrl.parse(backendOrigin).host ?: ""
    val frontendHost: String get() = LooseUrl.parse(frontendOrigin).host ?: ""
    val usesHttps: Boolean get() = backendOrigin.startsWith("https://")

    /** Hosts whose links are Loore's own (open in the app); mirrors `utils/nodeLinks.js`. */
    val ownHosts: Set<String> get() = setOf("loore.org", "www.loore.org", "staging.loore.org", host, frontendHost)

    /** The hosts of this environment's backend and web frontend: where a web view with the session stays. */
    val sessionHosts: Set<String> get() = setOf(host, frontendHost).filter { it.isNotEmpty() }.toSet()

    /** An absolute backend URL for [path]. */
    fun url(path: String): String = backendOrigin.trimEnd('/') + (if (path.startsWith("/")) path else "/$path")

    fun frontendUrl(path: String): String = frontendOrigin.trimEnd('/') + (if (path.startsWith("/")) path else "/$path")

    companion object {
        /** The Docker dev stack of `make dev`, as the Android emulator reaches the Mac. */
        const val DEFAULT_LOCAL_BACKEND = "http://10.0.2.2:5010"
        const val DEFAULT_LOCAL_FRONTEND = "http://10.0.2.2:3001"

        /** Set by debug builds from the stored overrides (a phone on the same Wi-Fi). */
        @Volatile
        var localBackendOverride: String? = null

        @Volatile
        var localFrontendOverride: String? = null

        fun fromId(id: String?): AppEnvironment? = entries.firstOrNull { it.id == id?.lowercase() }
    }
}
