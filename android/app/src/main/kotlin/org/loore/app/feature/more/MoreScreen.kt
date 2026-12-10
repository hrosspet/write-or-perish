package org.loore.app.feature.more

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.BuildConfig
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.PageHeader
import org.loore.app.designsystem.readableWidth
import org.loore.core.state.AppState

/** "Loore 0.1.0 (1)", with the environment in debug builds. */
fun versionLine(app: AppState): String {
    val base = "Loore ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})"
    return if (BuildConfig.DEBUG) "$base · ${app.environment.displayName}" else base
}

/**
 * More (`MoreView.swift`). This build has Logout and the version line; the
 * rows for Account, Light mode, Craft mode, About and the rest follow with
 * their screens.
 */
@Composable
fun MoreScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    var confirmLogout by remember { mutableStateOf(false) }
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(Modifier.readableWidth().padding(horizontal = LooreSpacing.gutter, vertical = 24.dp)) {
            PageHeader("More", Modifier.padding(bottom = 24.dp))
            MenuRow("Logout", testTag = "more.logout") { confirmLogout = true }
            HairlineDivider()
            Text(versionLine(app), style = LooreType.meta, color = c.textMuted, modifier = Modifier.padding(top = 32.dp))
        }
    }
    if (confirmLogout) {
        AlertDialog(
            onDismissRequest = { confirmLogout = false },
            title = { Text("Log out of Loore?", style = LooreType.dialogTitle, color = c.textPrimary) },
            confirmButton = {
                TextButton(onClick = {
                    confirmLogout = false
                    scope.launch { app.signOut() }
                }) { Text("Logout", style = LooreType.button, color = c.error) }
            },
            dismissButton = {
                TextButton(onClick = { confirmLogout = false }) { Text("Cancel", style = LooreType.button, color = c.textSecondary) }
            },
            containerColor = c.bgCard,
        )
    }
}

/** A plain menu row: its title, the whole row tappable. */
@Composable
fun MenuRow(title: String, testTag: String? = null, trailing: (@Composable () -> Unit)? = null, onClick: () -> Unit) {
    val c = Loore.colors
    var m = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).padding(vertical = 14.dp)
    if (testTag != null) m = m.testTag(testTag)
    Row(m, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
        Text(title, style = LooreType.sans(15.2f), color = c.textPrimary)
        trailing?.invoke()
    }
}
