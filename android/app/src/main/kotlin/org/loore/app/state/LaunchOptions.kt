package org.loore.app.state

import android.content.Context
import android.content.Intent
import android.os.Build
import org.loore.app.BuildConfig
import org.loore.core.state.AppEnvironment
import org.loore.core.state.DevicePrefs
import org.loore.core.state.PrefKey
import java.io.File

/**
 * Debug-only launch options, the iPhone's launch arguments as intent extras
 * (§3.2, android/README.md "Debug launch extras"). Release builds read none of
 * them (`BuildConfig.DEBUG` is false and R8 removes the code).
 *
 * A debug build reads them only from the debugger, once per marker: the
 * marker file [MARKER_FILE] in the app's no-backup folder, which only
 * `adb shell run-as` can create; the app removes it as it reads the extras.
 * Never from a launch out of Recents, nor by an Activity re-created after
 * the process ended. The session cookie counts only for the local backend,
 * and that sign-in is never stored.
 */
data class LaunchOptions(
    val environment: AppEnvironment? = null,
    val sessionCookie: String? = null,
    val route: String? = null,
    val theme: String? = null,
    val skipUpdates: Boolean = false,
    /**
     * Debug builds: a WAV file (48 kHz mono 16-bit) in `files/debug-audio/`
     * that the recorder reads at real-time pace instead of the microphone
     * (the iPhone's `-LooreDebugAudioFile`), so the emulator records speech
     * without the computer's microphone.
     */
    val audioFile: String? = null,
    /**
     * Debug builds: a folder in `files/debug-audio/` whose WAV files are the
     * person in a live call; what both said is written there (`FileCallSound`).
     */
    val callSound: String? = null,
    /** Debug builds: the local backend's address for this launch, instead of the stored one (never stored). */
    val localBackend: String? = null,
) {
    companion object {
        const val EXTRA_ENVIRONMENT = "loore.environment"
        const val EXTRA_SESSION_COOKIE = "loore.sessionCookie"
        const val EXTRA_ROUTE = "loore.route"
        const val EXTRA_THEME = "loore.theme"
        const val EXTRA_SKIP_UPDATES = "loore.skipUpdates"
        const val EXTRA_AUDIO_FILE = "loore.audioFile"
        const val EXTRA_CALL_SOUND = "loore.callSound"
        const val EXTRA_LOCAL_BACKEND = "loore.localBackend"

        /** A plain name only: nothing outside files/debug-audio/ is read or written. */
        private val PLAIN_NAME = Regex("[A-Za-z0-9_-][A-Za-z0-9._-]*")

        /** Created by `adb shell run-as <package> touch no_backup/debug-launch-options`. */
        const val MARKER_FILE = "debug-launch-options"

        /** Whether the debugger's marker is there (always false in release builds). */
        fun markerPresent(context: Context): Boolean =
            BuildConfig.DEBUG && File(context.noBackupFilesDir, MARKER_FILE).exists()

        /**
         * The launch options for this process, read once per marker: the
         * marker is removed as it is read, so each use needs a fresh adb
         * command; an Activity re-created after the process ended reads none.
         */
        fun consume(context: Context, intent: Intent?, restored: Boolean): LaunchOptions {
            if (!BuildConfig.DEBUG) return LaunchOptions()
            val marker = File(context.noBackupFilesDir, MARKER_FILE)
            if (!marker.exists()) return LaunchOptions()
            marker.delete()
            return if (restored) LaunchOptions() else from(intent, markerPresent = true)
        }

        fun from(intent: Intent?, markerPresent: Boolean): LaunchOptions {
            if (!BuildConfig.DEBUG || intent == null || !markerPresent) return LaunchOptions()
            // Opened again from Recents: the extras of an earlier launch are not repeated.
            if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return LaunchOptions()
            return LaunchOptions(
                environment = AppEnvironment.fromId(intent.getStringExtra(EXTRA_ENVIRONMENT)),
                sessionCookie = intent.getStringExtra(EXTRA_SESSION_COOKIE)?.takeIf { it.isNotEmpty() },
                route = intent.getStringExtra(EXTRA_ROUTE)?.takeIf { it.isNotEmpty() },
                theme = intent.getStringExtra(EXTRA_THEME)?.takeIf { it == "light" || it == "dark" },
                skipUpdates = intent.getStringExtra(EXTRA_SKIP_UPDATES)?.lowercase() in setOf("1", "yes", "true"),
                audioFile = intent.getStringExtra(EXTRA_AUDIO_FILE)?.takeIf { it.matches(PLAIN_NAME) },
                callSound = intent.getStringExtra(EXTRA_CALL_SOUND)?.takeIf { it.matches(PLAIN_NAME) },
                localBackend = intent.getStringExtra(EXTRA_LOCAL_BACKEND)?.takeIf { it.startsWith("http://") },
            )
        }

        /** The session cookie extra counts only for the local backend, whatever chose the environment. */
        fun sessionCookie(options: LaunchOptions, environment: AppEnvironment): String? =
            options.sessionCookie.takeIf { environment == AppEnvironment.LOCAL }

        /**
         * The environment for this launch: release builds are always
         * production. Debug: the extra, then the stored choice, then local on
         * the emulator and production on a phone (a phone cannot reach the
         * Mac as 10.0.2.2).
         */
        fun resolveEnvironment(options: LaunchOptions, prefs: DevicePrefs): AppEnvironment {
            if (!BuildConfig.DEBUG) return AppEnvironment.PRODUCTION
            AppEnvironment.localBackendOverride = options.localBackend ?: prefs.string(PrefKey.LOCAL_BACKEND_URL)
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
