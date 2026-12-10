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
        container.start()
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
                RootScreen(container)
            }
        }
    }
}
