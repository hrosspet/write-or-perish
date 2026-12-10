package org.loore.app.markdown

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.markdown.ContentSegment
import org.loore.core.markdown.ContentSegmenter
import org.loore.core.model.QuoteData
import org.loore.core.model.QuotedExternal

/**
 * A node's content (web `QuotedContent`, `QuotedContentView.swift`): the
 * guidance markers applied, then split on the quote markers and
 * placeholders; each text piece is its own markdown document. With [quotes]
 * (the focal node's `resolve-quotes`), `{quote:N}` is "Quoted from @user"
 * with the entry's first 250 characters, and `{quote_ext:N}` a saved
 * reference's byline, 500 characters and its link out; until they load,
 * "Loading quote…". Without them (cards in lists) a marker is a plain card.
 */
@Composable
fun QuotedContent(
    content: String,
    style: MarkdownStyle,
    onLink: (String) -> Unit,
    shareGuidance: String? = null,
    externalGuidance: String? = null,
    quotes: QuoteData? = null,
) {
    val segments = remember(content, shareGuidance, externalGuidance) {
        ContentSegmenter.segments(ContentSegmenter.applyGuidance(content, shareGuidance, externalGuidance))
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        for (segment in segments) {
            when (segment) {
                is ContentSegment.Text -> if (segment.markdown.isNotBlank()) MarkdownView(segment.markdown, style, onLink)
                is ContentSegment.Quote -> when {
                    quotes == null -> MarkerCard("Quoted entry", "Open") { onLink("/node/${segment.id}") }
                    !quotes.loaded -> Chip("Loading quote…")
                    else -> {
                        val quote = quotes.quotes[segment.id]
                        when {
                            quote == null -> Chip("[Quoted node inaccessible]")
                            quote.deleted -> Chip("[Quoted node deleted]")
                            else -> QuoteCard("Quoted from @${quote.username ?: ""}", quote.excerpt) { onLink("/node/${quote.id}") }
                        }
                    }
                }
                is ContentSegment.ExternalQuote -> when {
                    quotes == null -> MarkerCard("Saved reference", null, null)
                    !quotes.loaded -> Chip("Loading quote…")
                    else -> quotes.external[segment.id]?.let { ExternalCard(it, onLink) } ?: Chip("[Quoted node inaccessible]")
                }
                is ContentSegment.Artifact -> MarkerCard(segment.placeholder.label, null, null)
            }
        }
    }
}

@Composable
private fun Chip(text: String) {
    Text(text, style = LooreType.sans(13f), color = Loore.colors.textMuted, modifier = Modifier.padding(vertical = 4.dp).testTag("quote.chip"))
}

@Composable
private fun QuoteCard(heading: String, text: String, onOpen: () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    Column(
        Modifier.fillMaxWidth().background(c.bgDeep, shape).border(1.dp, c.border, shape)
            .clickable(role = Role.Button, onClick = onOpen).padding(horizontal = 14.dp, vertical = 10.dp).testTag("quote.card"),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(heading, style = LooreType.meta, color = c.accent)
        Text(text, style = LooreType.sans(14f), color = c.textSecondary)
    }
}

/** A saved reference or a gleaning's pick: byline, 500 characters, "Twitter ↗" / "Open original ↗". */
@Composable
private fun ExternalCard(quote: QuotedExternal, onLink: (String) -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    Column(
        Modifier.fillMaxWidth().background(c.bgDeep, shape).border(1.dp, c.border, shape).padding(horizontal = 14.dp, vertical = 10.dp)
            .testTag("quote.external"),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        val (name, handle) = quote.byline
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            name?.let { Text(it, style = LooreType.sans(13.6f, FontWeight.Normal), color = c.textPrimary) }
            handle?.let { Text(it, style = LooreType.sans(13f), color = c.textMuted) }
        }
        if (quote.content.isNotEmpty()) Text(quote.excerpt, style = LooreType.sans(14f), color = c.textSecondary)
        quote.url?.takeIf { it.isNotEmpty() }?.let { url ->
            Text(
                if (quote.isTweet) "Twitter ↗" else "Open original ↗",
                style = LooreType.meta, color = c.accent,
                modifier = Modifier.clickable(role = Role.Button) { onLink(url) },
            )
        }
    }
}

@Composable
private fun MarkerCard(title: String, action: String?, onClick: (() -> Unit)?) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    var m = Modifier.fillMaxWidth().background(c.bgDeep, shape).border(1.dp, c.border, shape)
    if (onClick != null) m = m.clickable(role = Role.Button, onClick = onClick)
    Column(m.padding(horizontal = 14.dp, vertical = 10.dp)) {
        Text(title, style = LooreType.sans(13.6f), color = c.textSecondary)
        if (action != null) Text(action, style = LooreType.meta, color = c.accent)
    }
}
