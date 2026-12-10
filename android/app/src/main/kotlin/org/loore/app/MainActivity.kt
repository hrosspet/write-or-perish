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

/** When the debug build asks for local-network access (Android 17, API 37). */
object LocalNetworkAccess {
    const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"
    private const val FIRST_SDK = 37

    fun needed(debug: Boolean, environment: org.loore.core.state.AppEnvironment, sdk: Int): Boolean =
        debug && environment == org.loore.core.state.AppEnvironment.LOCAL && sdk >= FIRST_SDK
}
