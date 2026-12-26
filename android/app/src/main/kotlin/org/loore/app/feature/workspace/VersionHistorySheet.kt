package org.loore.app.feature.workspace

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.ErrorLine
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreColors
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.RevertQuestion
import org.loore.core.feature.VersionHistorySource
import org.loore.core.feature.VersionLabels
import org.loore.core.feature.VersionSummary
import org.loore.core.net.ApiError
import org.loore.core.state.AppState
import org.loore.core.text.LineDiff
import org.loore.core.text.VersionDiff

/**
 * The version history as a sheet (port of `VersionHistorySheet.swift`): the
 * versions, newest first, and per version its changes against the next older
 * one (Changes / Full text) and "Revert to this version". [onReverted] runs
 * after a revert; the sheet then closes.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun VersionHistorySheet(app: AppState, source: VersionHistorySource, onClose: () -> Unit, onReverted: () -> Unit = {}) {
    val c = Loore.colors
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var versions by remember { mutableStateOf<List<VersionSummary>>(emptyList()) }
    var loading by remember { mutableStateOf(true) }
    var failed by remember { mutableStateOf(false) }
    var open by remember { mutableStateOf<VersionSummary?>(null) }
    var attempt by remember { mutableStateOf(0) }
    LaunchedEffect(attempt) {
        loading = true
        try {
            versions = source.loadVersions()
            failed = false
        } catch (e: ApiError) {
            failed = true
        }
        loading = false
    }
    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheetState, containerColor = c.bgSurface) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding()
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp).testTag("versionHistory"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            val version = open
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (version != null) LooreButton("Back", { open = null }, kind = ButtonKind.QUIET)
                Text(
                    if (version != null) "v${version.versionNumber}" else source.title,
                    style = LooreType.serif(22f), color = c.textPrimary,
                    modifier = Modifier.weight(1f).padding(horizontal = 8.dp).semantics { heading() },
                )
                LooreButton("Close", onClose, kind = ButtonKind.QUIET)
            }
            when {
                version != null -> {
                    BackHandler { open = null }
                    VersionDetail(app, source, versions, version, onReverted = {
                        onReverted()
                        onClose()
                    })
                }
                loading && versions.isEmpty() -> LoadingLine()
                failed && versions.isEmpty() -> ErrorLine("Couldn't load the history.") { attempt += 1 }
                else -> versions.forEachIndexed { index, v ->
                    Column(
                        Modifier.fillMaxWidth().clickable(role = Role.Button) { open = v }.padding(vertical = 10.dp)
                            .testTag("versionHistory.v${v.versionNumber}"),
                    ) {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text("v${v.versionNumber}", style = LooreType.sans(14.4f), color = c.textPrimary)
                            if (index == 0) Text("current", style = LooreType.sans(11f), color = c.accent)
                        }
                        Text(VersionLabels.secondLine(v), style = LooreType.sans(12f), color = c.textMuted)
                    }
                    Box(Modifier.fillMaxWidth().height(1.dp).background(c.border))
                }
            }
        }
    }
}

/** One version: Changes / Full text against the next older one, and Revert (not on the current version). */
@Composable
private fun VersionDetail(app: AppState, source: VersionHistorySource, versions: List<VersionSummary>, version: VersionSummary, onReverted: () -> Unit) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val index = versions.indexOf(version).coerceAtLeast(0)
    val isOldest = index == versions.size - 1
    val older = versions.getOrNull(index + 1)
    var content by remember(version) { mutableStateOf<String?>(null) }
    var diff by remember(version) { mutableStateOf<VersionDiff?>(null) }
    var full by remember(version) { mutableStateOf(false) }
    var reverting by remember { mutableStateOf(false) }
    var asking by remember(version) { mutableStateOf(false) }
    LaunchedEffect(version) {
        val mine = async { runCatching { source.loadContent(version) }.getOrNull() }
        val theirs = async { older?.let { o -> runCatching { source.loadContent(o) }.getOrNull() } }
        val a = mine.await()
        val b = theirs.await()
        content = a
        if (a != null && b != null && !isOldest) {
            // An LCS over up to 1,500 lines: off the main thread, once.
            val computed = withContext(Dispatchers.Default) { VersionDiff(b, a) }
            diff = computed
            full = computed.isHeavyRewrite
        }
    }
    val revert = source.revert
    val revertable = revert != null && index > 0
    val d = diff
    if (d != null || isOldest || revertable) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            if (d != null) {
                ModeTab("Changes (${d.changedCount})", !full) { full = false }
                ModeTab("Full text", full) { full = true }
            }
            if (isOldest) Text("Initial version", style = LooreType.sans(12f), color = c.textMuted)
            Spacer(Modifier.weight(1f))
            if (revertable && revert != null) {
                LooreButton(if (reverting) "Reverting…" else "Revert to this version", {
                    if (!reverting) asking = true
                }, enabled = !reverting, modifier = Modifier.testTag("versionHistory.revert"))
            }
        }
    }
    if (asking && revert != null) {
        val question = RevertQuestion.of(version, source.documentName, source.title)
        LooreDialog(
            question.title, onDismiss = { asking = false }, tag = "revertQuestion",
            // Lining figures: the serif's old figures make "v1" read as "vi".
            titleStyle = LooreType.dialogTitle.copy(fontFeatureSettings = "lnum"),
        ) {
            DialogBodyText(question.message)
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                ChoiceButton(RevertQuestion.CONFIRM, accent = true) {
                    // One yes, one revert: a second press finds the question closed.
                    if (!asking || reverting) return@ChoiceButton
                    asking = false
                    reverting = true
                    scope.launch {
                        try {
                            revert(version)
                            onReverted()
                        } catch (e: ApiError) {
                            app.toasts.show(e.userMessage("Couldn't revert."))
                        }
                        reverting = false
                    }
                }
                ChoiceButton(RevertQuestion.CANCEL) { asking = false }
            }
        }
    }
    val text = content
    when {
        text == null -> Text("Loading...", style = LooreType.sans(12.8f), color = c.textMuted)
        !full && d != null -> DiffRows(d)
        else -> SelectionContainer { Text(text, style = LooreType.sans(12.8f), color = c.textSecondary) }
    }
}

@Composable
private fun ModeTab(title: String, selected: Boolean, onClick: () -> Unit) {
    val c = Loore.colors
    Column(Modifier.clickable(role = Role.Tab, onClick = onClick).padding(vertical = 6.dp)) {
        Text(title, style = LooreType.sans(12.8f), color = if (selected) c.textPrimary else c.textMuted)
        Box(Modifier.fillMaxWidth().height(1.dp).background(if (selected) c.accent else Color.Transparent))
    }
}

/** The diff rows: added lines on a success tint, deleted lines struck through on an error tint, folds as "⋯ n unchanged lines ⋯". */
@Composable
private fun DiffRows(diff: VersionDiff) {
    val c = Loore.colors
    if (diff.hasNoChanges) {
        Text("No changes from the previous version.", style = LooreType.sans(12.8f), color = c.textMuted)
        return
    }
    SelectionContainer {
        Column {
            diff.rows.forEach { row ->
                when (row) {
                    is LineDiff.Row.Skip -> Text(
                        LineDiff.skipLabel(row.count), style = LooreType.sans(11.5f), color = c.textMuted,
                        modifier = Modifier.padding(vertical = 6.dp),
                    )
                    is LineDiff.Row.Line -> Text(
                        lineText(row.op, c), style = LooreType.sans(12.8f),
                        modifier = Modifier.fillMaxWidth()
                            .background(
                                when (row.op.type) {
                                    LineDiff.Kind.ADD -> c.success.copy(alpha = 0.12f)
                                    LineDiff.Kind.DEL -> c.error.copy(alpha = 0.10f)
                                    LineDiff.Kind.SAME -> Color.Transparent
                                },
                            )
                            .semantics {
                                contentDescription = when (row.op.type) {
                                    LineDiff.Kind.ADD -> "Added: "
                                    LineDiff.Kind.DEL -> "Removed: "
                                    LineDiff.Kind.SAME -> ""
                                } + row.op.text
                            }
                            .padding(horizontal = 6.dp, vertical = 2.dp),
                    )
                }
            }
        }
    }
}

/** The line as styled runs (word segments when the refine kept them). */
private fun lineText(op: LineDiff.Op, c: LooreColors): AnnotatedString = buildAnnotatedString {
    val base = if (op.type == LineDiff.Kind.ADD) c.textPrimary else c.textMuted
    val segments = op.segments
    if (segments == null) {
        withStyle(SpanStyle(color = base, textDecoration = if (op.type == LineDiff.Kind.DEL) TextDecoration.LineThrough else null)) {
            append(op.text.ifEmpty { " " })
        }
        return@buildAnnotatedString
    }
    segments.forEach { segment ->
        val style = when {
            !segment.changed -> SpanStyle(color = base)
            op.type == LineDiff.Kind.ADD -> SpanStyle(color = base, background = c.success.copy(alpha = 0.32f))
            op.type == LineDiff.Kind.DEL -> SpanStyle(color = base, background = c.error.copy(alpha = 0.28f), textDecoration = TextDecoration.LineThrough)
            else -> SpanStyle(color = base)
        }
        withStyle(style) { append(segment.text) }
    }
}
