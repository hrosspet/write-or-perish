package org.loore.app.feature.thread

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.DialogButtons
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.ToolApproval
import org.loore.core.feature.ToolApprovalsModel

/** "N changes wait for your approval · Review" on the thread page. */
@Composable
fun ToolApprovalsLine(model: ToolApprovalsModel) {
    val c = Loore.colors
    val state by model.state.collectAsState()
    val line = state.waitingLine ?: return
    Text(
        buildAnnotatedString {
            append("$line · ")
            withStyle(SpanStyle(color = c.accent)) { append("Review") }
        },
        style = LooreType.sans(13.6f),
        color = c.textSecondary,
        modifier = Modifier.padding(start = 8.dp, top = 10.dp).clickable(role = Role.Button, onClick = model::review)
            .testTag("approvals.line"),
    )
}

/**
 * "Approve changes?" (port of `ToolApprovalDialog`): every waiting call of one
 * reply, each with Reject and Approve, then what it changes; "Later" decides
 * nothing. With [onOpenThread] (the Voice screen) there is no "Later" and no
 * dismissing it (no new turn starts while a call waits, Peter 2026-11-12): the
 * way out is "Open the thread", where the calls wait as before.
 */
@Composable
fun ToolApprovalDialog(model: ToolApprovalsModel, scope: CoroutineScope, onOpenThread: (() -> Unit)? = null) {
    val state by model.state.collectAsState()
    val group = state.shownGroup ?: return
    LooreDialog("Approve changes?", model::later, dismissible = onOpenThread == null, tag = "approvals.dialog") {
        DialogBodyText(group.reason)
        Column(Modifier.heightIn(max = 480.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            group.items.forEach { item ->
                ApprovalItem(item, busy = item.id in state.busy, error = state.errors[item.id]) { approve ->
                    scope.launch { model.decide(item, approve) }
                }
            }
        }
        DialogButtons {
            if (onOpenThread != null) {
                LooreButton("Open the thread", onOpenThread, modifier = Modifier.testTag("approvals.openThread"))
            } else {
                LooreButton("Later", model::later, modifier = Modifier.testTag("approvals.later"))
            }
        }
    }
}

@Composable
private fun ApprovalItem(item: ToolApproval, busy: Boolean, error: String?, onDecide: (Boolean) -> Unit) {
    val c = Loore.colors
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(item.title, style = LooreType.sans(15f, FontWeight.Normal), color = c.textPrimary)
        item.versionNote?.let { Text(it, style = LooreType.meta, color = c.textMuted) }
        item.staleNote?.let { Text(it, style = LooreType.sans(13.1f), color = c.textMuted) }
        error?.let { Text(it, style = LooreType.sans(13.1f), color = c.error) }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            LooreButton("Reject", { onDecide(false) }, enabled = !busy, modifier = Modifier.testTag("approvals.reject.${item.id}"))
            LooreButton("Approve", { onDecide(true) }, kind = ButtonKind.PRIMARY, enabled = !busy && item.canApprove,
                modifier = Modifier.testTag("approvals.approve.${item.id}"))
        }
        if (item.isArtifactWrite) {
            item.fieldChangeLines.forEach { Text(it, style = LooreType.sans(13.1f), color = c.textSecondary) }
            val failure = item.error
            if (!failure.isNullOrEmpty()) {
                Text(failure, style = LooreType.sans(13.1f), color = c.accent)
            } else if (item.lines.isNotEmpty()) {
                DiffLines(item.lines)
            }
        } else if (!item.stale && !item.proposalText.isNullOrEmpty()) {
            Text(
                item.proposalText ?: "",
                style = LooreType.sans(13.6f),
                color = c.textSecondary,
                modifier = Modifier.fillMaxWidth().border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)).padding(10.dp),
            )
        }
    }
}

/** The artifact's line diff: added lines marked "+", removed "−", unchanged plain. */
@Composable
private fun DiffLines(lines: List<ToolApproval.Line>) {
    val c = Loore.colors
    Column(Modifier.fillMaxWidth().border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)).padding(8.dp)) {
        lines.forEach { line ->
            val (mark, color, background) = when (line.type) {
                "add" -> Triple("+ ", c.success, c.success.copy(alpha = 0.08f))
                "del" -> Triple("− ", c.error, c.error.copy(alpha = 0.08f))
                else -> Triple("  ", c.textMuted, c.bgCard)
            }
            Text(mark + line.text, style = LooreType.sans(12.8f), color = color, modifier = Modifier.fillMaxWidth().background(background))
        }
    }
}
