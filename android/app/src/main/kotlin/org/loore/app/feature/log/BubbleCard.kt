package org.loore.app.feature.log

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTag
import org.loore.app.designsystem.LooreType
import org.loore.core.model.LogCard
import org.loore.core.text.BubblePreview
import org.loore.core.text.LooreDateFormat

/** What a card shows, from any node shape (`BubbleData`); the Log's cards for now. */
data class BubbleData(
    val id: Int,
    val content: String? = null,
    val preview: String? = null,
    val threadName: String? = null,
    val deleted: Boolean = false,
    val inaccessible: Boolean = false,
    val username: String = "",
    val llmModel: String? = null,
    /** A message Loore prepared: labelled "Loore" (`by_loore`). */
    val byLoore: Boolean = false,
    val humanOwnerUsername: String? = null,
    val origin: String? = null,
    val createdAt: java.time.Instant? = null,
    val childCount: Int = 0,
    val pinned: Boolean = false,
    val promptKey: String? = null,
    val hasOriginalAudio: Boolean = false,
    val isPublic: Boolean = false,
    /** "No other user sees this reply": the owner's private AI reply under a node others can read. */
    val privateReplyNote: Boolean = false,
) {
    val text: String?
        get() = (content ?: preview)?.let(BubblePreview::stripQuoteMarkers)
            // An errand's heading over its offer or its result (A.240): the sentence stays.
            ?.let { if (llmModel.isNullOrEmpty()) it else BubblePreview.withoutErrandHeading(it) }
    val isPlaceholder: Boolean get() = deleted || inaccessible

    /** Model id for AI replies; "model · via human" on public nodes. A message Loore prepared is "Loore". */
    val displayName: String
        get() {
            val model = if (byLoore) "Loore" else llmModel
            if (!model.isNullOrEmpty()) {
                return if (isPublic && !humanOwnerUsername.isNullOrEmpty()) "$model · via $humanOwnerUsername" else model
            }
            return username
        }

    companion object {
        fun of(card: LogCard) = BubbleData(
            id = card.id, preview = card.preview, threadName = card.threadName, username = card.username,
            llmModel = card.llmModel, byLoore = card.byLoore, humanOwnerUsername = card.humanOwnerUsername, origin = card.origin,
            createdAt = card.createdAt, childCount = card.childCount, pinned = card.pinnedAt != null,
            promptKey = card.promptKey, hasOriginalAudio = card.hasOriginalAudio,
        )
    }
}

/** One kebab menu entry. */
data class BubbleAction(val label: String, val destructive: Boolean = false, val action: () -> Unit)

/**
 * A non-focal card (web `Bubble`, `Bubble.swift`): title (first line or the
 * thread's name), two lines of body, the footer (author, via, date,
 * replies) and the tags; a tap opens it, the kebab holds its actions.
 */
@Composable
fun BubbleCard(
    data: BubbleData,
    onOpen: () -> Unit,
    actions: List<BubbleAction> = emptyList(),
    severalGleanSources: Boolean = false,
) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.card)
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Column(
            Modifier
                .weight(1f)
                .background(c.bgCard, shape)
                .border(1.dp, c.border, shape)
                .clickable(enabled = !data.isPlaceholder, role = Role.Button, onClick = onOpen)
                .padding(vertical = LooreSpacing.cardVertical, horizontal = LooreSpacing.cardHorizontal),
        ) {
            when {
                data.deleted -> PlaceholderLine("[Node deleted]")
                data.inaccessible -> PlaceholderLine("[Node inaccessible]")
                else -> {
                    val preview = BubblePreview.display(data.text, data.threadName)
                    val body = BubblePreview.cardBody(preview.body)
                    Text(
                        BubblePreview.cardHeading(preview.heading),
                        style = LooreType.sans(16f, FontWeight.Normal),
                        color = c.textPrimary,
                        modifier = Modifier.fillMaxWidth().padding(bottom = if (body.isEmpty()) 0.dp else 9.6.dp),
                    )
                    if (body.isNotEmpty()) {
                        Text(
                            body,
                            style = LooreType.sans(14.7f).copy(lineHeight = 24.sp),
                            color = c.textSecondary,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
            if (!data.inaccessible) FooterRow(data, severalGleanSources)
            if (data.privateReplyNote) {
                Text(
                    org.loore.core.model.SharedThread.PRIVATE_REPLY_NOTE,
                    style = LooreType.meta,
                    color = c.textMuted,
                    modifier = Modifier.padding(top = 6.dp),
                )
            }
        }
        if (!data.isPlaceholder && actions.isNotEmpty()) KebabMenu(actions) else Box(Modifier.width(26.dp))
    }
}

@Composable
private fun PlaceholderLine(text: String) {
    Text(text, style = LooreType.sans(15.2f, FontWeight.Normal, italic = true), color = Loore.colors.textMuted, modifier = Modifier.padding(bottom = 9.6.dp))
}

/** Footer left, tags right; on a narrow card the tags wrap below. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun FooterRow(data: BubbleData, severalGleanSources: Boolean) {
    val c = Loore.colors
    FlowRow(
        Modifier.fillMaxWidth().padding(top = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        val meta = LooreType.meta
        Text(data.displayName, style = meta, color = c.textMuted, maxLines = 1)
        if (!data.origin.isNullOrEmpty()) {
            Dot()
            Text("via ${data.origin}", style = meta, color = c.textMuted, maxLines = 1,
                modifier = Modifier.semantics { contentDescription = "Imported from ${data.origin}" })
        }
        Dot()
        Text(LooreDateFormat.dateTime(data.createdAt), style = meta, color = c.textMuted, maxLines = 1)
        Dot()
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
            modifier = Modifier.semantics(mergeDescendants = true) {
                contentDescription = if (data.childCount == 1) "1 reply" else "${data.childCount} replies"
            },
        ) {
            Icon(LooreGlyphs.replies, contentDescription = null, tint = c.textMuted, modifier = Modifier.size(14.dp))
            if (data.childCount > 0) Text("${data.childCount}", style = meta, color = c.textMuted)
        }
        if (!data.isPlaceholder) {
            Box(Modifier.weight(1f))
            if (data.pinned) LooreTag("Pinned")
            val key = data.promptKey
            if (key != null) {
                LooreTag(BubblePreview.promptLabel(key, severalGleanSources))
            } else if (data.hasOriginalAudio) {
                LooreTag("Voice Note")
            }
        }
    }
}

@Composable
private fun Dot() {
    Text("·", style = LooreType.meta, color = Loore.colors.border)
}

/** The ⋮ button beside a card, always visible on touch. */
@Composable
fun KebabMenu(actions: List<BubbleAction>) {
    val c = Loore.colors
    var open by remember { mutableStateOf(false) }
    Box {
        Box(
            Modifier
                .width(26.dp)
                .padding(vertical = 10.dp)
                .clickable(role = Role.Button) { open = true }
                .semantics { contentDescription = "More actions" },
            contentAlignment = Alignment.Center,
        ) {
            Icon(LooreGlyphs.kebab, contentDescription = null, tint = c.textMuted, modifier = Modifier.size(18.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = c.bgCard) {
            actions.forEach { item ->
                DropdownMenuItem(
                    text = { Text(item.label, style = LooreType.menu, color = if (item.destructive) c.error else c.textPrimary) },
                    onClick = {
                        open = false
                        item.action()
                    },
                )
            }
        }
    }
}
