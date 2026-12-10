package org.loore.app.feature.thread

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.loore.app.designsystem.ErrorLine
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.QuotedContent
import org.loore.core.feature.ThreadModel
import org.loore.core.model.AncestorNode
import org.loore.core.model.ChildRow
import org.loore.core.model.NodeDetail
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.TreeNode
import org.loore.core.text.LooreDateFormat

/** What a card shows for an ancestor and a reply (`BubbleData(AncestorNode)`, `BubbleData(TreeNode)`). */
fun BubbleData.Companion.of(n: AncestorNode) = BubbleData(
    id = n.id, content = n.content, preview = n.preview, deleted = n.deleted, username = n.username ?: "",
    llmModel = n.llmModel, createdAt = n.createdAt, childCount = n.childCount, promptKey = n.systemPrompt.promptKey,
    isPublic = n.privacyLevel == PrivacyLevel.PUBLIC,
)

fun BubbleData.Companion.of(n: TreeNode) = BubbleData(
    id = n.id, content = n.content, deleted = n.deleted, inaccessible = n.inaccessible, username = n.username ?: "",
    llmModel = n.llmModel, origin = n.origin, createdAt = n.createdAt, childCount = n.childCount,
    promptKey = n.systemPrompt.promptKey, isPublic = n.privacyLevel == PrivacyLevel.PUBLIC,
)

/**
 * A thread, read-only (`ThreadView.swift`): the ancestors as cards, the
 * focal card with its markdown body and footer, and the reply tree, a level
 * indented only when it has siblings. Other nodes open without a loading
 * page (NodePrefetch). On first load with ancestors the list scrolls to the
 * focal node after 600 ms.
 */
@Composable
fun ThreadScreen(model: ThreadModel, openNode: (Int) -> Unit, onLink: (String) -> Unit, severalGleanSources: Boolean) {
    val state by model.state.collectAsState()
    val c = Loore.colors
    var appearedBefore by rememberSaveable { mutableStateOf(false) }
    DisposableEffect(model) {
        if (appearedBefore) model.reload() else model.start()
        appearedBefore = true
        onDispose { model.stop() }
    }
    val node = state.node
    Box(Modifier.fillMaxSize().background(c.bgDeep).testTag("thread")) {
        when {
            node != null -> ThreadContent(node, state.rows, openNode, onLink, severalGleanSources)
            state.pageError != null -> ErrorLine(state.pageError ?: "")
            else -> LoadingLine("Loading node...")
        }
    }
}

@Composable
private fun ThreadContent(
    node: NodeDetail,
    rows: List<ChildRow>,
    openNode: (Int) -> Unit,
    onLink: (String) -> Unit,
    severalGleanSources: Boolean,
) {
    val listState = rememberLazyListState()
    var scrolledToFocal by rememberSaveable(node.id) { mutableStateOf(false) }
    // Header, ancestors, then the focal card at this index.
    val focalIndex = 1 + node.ancestors.size
    LaunchedEffect(node.id) {
        if (scrolledToFocal || node.ancestors.isEmpty()) return@LaunchedEffect
        scrolledToFocal = true
        delay(600)
        listState.animateScrollToItem(focalIndex)
    }
    LazyColumn(
        Modifier.fillMaxSize(),
        state = listState,
        contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 48.dp),
    ) {
        item(key = "header") {
            Text(
                "Thread",
                style = LooreType.serif(28.8f),
                color = Loore.colors.textPrimary,
                modifier = Modifier.padding(start = 8.dp, bottom = 12.dp).semantics { heading() },
            )
        }
        itemsIndexed(node.ancestors, key = { _, a -> "a${a.id}" }) { _, ancestor ->
            Box(Modifier.padding(vertical = 8.dp).widthIn(max = 760.dp)) {
                BubbleCard(BubbleData.of(ancestor), onOpen = { openNode(ancestor.id) }, severalGleanSources = severalGleanSources)
            }
        }
        item(key = "focal") {
            Column(Modifier.widthIn(max = 760.dp)) {
                HairlineDivider(Modifier.padding(top = if (node.ancestors.isEmpty()) 0.dp else 2.dp))
                FocalSection(node, onLink)
                HairlineDivider(Modifier.padding(vertical = 8.dp))
            }
        }
        itemsIndexed(rows, key = { _, r -> r.key }) { _, row -> ReplyRow(row, openNode, severalGleanSources) }
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun FocalSection(node: NodeDetail, onLink: (String) -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.card)
    Column(Modifier.padding(start = 8.dp)) {
        Column(
            Modifier
                .padding(top = 18.dp, bottom = 10.dp, end = 30.dp)
                .fillMaxWidth()
                .background(c.bgCard, shape)
                .border(1.dp, c.border, shape)
                .drawBehind {
                    // The focal card's 3dp accent left border.
                    drawRect(c.accent, topLeft = Offset.Zero, size = Size(3.dp.toPx(), size.height))
                }
                .padding(start = 32.dp, end = 28.dp, top = 28.8.dp, bottom = 28.8.dp)
                .testTag("thread.focal"),
        ) {
            val prompt = node.systemPrompt
            if (prompt.isSystemPrompt && prompt.promptTitle != null) {
                FlowRow(Modifier.padding(bottom = 9.6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    val meta = LooreType.sans(12.8f)
                    Text(prompt.promptTitle + (prompt.promptVersionNumber?.let { " v$it" } ?: ""), style = meta, color = c.textMuted)
                    prompt.profileVersion?.let { Text("· Profile v$it", style = meta, color = c.textMuted.copy(alpha = 0.7f)) }
                    prompt.todoVersion?.let { Text("· TODO v$it", style = meta, color = c.textMuted.copy(alpha = 0.7f)) }
                }
            }
            QuotedContent(
                content = node.content,
                style = MarkdownStyle.focal,
                onLink = onLink,
                shareGuidance = prompt.shareGuidance,
                externalGuidance = prompt.externalContentGuidance,
            )
        }
        // Author · via · date · replies (the full footer's pin, audio and download come with them).
        FlowRow(Modifier.padding(bottom = 10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            val meta = LooreType.meta
            val name = node.llmModel?.takeIf { it.isNotEmpty() } ?: node.authorUsername
            Text(name, style = meta, color = c.textMuted)
            node.origin?.takeIf { it.isNotEmpty() }?.let {
                Text("·", style = meta, color = c.border)
                Text("via $it", style = meta, color = c.textMuted)
            }
            Text("·", style = meta, color = c.border)
            Text(LooreDateFormat.dateTime(node.createdAt), style = meta, color = c.textMuted)
            Text("·", style = meta, color = c.border)
            Text(if (node.childCount == 1) "1 reply" else "${node.childCount} replies", style = meta, color = c.textMuted)
        }
    }
}

/** A reply row: its card or a separator, indented by its level's guides with their rules. */
@Composable
private fun ReplyRow(row: ChildRow, openNode: (Int) -> Unit, severalGleanSources: Boolean) {
    val c = Loore.colors
    Row(Modifier.widthIn(max = 760.dp).height(IntrinsicSize.Min)) {
        row.guides.forEachIndexed { index, indented ->
            if (indented) {
                Box(Modifier.width(ChildRow.MARGIN.dp))
                if (!(row.isSeparator && index == row.guides.size - 1)) {
                    Box(Modifier.width(ChildRow.RULE.dp).fillMaxHeight().background(c.border))
                    Box(Modifier.width(ChildRow.PADDING.dp))
                }
            }
        }
        val node = row.node
        Box(Modifier.weight(1f).padding(vertical = 8.dp)) {
            if (node == null) {
                HairlineDivider(Modifier.height(1.dp))
            } else {
                BubbleCard(BubbleData.of(node), onOpen = { openNode(node.id) }, severalGleanSources = severalGleanSources)
            }
        }
    }
}
