package org.loore.app.markdown

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreColors
import org.loore.app.designsystem.LooreFonts
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.markdown.MarkdownModel
import androidx.compose.foundation.clickable
import org.loore.core.markdown.MdBlock
import org.loore.core.markdown.MdInline
import org.loore.core.markdown.NodeLinks
import org.loore.core.markdown.NodeTitleRecord

/**
 * How a markdown body looks where it is used (`MarkdownStyle`): the focal
 * card inherits the page body (Outfit 400, 1rem); expanded bubbles .95rem,
 * 300, secondary; the changelog flows its single newlines.
 */
data class MarkdownStyle(
    val fontSize: Float = 16f,
    val weight: FontWeight = FontWeight.Normal,
    val secondary: Boolean = false,
    val lineHeight: Float = 1.3f,
    /** Paragraph margin in em (the web's `0.5em 0`). */
    val paragraphMargin: Float = 0.5f,
    /** Single newlines flow (authored docs) instead of breaking the line (node content). */
    val flowText: Boolean = false,
    /** The part of an answer that Loore never said ([SpokenOverAnswer]). */
    val neverSaid: Boolean = false,
) {
    companion object {
        val focal = MarkdownStyle()
        val bubble = MarkdownStyle(fontSize = 15.2f, weight = FontWeight.Light, secondary = true, lineHeight = 1.7f)
        val changelog = MarkdownStyle(fontSize = 14.7f, weight = FontWeight.Light, secondary = true, lineHeight = 1.6f, flowText = true)
        val terms = MarkdownStyle(fontSize = 14.4f, weight = FontWeight.Light, secondary = true, lineHeight = 1.6f, paragraphMargin = 0.4f, flowText = true)
        /** Profile, artifacts and prompts (sans .9rem 300, secondary, line-height 1.7). */
        val profile = MarkdownStyle(fontSize = 14.4f, weight = FontWeight.Light, secondary = true, lineHeight = 1.7f)
    }
}

/** Heading sizes and spacing in em (`HeadingMetrics`). */
private object HeadingMetrics {
    fun size(level: Int) = listOf(2.2f, 1.8f, 1.5f, 1.25f, 1.1f, 0.95f)[level.coerceIn(1, 6) - 1]
    fun top(level: Int) = listOf(1.2f, 1.1f, 1f, 1f, 0.9f, 0.9f)[level.coerceIn(1, 6) - 1]
    fun bottom(level: Int) = listOf(0.4f, 0.4f, 0.35f, 0.35f, 0.3f, 0.3f)[level.coerceIn(1, 6) - 1]
    fun weight(level: Int) = if (level <= 2) FontWeight.Bold else FontWeight.SemiBold
}

/** Set on the owner's focal entry: a tap on a task item's box toggles it (label, checked now). */
val LocalTaskToggle = androidx.compose.runtime.staticCompositionLocalOf<((String, Boolean) -> Unit)?> { null }

/**
 * Markdown basics in Compose (§3.24): paragraphs and line breaks, headings,
 * emphasis, strikethrough, inline code, links (through [onLink]), lists and
 * task lists, block quotes, code blocks, rules and tables. The text can be
 * selected and copied.
 */
@Composable
fun MarkdownView(markdown: String, style: MarkdownStyle, onLink: (String) -> Unit, modifier: Modifier = Modifier) {
    val blocks = remember(markdown) { MarkdownModel.parse(markdown) }
    SelectionContainer(modifier) {
        Column(Modifier.fillMaxWidth()) {
            Blocks(blocks, style, onLink, tightListItem = false)
        }
    }
}

@Composable
private fun Blocks(blocks: List<MdBlock>, style: MarkdownStyle, onLink: (String) -> Unit, tightListItem: Boolean) {
    blocks.forEachIndexed { index, block ->
        val first = index == 0
        val last = index == blocks.size - 1
        Block(block, style, onLink, tightListItem, first, last)
    }
}

@Composable
private fun Block(block: MdBlock, style: MarkdownStyle, onLink: (String) -> Unit, tightListItem: Boolean, first: Boolean, last: Boolean) {
    val c = Loore.colors
    val em = style.fontSize
    val margin = if (tightListItem) 0f else style.paragraphMargin * em
    when (block) {
        is MdBlock.Paragraph -> ParagraphBlock(
            block.inlines, style, onLink, softBreakAsSpace = tightListItem || style.flowText,
            modifier = Modifier.padding(top = if (first) 0.dp else margin.dp, bottom = if (last) 0.dp else margin.dp),
        )
        is MdBlock.Heading -> {
            val size = HeadingMetrics.size(block.level) * em
            InlineText(
                block.inlines, style, onLink, softBreakAsSpace = true,
                base = TextStyle(fontFamily = LooreFonts.serif, fontSize = size.sp, fontWeight = HeadingMetrics.weight(block.level), color = c.textPrimary),
                modifier = Modifier.padding(
                    top = if (first) 0.dp else (HeadingMetrics.top(block.level) * size).dp,
                    bottom = (HeadingMetrics.bottom(block.level) * size).dp,
                ),
            )
        }
        is MdBlock.Quote -> Row(Modifier.padding(vertical = (0.75f * em).dp).height(IntrinsicSize.Min)) {
            Box(Modifier.width(3.dp).fillMaxHeight().background(c.accent.copy(alpha = 0.5f)))
            Column(Modifier.padding(start = em.dp)) {
                Blocks(block.blocks, style, onLink, tightListItem = false)
            }
        }
        is MdBlock.ListBlock -> Column(
            Modifier.padding(vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(if (block.tight) 2.dp else maxOf(2f, style.paragraphMargin * em).dp),
        ) {
            val toggle = LocalTaskToggle.current
            block.items.forEachIndexed { i, item ->
                Row {
                    val marker = when {
                        item.checked == true -> "☑"
                        item.checked == false -> "☐"
                        block.ordered -> "${block.start + i}."
                        else -> "•"
                    }
                    // The owner's checklists: a tick saves the entry with the item's
                    // line toggled; the label is the item's plain text (MarkdownEdits).
                    val checked = item.checked
                    val label = (item.blocks.firstOrNull() as? MdBlock.Paragraph)?.let { MarkdownModel.plainText(it.inlines).trim() }
                    val tick = if (checked != null && toggle != null && label != null) {
                        Modifier.clickable(role = androidx.compose.ui.semantics.Role.Checkbox) { toggle(label, checked) }
                    } else {
                        Modifier
                    }
                    Text(
                        marker,
                        style = baseStyle(style, c),
                        modifier = tick.widthIn(min = 18.dp).padding(end = 6.dp),
                    )
                    Column(Modifier.weight(1f)) { Blocks(item.blocks, style, onLink, tightListItem = block.tight) }
                }
            }
        }
        is MdBlock.CodeBlock -> CodeBlockView(block.code, em)
        MdBlock.Rule -> Box(Modifier.padding(vertical = 20.dp).fillMaxWidth().height(1.dp).background(c.border))
        is MdBlock.Table -> Box(Modifier.padding(vertical = 8.dp).horizontalScroll(rememberScrollState())) {
            Column(Modifier.border(1.dp, c.border)) {
                val cellStyle = style.copy(fontSize = style.fontSize * 0.9f)
                Row {
                    block.header.forEach { cell ->
                        Box(Modifier.widthIn(min = 80.dp, max = 260.dp).border(0.5.dp, c.border).padding(8.dp)) {
                            InlineText(cell, cellStyle, onLink, softBreakAsSpace = true, bold = true)
                        }
                    }
                }
                block.rows.forEach { row ->
                    Row {
                        row.forEach { cell ->
                            Box(Modifier.widthIn(min = 80.dp, max = 260.dp).border(0.5.dp, c.border).padding(8.dp)) {
                                InlineText(cell, cellStyle, onLink, softBreakAsSpace = true)
                            }
                        }
                    }
                }
            }
        }
    }
}

/** A code block with its Copy button ("Copied" for a moment after). */
@Composable
private fun CodeBlockView(code: String, em: Float) {
    val c = Loore.colors
    val copy = org.loore.app.feature.write.rememberCopier()
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            kotlinx.coroutines.delay(1_500)
            copied = false
        }
    }
    Box(
        Modifier
            .fillMaxWidth()
            .padding(vertical = (0.75f * em).dp)
            .background(c.bgDeep, RoundedCornerShape(LooreRadius.small))
            .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)),
    ) {
        Box(
            Modifier.horizontalScroll(rememberScrollState())
                .padding(start = (0.9f * em).dp, end = 56.dp, top = (0.675f * em).dp, bottom = (0.675f * em).dp),
        ) {
            Text(code, style = TextStyle(fontFamily = LooreFonts.mono, fontSize = (0.9f * em).sp, color = c.textPrimary))
        }
        Text(
            if (copied) "Copied" else "Copy",
            style = LooreType.sans(11.5f),
            color = c.textMuted,
            modifier = Modifier.align(Alignment.TopEnd)
                .clickable(role = androidx.compose.ui.semantics.Role.Button) {
                    copy(code)
                    copied = true
                }
                .padding(horizontal = 10.dp, vertical = 6.dp),
        )
    }
}

/** A paragraph; its images are rows of their own between the text runs (the iPhone's paragraph view). */
@Composable
private fun ParagraphBlock(inlines: List<MdInline>, style: MarkdownStyle, onLink: (String) -> Unit, softBreakAsSpace: Boolean, modifier: Modifier) {
    if (inlines.none { it is MdInline.Image }) {
        InlineText(inlines, style, onLink, softBreakAsSpace, modifier)
        return
    }
    val pieces = remember(inlines) {
        val out = mutableListOf<Any>()
        var run = mutableListOf<MdInline>()
        for (i in inlines) {
            if (i is MdInline.Image) {
                if (run.isNotEmpty()) out.add(run)
                run = mutableListOf()
                out.add(i)
            } else {
                run.add(i)
            }
        }
        if (run.isNotEmpty()) out.add(run)
        out
    }
    Column(modifier.fillMaxWidth()) {
        for (piece in pieces) {
            if (piece is MdInline.Image) {
                MarkdownImage(piece.source, piece.alt)
            } else {
                @Suppress("UNCHECKED_CAST")
                val text = piece as List<MdInline>
                if (MarkdownModel.plainText(text).isNotBlank()) InlineText(text, style, onLink, softBreakAsSpace)
            }
        }
    }
}

/** The ids of nodes that bare links in [inlines] point at: they show the node's title. */
private fun bareNodeIds(inlines: List<MdInline>, origin: String?): List<Int> {
    val out = mutableListOf<Int>()
    fun walk(list: List<MdInline>) {
        for (i in list) when (i) {
            is MdInline.Link -> {
                val id = NodeLinks.nodeId(i.destination, origin)
                if (id != null && NodeLinks.isBare(MarkdownModel.plainText(i.children), i.destination)) out += id
            }
            is MdInline.Emphasis -> walk(i.children)
            is MdInline.Strong -> walk(i.children)
            is MdInline.Strike -> walk(i.children)
            else -> Unit
        }
    }
    walk(inlines)
    return out.distinct()
}

private fun baseStyle(style: MarkdownStyle, c: LooreColors) = TextStyle(
    fontFamily = LooreFonts.sans,
    fontSize = style.fontSize.sp,
    fontWeight = style.weight,
    color = if (style.neverSaid) c.textNeverSaid else if (style.secondary) c.textSecondary else c.textPrimary,
    lineHeight = (style.fontSize * style.lineHeight).sp,
)

@Composable
private fun InlineText(
    inlines: List<MdInline>,
    style: MarkdownStyle,
    onLink: (String) -> Unit,
    softBreakAsSpace: Boolean,
    modifier: Modifier = Modifier,
    base: TextStyle? = null,
    bold: Boolean = false,
) {
    val c = Loore.colors
    val env = LocalMarkdownEnvironment.current
    val origin = env?.environment?.frontendOrigin
    val ids = remember(inlines, origin) { bareNodeIds(inlines, origin) }
    val store = env?.titles
    // Bare links to nodes show the node's title once it is in (one request for a frame's asks).
    val titles = if (store != null && ids.isNotEmpty()) {
        LaunchedEffect(store, ids) { ids.forEach(store::request) }
        val all by store.records.collectAsState()
        ids.mapNotNull { id -> all[id]?.let { id to it } }.toMap()
    } else {
        emptyMap()
    }
    val text = remember(inlines, softBreakAsSpace, c, titles) { annotate(inlines, softBreakAsSpace, c, onLink, titles = titles, origin = origin) }
    val textStyle = (base ?: baseStyle(style, c)).let { if (bold) it.copy(fontWeight = FontWeight.SemiBold) else it }
    Text(text, style = textStyle, modifier = modifier.fillMaxWidth())
}

/** The inlines as one annotated string; links go through [onLink] (the app's router). */
fun annotate(
    inlines: List<MdInline>,
    softBreakAsSpace: Boolean,
    c: LooreColors,
    onLink: (String) -> Unit,
    strong: SpanStyle = SpanStyle(fontWeight = FontWeight.SemiBold),
    titles: Map<Int, NodeTitleRecord> = emptyMap(),
    origin: String? = null,
): AnnotatedString =
    buildAnnotatedString {
        val linkStyles = TextLinkStyles(SpanStyle(color = c.accent, textDecoration = TextDecoration.Underline))
        fun walk(list: List<MdInline>) {
            for (i in list) when (i) {
                is MdInline.Text -> append(i.text)
                is MdInline.Emphasis -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { walk(i.children) }
                is MdInline.Strong -> withStyle(strong) { walk(i.children) }
                is MdInline.Strike -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) { walk(i.children) }
                is MdInline.Code -> withStyle(SpanStyle(fontFamily = LooreFonts.mono, fontSize = 0.9.em, background = c.bgDeep)) { append(i.text) }
                is MdInline.Link -> {
                    val nodeId = if (titles.isEmpty()) null else NodeLinks.nodeId(i.destination, origin)
                    val record = nodeId?.takeIf { NodeLinks.isBare(MarkdownModel.plainText(i.children), i.destination) }?.let { titles[it] }
                    val muted = SpanStyle(color = c.textMuted, fontStyle = FontStyle.Italic)
                    when (record) {
                        is NodeTitleRecord.Title ->
                            withLink(LinkAnnotation.Clickable(i.destination, linkStyles) { onLink(i.destination) }) { append(record.text) }
                        // Muted italic, not tappable: the node cannot be opened.
                        NodeTitleRecord.Deleted -> withStyle(muted) { append("[Node deleted]") }
                        NodeTitleRecord.Inaccessible -> withStyle(muted) { append("[Node inaccessible]") }
                        else -> withLink(LinkAnnotation.Clickable(i.destination, linkStyles) { onLink(i.destination) }) { walk(i.children) }
                    }
                }
                // An image inside a link or a table cell: its placeholder text, opening through the router.
                // Images in a paragraph are rows of their own (ParagraphBlock).
                is MdInline.Image -> {
                    val host = org.loore.core.net.LooseUrl.parse(i.source).host ?: "Loore"
                    withLink(LinkAnnotation.Clickable(i.source, linkStyles) { onLink(i.source) }) {
                        append("Image from $host: ${i.alt}")
                    }
                }
                MdInline.SoftBreak -> append(if (softBreakAsSpace) " " else "\n")
                MdInline.HardBreak -> append("\n")
            }
        }
        walk(inlines)
    }

/** Inline markdown of one line (the Terms): emphasis, strong and links. */
@Composable
fun InlineMarkdown(
    text: String,
    style: TextStyle,
    onLink: (String) -> Unit,
    modifier: Modifier = Modifier,
    color: Color = Color.Unspecified,
    strong: SpanStyle = SpanStyle(fontWeight = FontWeight.SemiBold),
) {
    val c = Loore.colors
    val annotated = remember(text, c) {
        val inlines = (MarkdownModel.parse(text).firstOrNull() as? MdBlock.Paragraph)?.inlines ?: listOf(MdInline.Text(text))
        annotate(inlines, softBreakAsSpace = true, c = c, onLink = onLink, strong = strong)
    }
    Text(annotated, style = style, color = color, modifier = modifier)
}
