package org.loore.app.state

import android.content.Intent
import android.os.Build
import org.loore.app.BuildConfig
import org.loore.core.state.AppEnvironment
import org.loore.core.state.DevicePrefs
import org.loore.core.state.PrefKey

/**
 * Debug-only launch options, the iPhone's launch arguments as intent extras
 * (§3.2): `adb shell am start -n org.loore.app/.MainActivity --es
 * loore.environment local --es loore.sessionCookie "…"`. Release builds read
 * none of them (`BuildConfig.DEBUG` is false and R8 removes the code).
 */
data class LaunchOptions(
    val environment: AppEnvironment? = null,
    val sessionCookie: String? = null,
    val route: String? = null,
    val theme: String? = null,
    val skipUpdates: Boolean = false,
) {
    companion object {
        const val EXTRA_ENVIRONMENT = "loore.environment"
        const val EXTRA_SESSION_COOKIE = "loore.sessionCookie"
        const val EXTRA_ROUTE = "loore.route"
        const val EXTRA_THEME = "loore.theme"
        const val EXTRA_SKIP_UPDATES = "loore.skipUpdates"

        fun from(intent: Intent?): LaunchOptions {
            if (!BuildConfig.DEBUG || intent == null) return LaunchOptions()
            return LaunchOptions(
                environment = AppEnvironment.fromId(intent.getStringExtra(EXTRA_ENVIRONMENT)),
                sessionCookie = intent.getStringExtra(EXTRA_SESSION_COOKIE)?.takeIf { it.isNotEmpty() },
                route = intent.getStringExtra(EXTRA_ROUTE)?.takeIf { it.isNotEmpty() },
                theme = intent.getStringExtra(EXTRA_THEME)?.takeIf { it == "light" || it == "dark" },
                skipUpdates = intent.getStringExtra(EXTRA_SKIP_UPDATES)?.lowercase() in setOf("1", "yes", "true"),
            )
        }

        /**
         * The environment for this launch: release builds are always
         * production. Debug: the extra, then the stored choice, then local on
         * the emulator and production on a phone (a phone cannot reach the
         * Mac as 10.0.2.2).
         */
        fun resolveEnvironment(options: LaunchOptions, prefs: DevicePrefs): AppEnvironment {
            if (!BuildConfig.DEBUG) return AppEnvironment.PRODUCTION
            AppEnvironment.localBackendOverride = prefs.string(PrefKey.LOCAL_BACKEND_URL)
            AppEnvironment.localFrontendOverride = prefs.string(PrefKey.LOCAL_FRONTEND_URL)
            options.environment?.let { return it }
            AppEnvironment.fromId(prefs.string(PrefKey.ENVIRONMENT))?.let { return it }
            return if (isEmulator()) AppEnvironment.LOCAL else AppEnvironment.PRODUCTION
        }

        private fun isEmulator(): Boolean =
            Build.HARDWARE in setOf("ranchu", "goldfish") || Build.FINGERPRINT.startsWith("generic") ||
                Build.PRODUCT.contains("sdk")
    }
}
