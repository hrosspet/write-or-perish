package org.loore.app.designsystem

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.border
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties

/**
 * The dialog card (`LooreDialogCard`): a serif title over a card on a
 * darkened backdrop, its body, then its choices. Back or a tap outside
 * cancels unless [dismissible] is false.
 */
@Composable
fun LooreDialog(
    title: String,
    onDismiss: () -> Unit,
    dismissible: Boolean = true,
    tag: String = "dialog",
    titleStyle: TextStyle = LooreType.dialogTitle,
    content: @Composable ColumnScope.() -> Unit,
) {
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(
            dismissOnBackPress = dismissible, dismissOnClickOutside = dismissible, usePlatformDefaultWidth = false,
        ),
    ) {
        Column(
            Modifier
                .padding(24.dp)
                .widthIn(max = 460.dp)
                .fillMaxWidth()
                .looreCard(LooreRadius.card)
                .verticalScroll(rememberScrollState())
                .padding(24.dp)
                .testTag(tag),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text(title, style = titleStyle, color = Loore.colors.textPrimary, modifier = Modifier.semantics { heading() })
            content()
        }
    }
}

@Composable
fun DialogBodyText(text: String) {
    Text(text, style = LooreType.sans(14.4f), color = Loore.colors.textSecondary)
}

/** A full-width choice in a dialog: its title and, under it, what it does. Accent marks the one that removes or publishes. */
@Composable
fun ChoiceButton(title: String, subtitle: String? = null, accent: Boolean = false, enabled: Boolean = true, onClick: () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.control)
    Column(
        Modifier
            .fillMaxWidth()
            .border(1.dp, if (accent) c.accent else c.border, shape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(vertical = 10.dp, horizontal = 14.dp),
    ) {
        Text(title, style = LooreType.sans(14.4f, FontWeight.Normal), color = if (accent) c.accent else c.textPrimary)
        if (subtitle != null) {
            Spacer(Modifier.height(2.dp))
            Text(subtitle, style = LooreType.sans(12.5f), color = c.textMuted)
        }
    }
}

/** Two buttons side by side at a dialog's foot (Cancel and the action). */
@Composable
fun DialogButtons(content: @Composable () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(12.dp, androidx.compose.ui.Alignment.End)) {
        content()
    }
}
