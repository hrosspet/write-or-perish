package org.loore.app.feature.account

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.core.state.AppEnvironment

/**
 * Debug builds only (§3.2): choose the backend. Switching signs out and
 * restarts the app on the new one. The local URLs can point at a Mac on the
 * same Wi-Fi for a phone.
 */
@Composable
fun EnvironmentSwitcher(
    current: AppEnvironment,
    localBackend: String,
    localFrontend: String,
    onSwitch: (AppEnvironment, String, String) -> Unit,
    onClose: () -> Unit,
) {
    val c = Loore.colors
    var backend by remember { mutableStateOf(localBackend) }
    var frontend by remember { mutableStateOf(localFrontend) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Environment", style = LooreType.dialogTitle, color = c.textPrimary) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                AppEnvironment.entries.forEach { env ->
                    Text(
                        (if (env == current) "● " else "○ ") + env.displayName,
                        style = LooreType.sans(15f),
                        color = if (env == current) c.accent else c.textPrimary,
                        modifier = Modifier.fillMaxWidth().clickable(role = Role.RadioButton) { onSwitch(env, backend, frontend) }.padding(vertical = 8.dp),
                    )
                }
                Text("Local backend", style = LooreType.meta, color = c.textMuted)
                LooreTextField(backend, { backend = it }, AppEnvironment.DEFAULT_LOCAL_BACKEND)
                Text("Local frontend", style = LooreType.meta, color = c.textMuted)
                LooreTextField(frontend, { frontend = it }, AppEnvironment.DEFAULT_LOCAL_FRONTEND)
                Text("Switching signs you out of the current backend.", style = LooreType.meta, color = c.textMuted)
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("Close", style = LooreType.button, color = c.textSecondary) } },
        containerColor = c.bgCard,
    )
}
