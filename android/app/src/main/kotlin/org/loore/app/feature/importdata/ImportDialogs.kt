package org.loore.app.feature.importdata

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.RadioButton
import androidx.compose.material3.RadioButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.write.PrivacySelector
import org.loore.core.feature.ClipperTokenCopy
import org.loore.core.feature.ImportAnalysis
import org.loore.core.feature.ImportKind
import org.loore.core.feature.ImportModel
import org.loore.core.feature.ImportResult
import org.loore.core.feature.ProfileRebuildQuestion
import org.loore.core.model.PrivacyLevel
import org.loore.core.text.JsText

/**
 * One dialog at a time, chosen as the iPhone's single presenter chooses:
 * "Import Finished" first, then the deleted-content question, then the
 * confirm dialog. [onOpenEntry] opens a one-file import's entry once the
 * result has closed.
 */
@Composable
internal fun ImportDialogs(model: ImportModel, s: ImportModel.State, onOpenEntry: (Int) -> Unit = {}) {
    val result = s.result
    val deleted = s.deletedMatches
    val analysis = s.analysis
    when {
        result != null -> ImportFinishedDialog(
            result, s.rebuildAnswer,
            onRebuild = { yes -> model.launch { answerRebuild(yes) } },
            onOpenEntry = { id ->
                model.launch {
                    acknowledgeResult()
                    onOpenEntry(id)
                }
            },
            onOK = { model.launch { acknowledgeResult() } },
        )
        deleted != null && analysis != null -> DeletedContentDialog(deleted) { choice -> model.launch { resolveDeleted(choice) } }
        analysis != null -> ConfirmImportDialog(model, s, analysis)
    }
}

@Composable
private fun FieldLabel(text: String) = Text(text.uppercase(), style = LooreType.eyebrow, color = Loore.colors.textMuted)

/** "Confirm Import" / "Confirm Claude Import" / "Confirm ChatGPT Import" / "Confirm Twitter Import". */
@Composable
private fun ConfirmImportDialog(model: ImportModel, s: ImportModel.State, analysis: ImportAnalysis) {
    val c = Loore.colors
    // Not closed by Back or a tap outside: the analysis would be lost with it (the iPhone's dialog has no backdrop close either).
    LooreDialog(analysis.kind.confirmTitle, onDismiss = {}, dismissible = false, tag = "import.confirmDialog") {
        // One document: the number of tokens, privacy and AI usage only (Peter, 2026-12-15); it is one
        // entry, so no Import Type or Date Ordering.
        val single = s.singleDocument
        Summary(analysis, analysis.kind == ImportKind.COMMUNITY_ARCHIVE || s.includeReplies, single)
        if (analysis.kind == ImportKind.MARKDOWN && !single) DocumentLines(analysis)
        // The archive file only: one's own tweets from the Community Archive always include replies
        // (Peter, 2026-12-18).
        if (analysis.kind == ImportKind.TWITTER) {
            Row(
                Modifier.fillMaxWidth()
                    .toggleable(s.includeReplies, enabled = !s.busy, role = Role.Checkbox, onValueChange = model::setIncludeReplies)
                    .testTag("import.includeReplies"),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Checkbox(s.includeReplies, onCheckedChange = null, enabled = !s.busy,
                    colors = CheckboxDefaults.colors(checkedColor = c.accent, uncheckedColor = c.textMuted, checkmarkColor = c.bgDeep))
                Text("Include replies (${analysis.replyCount})", style = LooreType.sans(14.4f), color = c.textSecondary)
            }
        }
        if ((analysis.kind == ImportKind.MARKDOWN && !single) || analysis.kind.isTweets) {
            val twitter = analysis.kind.isTweets
            RadioGroup(
                "Import Type", s.importType, !s.busy, model::setImportType,
                listOf(
                    "separate_nodes" to if (twitter) "Import as separate top-level nodes (one node per tweet)"
                    else "Import as separate top-level nodes (one thread per file)",
                    "single_thread" to if (twitter) "Import as a single thread (all tweets connected sequentially)"
                    else "Import as a single thread (all files connected sequentially)",
                ),
                tag = "import.type",
            )
            if (!twitter) {
                RadioGroup(
                    "Date Ordering", s.dateOrdering, !s.busy, model::setDateOrdering,
                    listOf("modified" to "Order by modification date", "created" to "Order by creation date"),
                    tag = "import.dateOrdering",
                )
            }
        }
        // Privacy is not a choice for imports (#677): the line in its place; the value shown for AI usage is the value sent.
        PrivacySelector(
            privacy = PrivacyLevel.PRIVATE, aiUsage = s.aiUsage, onPrivacy = {}, onAIUsage = model::setAIUsage,
            enabled = !s.busy, privacyNote = ImportModel.PRIVACY_NOTE,
        )
        s.error?.let { Text(it, style = LooreType.sans(13.6f), color = c.accent, modifier = Modifier.testTag("import.dialogError")) }
        FlowRow(
            Modifier.padding(top = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            if (s.busy) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.border(1.dp, c.accent, RoundedCornerShape(LooreRadius.control)).padding(vertical = 10.dp, horizontal = 20.dp)
                        .semantics(mergeDescendants = true) {}.testTag("import.confirm")) {
                    CircularProgressIndicator(Modifier.size(12.dp), color = c.accent, strokeWidth = 1.5.dp)
                    Text(progressLabel(analysis.kind, s.progress), style = LooreType.button, color = c.accent)
                }
            } else {
                LooreButton("Confirm Import", { model.launch { confirm() } }, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("import.confirm"))
            }
            if (s.pollingTask) {
                // The import is queued on the server: closing only stops watching it.
                LooreButton("Close", model::closeWhilePolling, modifier = Modifier.testTag("import.closePolling"))
            } else {
                LooreButton("Cancel", model::cancel, enabled = !s.busy, modifier = Modifier.testTag("import.cancel"))
            }
        }
    }
}

internal fun progressLabel(kind: ImportKind, progress: ImportModel.Progress?): String {
    if (progress == null || progress.total <= 0) return "Importing…"
    return when (kind) {
        ImportKind.TWITTER, ImportKind.COMMUNITY_ARCHIVE -> "Importing… ${progress.done} / ${progress.total}"
        ImportKind.CLAUDE, ImportKind.CHATGPT -> "Importing… ${JsText.localeNumber(progress.done)} of ${JsText.localeNumber(progress.total)} messages"
        ImportKind.MARKDOWN -> "Importing…"
    }
}

/**
 * Own tweets from the Community Archive (A.184), after the read line: how many
 * are new, what happens to those already in Loore, the prepared tweets after a
 * no to "Start from your tweets", and when the read did not cover everything.
 * Replies are always imported, so the counts include them.
 */
private fun ownTweetsLines(analysis: ImportAnalysis): List<AnnotatedString> {
    if (analysis.kind != ImportKind.COMMUNITY_ARCHIVE) return emptyList()
    return listOfNotNull(
        analysis.newLine,
        analysis.inLooreLine,
        analysis.withheldLine,
        analysis.repliesLine,
        if (analysis.capped) analysis.capLine else null,
    ).map(::AnnotatedString)
}

/**
 * A zip of Markdown and Word files' lines after the counts (web `ImportData`):
 * the files the server left out, one line per message. (A PDF is always one
 * file, imported without this dialog.)
 */
@Composable
private fun DocumentLines(analysis: ImportAnalysis) {
    val c = Loore.colors
    val leftOut = analysis.leftOutLines
    if (leftOut.isEmpty()) return
    Column(Modifier.testTag("import.leftOut"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(ImportModel.LEFT_OUT, style = LooreType.sans(14.4f), color = c.textSecondary)
        leftOut.forEach { Text("• $it", style = LooreType.sans(14.4f), color = c.textSecondary) }
    }
}

/** The counts the analyze found, with the numbers in medium weight. */
@Composable
private fun Summary(analysis: ImportAnalysis, includeReplies: Boolean, singleDocument: Boolean = false) {
    val c = Loore.colors
    fun line(build: AnnotatedString.Builder.() -> Unit) = buildAnnotatedString(build)
    fun AnnotatedString.Builder.bold(n: Int) = withStyle(SpanStyle(fontWeight = FontWeight.Medium, color = c.textPrimary)) { append(JsText.localeNumber(n)) }
    val lines: List<AnnotatedString> = when (analysis.kind) {
        ImportKind.MARKDOWN -> listOfNotNull(
            if (singleDocument) {
                null
            } else {
                line {
                    append("Found "); bold(analysis.totalFiles)
                    append(" document${if (analysis.totalFiles == 1) "" else "s"} (${JsText.localeNumber(analysis.totalSize)} bytes)")
                }
            },
            line { append("Estimated tokens: "); bold(analysis.totalTokens) },
        )
        ImportKind.CLAUDE, ImportKind.CHATGPT -> listOf(
            line { append("Found "); bold(analysis.totalConversations); append(" conversation(s) with "); bold(analysis.totalMessages); append(" messages") },
            line { append("Estimated tokens: "); bold(analysis.totalTokens) },
            AnnotatedString("Each conversation will be imported as a separate thread."),
        ) + analysis.notices.map(::AnnotatedString)
        ImportKind.TWITTER, ImportKind.COMMUNITY_ARCHIVE -> listOfNotNull(
            if (analysis.kind == ImportKind.COMMUNITY_ARCHIVE) {
                AnnotatedString(analysis.readLine)
            } else {
                line { append("Found "); bold(analysis.totalTweets); append(" tweets (${analysis.originalCount} original, ${analysis.replyCount} replies)") }
            },
        ) + ownTweetsLines(analysis) + listOfNotNull(
            if (analysis.skippedRetweets > 0) AnnotatedString("Skipped ${analysis.skippedRetweets} retweets") else null,
            line {
                append("Estimated tokens: ")
                bold(if (includeReplies) analysis.totalTokens else analysis.originalTokens)
                append(" (${if (includeReplies) analysis.totalTweets else analysis.originalCount} tweets)")
            },
        )
    }
    Column(Modifier.testTag("import.summary"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        lines.forEach { Text(it, style = LooreType.sans(14.4f), color = c.textSecondary) }
    }
}

@Composable
private fun RadioGroup(label: String, selected: String, enabled: Boolean, onSelect: (String) -> Unit, options: List<Pair<String, String>>, tag: String) {
    val c = Loore.colors
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        FieldLabel(label)
        options.forEach { (value, title) ->
            Row(
                Modifier.fillMaxWidth()
                    .selectable(selected == value, enabled = enabled, role = Role.RadioButton) { onSelect(value) }
                    .testTag("$tag.$value"),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                RadioButton(selected == value, onClick = null, enabled = enabled,
                    colors = RadioButtonDefaults.colors(selectedColor = c.accent, unselectedColor = c.textMuted))
                Text(title, style = LooreType.sans(14.4f), color = c.textSecondary)
            }
        }
    }
}

/** "Previously Deleted Content" (409 `deleted_content_matches`). */
@Composable
private fun DeletedContentDialog(count: Int, onChoice: (String?) -> Unit) {
    val c = Loore.colors
    val many = count != 1
    LooreDialog("Previously Deleted Content", onDismiss = {}, dismissible = false, tag = "import.deletedDialog") {
        Text(
            buildAnnotatedString {
                withStyle(SpanStyle(fontWeight = FontWeight.Medium, color = c.textPrimary)) { append("$count") }
                append(" message${if (many) "s" else ""} in this import ${if (many) "match" else "matches"} content you previously deleted. ")
                append("Restore ${if (many) "them" else "it"}, or keep ${if (many) "them" else "it"} deleted?")
            },
            style = LooreType.body, color = c.textSecondary,
        )
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LooreButton("Restore deleted content", { onChoice("restore") }, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("import.restoreDeleted"))
            LooreButton("Keep it deleted", { onChoice("skip") }, modifier = Modifier.testTag("import.keepDeleted"))
            LooreButton("Cancel import", { onChoice(null) }, kind = ButtonKind.QUIET, modifier = Modifier.testTag("import.cancelDeleted"))
        }
    }
}

/**
 * "Import Finished" with the big serif numbers and the notes, the rebuild question when the server asks it
 * (#625), and for one file's import "Open the entry" (web: the result's link to it).
 */
@Composable
private fun ImportFinishedDialog(
    result: ImportResult,
    answer: ImportModel.RebuildAnswer?,
    onRebuild: (Boolean) -> Unit,
    onOpenEntry: (Int) -> Unit,
    onOK: () -> Unit,
) {
    val c = Loore.colors
    // A tap outside is OK, as on the iPhone.
    LooreDialog("Import Finished", onDismiss = onOK, tag = "import.finishedDialog") {
        FlowRow(Modifier.testTag("import.finished"), horizontalArrangement = Arrangement.spacedBy(28.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            result.stats.forEach { stat ->
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(JsText.localeNumber(stat.value), style = LooreType.serif(35.2f), color = if (stat.highlight) c.accent else c.textPrimary)
                    Text(stat.label.uppercase(), style = LooreType.sans(11.2f, FontWeight.Normal).copy(letterSpacing = LooreType.tracking(1.1f, 11.2f)),
                        color = c.textMuted)
                }
            }
        }
        result.notes.forEach { Text(it, style = LooreType.sans(13.6f), color = c.textMuted) }
        result.rebuildQuestion?.let { RebuildQuestion(it, answer, onRebuild) }
        val entryId = result.entryId
        if (entryId != null) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                LooreButton("Open the entry", { onOpenEntry(entryId) }, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("import.openEntry"))
                LooreButton("OK", onOK, modifier = Modifier.testTag("import.ok"))
            }
        } else {
            LooreButton("OK", onOK, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("import.ok"))
        }
    }
}

/** Two equal answers, nothing preselected (as the web's question). */
@Composable
private fun RebuildQuestion(question: ProfileRebuildQuestion, answer: ImportModel.RebuildAnswer?, onRebuild: (Boolean) -> Unit) {
    val c = Loore.colors
    Column(Modifier.testTag("import.rebuildQuestion"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        HairlineDivider()
        Text(ProfileRebuildQuestion.TITLE, style = LooreType.serif(19f), color = c.textPrimary)
        val status: String? = when (answer) {
            ImportModel.RebuildAnswer.Rebuilding -> question.savedYes
            ImportModel.RebuildAnswer.Kept -> ProfileRebuildQuestion.SAVED_NO
            is ImportModel.RebuildAnswer.Skipped -> answer.message
            else -> null
        }
        if (status != null) {
            Text(status, style = LooreType.sans(14.4f), color = c.textSecondary)
            return@Column
        }
        question.lines.forEach { Text(it, style = LooreType.sans(14.4f), color = c.textSecondary) }
        val sending = answer == ImportModel.RebuildAnswer.Sending
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LooreButton(if (sending) "Starting…" else ProfileRebuildQuestion.YES, { onRebuild(true) }, enabled = !sending,
                modifier = Modifier.testTag("import.rebuildYes"))
            LooreButton(ProfileRebuildQuestion.NO, { onRebuild(false) }, enabled = !sending, modifier = Modifier.testTag("import.rebuildNo"))
        }
        if (answer is ImportModel.RebuildAnswer.Failed) Text(answer.message, style = LooreType.sans(13.6f), color = c.accent)
    }
}

/**
 * The one moment a clipper token's plaintext is on screen (web
 * `NewTokenDialog`): not closed by Back or a tap outside; tap the token to copy it.
 */
@Composable
internal fun NewTokenDialog(token: String, onClose: () -> Unit) {
    val c = Loore.colors
    val context = LocalContext.current
    var copied by rememberSaveable { mutableStateOf(false) }
    // Stays true after the first tap, so the line about the copy can be read.
    var wasCopied by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(1_500)
            copied = false
        }
    }
    LooreDialog("Your clipper token", onDismiss = {}, dismissible = false, tag = "token.dialog") {
        DialogBodyText(
            "Paste it into the extension's options now. It is shown only this once: Loore keeps just a fingerprint of it, " +
                "so after you close this there is no way to see it again. If it gets lost, revoke it and create another.",
        )
        val shape = RoundedCornerShape(LooreRadius.control)
        Row(
            Modifier.fillMaxWidth().background(c.bgInput, shape).border(1.dp, c.border, shape)
                .clickable(role = Role.Button) {
                    ClipperClipboard.copy(context, token)
                    copied = true
                    wasCopied = true
                }
                .semantics { contentDescription = "Copy token to clipboard" }
                .padding(12.dp)
                .testTag("token.copy"),
            verticalAlignment = Alignment.Top,
        ) {
            Text(token, style = LooreType.sans(13f).copy(fontFamily = FontFamily.Monospace), color = c.textPrimary, modifier = Modifier.weight(1f))
            Text(if (copied) "✓" else "⧉", style = LooreType.sans(13f), color = if (copied) c.success else c.textMuted, modifier = Modifier.padding(start = 8.dp))
        }
        // A live region: TalkBack reads the line when the copy changes it (the iPhone posts an announcement).
        Text(if (wasCopied) ClipperTokenCopy.COPIED_TEXT else ClipperTokenCopy.TAP_TO_COPY, style = LooreType.sans(12.5f), color = c.textMuted,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }.testTag("token.copyLine"))
        Column(Modifier.testTag("token.done")) {
            ChoiceButton("Done, I've saved it", "Closes this for good.", accent = true, onClick = onClose)
        }
    }
}
