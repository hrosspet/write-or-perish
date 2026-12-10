package org.loore.app.markdown

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.markdown.ContentSegment
import org.loore.core.markdown.ContentSegmenter

/**
 * A node's content (web `QuotedContent`): the guidance markers applied, then
 * split on the quote markers and placeholders; each text piece is its own
 * markdown document. In this build a quoted entry is a card that opens it,
 * and a saved reference or a system prompt's artifact is named by a line;
 * the resolved quote cards come with the full renderer.
 */
@Composable
fun QuotedContent(
    content: String,
    style: MarkdownStyle,
    onLink: (String) -> Unit,
    shareGuidance: String? = null,
    externalGuidance: String? = null,
) {
    val segments = remember(content, shareGuidance, externalGuidance) {
        ContentSegmenter.segments(ContentSegmenter.applyGuidance(content, shareGuidance, externalGuidance))
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        for (segment in segments) {
            when (segment) {
                is ContentSegment.Text -> if (segment.markdown.isNotBlank()) MarkdownView(segment.markdown, style, onLink)
                is ContentSegment.Quote -> MarkerCard("Quoted entry", "Open") { onLink("/node/${segment.id}") }
                is ContentSegment.ExternalQuote -> MarkerCard("Saved reference", null, null)
                is ContentSegment.Artifact -> MarkerCard(segment.placeholder.label, null, null)
            }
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
