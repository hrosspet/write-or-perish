package org.loore.app.feature.thread

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import org.loore.core.model.GleanSourceRow

/**
 * The list of Glean's sources (the iPhone's `GleanSourceList`, in the model
 * picker's look): the name, what is waiting there in a muted line once the
 * server has said, and a check on the one Glean reads.
 */
@Composable
fun GleanSourceMenu(
    open: Boolean,
    sources: List<GleanSourceRow>,
    selected: String?,
    waiting: Map<String, String>?,
    onDismiss: () -> Unit,
    onChoose: (String) -> Unit,
) {
    val c = Loore.colors
    DropdownMenu(expanded = open, onDismissRequest = onDismiss, containerColor = c.bgCard) {
        sources.forEach { source ->
            val chosen = source.key == selected
            DropdownMenuItem(
                text = {
                    Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            source.name, style = LooreType.sans(14f, FontWeight.Normal), maxLines = 1,
                            color = if (chosen) c.textPrimary else c.textSecondary,
                        )
                        waiting?.get(source.key)?.let {
                            Text(it, style = LooreType.sans(12.5f), color = c.textMuted, maxLines = 1)
                        }
                    }
                },
                trailingIcon = if (chosen) {
                    { Text("✓", style = LooreType.sans(14f, FontWeight.Normal), color = c.accent) }
                } else {
                    null
                },
                onClick = { onChoose(source.key) },
                modifier = Modifier.semantics { this.selected = chosen }.testTag("gleanSource.${source.key}"),
            )
        }
    }
}
