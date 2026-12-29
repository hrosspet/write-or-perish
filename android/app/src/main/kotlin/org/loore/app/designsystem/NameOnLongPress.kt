package org.loore.app.designsystem

import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.PlainTooltip
import androidx.compose.material3.Text
import androidx.compose.material3.TooltipAnchorPosition
import androidx.compose.material3.TooltipBox
import androidx.compose.material3.TooltipDefaults
import androidx.compose.material3.rememberTooltipState
import androidx.compose.runtime.Composable

/** An icon button's name, shown above it on a long press. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NameOnLongPress(name: String, content: @Composable () -> Unit) {
    val c = Loore.colors
    TooltipBox(
        positionProvider = TooltipDefaults.rememberTooltipPositionProvider(TooltipAnchorPosition.Above),
        tooltip = {
            PlainTooltip(containerColor = c.bgCard, contentColor = c.textPrimary) { Text(name) }
        },
        state = rememberTooltipState(),
        content = content,
    )
}
