package org.loore.app.feature.gates

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.markdown.InlineMarkdown
import org.loore.core.net.ApiError
import org.loore.core.state.AppState
import org.loore.core.text.TermsAcceptance
import org.loore.core.text.TermsBlock
import org.loore.core.text.TermsText

/**
 * The blocking Terms screen (`TermsView.swift`; web `TermsModal`): over
 * everything while the accepted terms are out of date. No close; Back does
 * nothing here. "I Agree" → `POST /api/terms/accept` with the version shown
 * (#440); the text is generated from `frontend/src/legal/terms.json`.
 */
@Composable
fun TermsScreen(app: AppState, onLink: (String) -> Unit) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    var accepting by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    BackHandler { }
    Box(
        Modifier
            .fillMaxSize()
            .background(c.dialogBackdrop)
            // Taps on the backdrop do nothing (the card has no close).
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) { }
            .safeDrawingPadding()
            .padding(horizontal = LooreSpacing.sm, vertical = LooreSpacing.md)
            .testTag("terms"),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            Modifier
                .widthIn(max = 800.dp)
                .fillMaxWidth()
                .background(c.bgCard, RoundedCornerShape(LooreRadius.large))
                .border(1.dp, c.border, RoundedCornerShape(LooreRadius.large))
                .verticalScroll(rememberScrollState())
                .padding(LooreSpacing.dialog),
        ) {
            TermsText.blocks.forEach { TermsBlockView(it, onLink) }
            TermsBlockView(TermsBlock.Paragraph(TermsText.ACCEPT_NOTE), onLink)
            error?.let { Text(it, style = LooreType.body, color = c.accent, modifier = Modifier.padding(top = 16.dp).testTag("terms.error")) }
            LooreButton(
                if (accepting) "Processing..." else "I Agree",
                kind = ButtonKind.PRIMARY,
                enabled = !accepting,
                style = LooreType.sans(16f),
                modifier = Modifier.padding(top = 20.dp).testTag("terms.agree"),
                onClick = {
                    if (accepting) return@LooreButton
                    accepting = true
                    error = null
                    scope.launch {
                        try {
                            app.acceptTerms()
                        } catch (e: ApiError) {
                            error = if (TermsAcceptance.isOutdated(e)) TermsAcceptance.OUTDATED_MESSAGE
                            else TermsAcceptance.FAILED_MESSAGE
                        }
                        accepting = false
                    }
                },
            )
        }
    }
}

@Composable
private fun TermsBlockView(block: TermsBlock, onLink: (String) -> Unit) {
    val c = Loore.colors
    val boxShape = RoundedCornerShape(LooreRadius.small)
    when (block) {
        is TermsBlock.Title -> Text(
            block.text, style = LooreType.serif(25.6f), color = c.textPrimary,
            modifier = Modifier.padding(bottom = 12.dp).semantics { heading() },
        )
        is TermsBlock.SummaryBox -> Column(
            Modifier.padding(top = 10.dp).fillMaxWidth().background(c.bgDeep, boxShape).border(1.dp, c.border, boxShape).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(block.title, style = LooreType.sans(17.6f, FontWeight.Bold), color = c.textSecondary)
            block.items.forEachIndexed { i, item ->
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("${i + 1}.", style = LooreType.body, color = c.textSecondary)
                    TermsInline(item, onLink)
                }
            }
        }
        is TermsBlock.QuoteBox -> Column(
            Modifier.padding(top = 10.dp, bottom = 8.dp).fillMaxWidth().background(c.bgDeep, boxShape).border(1.dp, c.border, boxShape).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) { block.paragraphs.forEach { TermsInline(it, onLink) } }
        is TermsBlock.SectionTitle -> Text(
            block.text, style = LooreType.sans(15f, FontWeight.Bold), color = c.textSecondary,
            modifier = Modifier.padding(top = 24.dp, bottom = 8.dp).semantics { heading() },
        )
        is TermsBlock.Subheading -> Text(
            block.text, style = LooreType.sans(15f, FontWeight.Normal), color = c.textSecondary,
            modifier = Modifier.padding(top = 16.dp, bottom = 4.dp),
        )
        is TermsBlock.Paragraph -> TermsInline(block.text, onLink, Modifier.padding(bottom = 8.dp))
        is TermsBlock.Bullets -> Column(Modifier.padding(start = 4.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            block.items.forEach { item ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("•", style = LooreType.body, color = c.textSecondary)
                    TermsInline(item, onLink)
                }
            }
        }
        is TermsBlock.PlainList -> Column(Modifier.padding(start = 12.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            block.items.forEach { TermsInline(it, onLink) }
        }
        is TermsBlock.Table -> Column(Modifier.padding(vertical = 8.dp)) {
            TermsRow(block.header, onLink, isHeader = true, isLast = false)
            block.rows.forEachIndexed { i, row -> TermsRow(row, onLink, isHeader = false, isLast = i == block.rows.size - 1) }
        }
        TermsBlock.Rule -> HairlineDivider(Modifier.padding(vertical = 24.dp))
        is TermsBlock.Footnote -> TermsInline(block.text, onLink, Modifier.padding(bottom = 12.dp), LooreType.sans(13.6f))
    }
}

@Composable
private fun TermsRow(cells: List<String>, onLink: (String) -> Unit, isHeader: Boolean, isLast: Boolean) {
    Column {
        Row(Modifier.padding(vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            cells.forEachIndexed { i, cell ->
                val m = if (i == 0) Modifier.widthIn(max = 140.dp) else Modifier.weight(1f)
                TermsInline(cell, onLink, m, if (isHeader) LooreType.sans(14.7f, FontWeight.Normal) else LooreType.body)
            }
        }
        if (!isLast) HairlineDivider()
    }
}

/** A terms line: inline Markdown with the web's emphasis (bold is weight 400 in text-primary). */
@Composable
private fun TermsInline(text: String, onLink: (String) -> Unit, modifier: Modifier = Modifier, style: TextStyle = LooreType.body) {
    val c = Loore.colors
    InlineMarkdown(
        text,
        style = style.copy(color = c.textSecondary, lineHeight = (style.fontSize.value + 4).sp),
        onLink = onLink,
        modifier = modifier,
        strong = SpanStyle(color = c.textPrimary, fontWeight = FontWeight.Normal),
    )
}
