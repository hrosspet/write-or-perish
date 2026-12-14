package org.loore.app

import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.navigation.RootScreen
import org.loore.core.state.ThemeManager

/** The app's one Activity (docs/ANDROID-APP.md §1): edge to edge, Compose all the way. */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        // A re-created Activity (after the process ended) does not read its launch's options again.
        val container = (application as LooreApplication).container(intent, restored = savedInstanceState != null)
        askForLocalNetworkIfNeeded(container.environment)
        container.start(savedInstanceState?.getStringArrayList(SAVED_STACKS))
        // A link shared from another app; not again when Android re-creates the Activity
        // or when the person opens Loore from Recents (`SharedText`).
        if (savedInstanceState == null) receiveShare(intent)
        setContent {
            val choice by container.theme.choice.collectAsState()
            val light = when (choice) {
                ThemeManager.Choice.LIGHT -> true
                ThemeManager.Choice.DARK -> false
                null -> !isSystemInDarkTheme()
            }
            // The system bars' icons follow the app's theme, not only the system's.
            LaunchedEffect(light) {
                val style = if (light) {
                    SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT)
                } else {
                    SystemBarStyle.dark(Color.TRANSPARENT)
                }
                enableEdgeToEdge(statusBarStyle = style, navigationBarStyle = style)
            }
            LooreTheme(if (light) ThemeChoice.LIGHT else ThemeChoice.DARK) {
                // Debug builds: test tags are resource ids, so adb's UI dumps can find the controls.
                androidx.compose.foundation.layout.Box(
                    androidx.compose.ui.Modifier.semantics { testTagsAsResourceId = BuildConfig.DEBUG },
                ) {
                    RootScreen(container)
                }
            }
        }
    }

    /** Loore is already running (`singleTask`): a share from another app arrives here. */
    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        receiveShare(intent)
    }

    /**
     * Text shared from another app (`ACTION_SEND`, `text/plain`): its link
     * opens "Save a reference" on References (after the sign-in when signed out).
     */
    private fun receiveShare(intent: android.content.Intent?) {
        val text = SharedText.of(intent) ?: return
        (application as LooreApplication).container(null).app.receiveShare(text.first, text.second)
    }

    /** The tabs' stacks, for the Activity Android re-creates after it ended the process (§3.1). */
    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        (application as LooreApplication).container(null).savedStacks()?.let { outState.putStringArrayList(SAVED_STACKS, it) }
    }

    /**
     * Debug builds on the local backend: Android 17 lets an app reach a
     * local-network address (the emulator's 10.0.2.2, a Mac's LAN address)
     * only with `ACCESS_LOCAL_NETWORK`; without it every request hangs. Release
     * builds talk to loore.org and never ask (the permission is declared in
     * the debug manifest only).
     */
    private fun askForLocalNetworkIfNeeded(environment: org.loore.core.state.AppEnvironment) {
        if (!LocalNetworkAccess.needed(BuildConfig.DEBUG, environment, android.os.Build.VERSION.SDK_INT)) return
        if (checkSelfPermission(LocalNetworkAccess.PERMISSION) == android.content.pm.PackageManager.PERMISSION_GRANTED) return
        requestPermissions(arrayOf(LocalNetworkAccess.PERMISSION), 1)
    }
}

private const val SAVED_STACKS = "loore.stacks"

/**
 * What another app shared (`ACTION_SEND` with text): its text and subject, or
 * null for any other intent. Also null when Loore is opened from Recents: a
 * task a share started keeps that share as its intent, and the person has
 * already seen it.
 */
object SharedText {
    fun of(intent: android.content.Intent?): Pair<String?, String?>? {
        if (intent?.action != android.content.Intent.ACTION_SEND) return null
        if ((intent.flags and android.content.Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return null
        val type = intent.type ?: return null
        if (!type.startsWith("text/")) return null
        val text = intent.getCharSequenceExtra(android.content.Intent.EXTRA_TEXT)?.toString()
        val subject = intent.getCharSequenceExtra(android.content.Intent.EXTRA_SUBJECT)?.toString()
        return text to subject
    }
}

/** When the debug build asks for local-network access (Android 17, API 37). */
object LocalNetworkAccess {
    const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"
    private const val FIRST_SDK = 37

    fun needed(debug: Boolean, environment: org.loore.core.state.AppEnvironment, sdk: Int): Boolean =
        debug && environment == org.loore.core.state.AppEnvironment.LOCAL && sdk >= FIRST_SDK
}
