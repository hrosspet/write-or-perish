package org.loore.core.markdown

import org.commonmark.ext.gfm.strikethrough.Strikethrough
import org.commonmark.ext.gfm.strikethrough.StrikethroughExtension
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.ext.gfm.tables.TableBody
import org.commonmark.ext.gfm.tables.TableCell
import org.commonmark.ext.gfm.tables.TableHead
import org.commonmark.ext.gfm.tables.TableRow
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.ext.task.list.items.TaskListItemMarker
import org.commonmark.ext.task.list.items.TaskListItemsExtension
import org.commonmark.node.BlockQuote
import org.commonmark.node.BulletList
import org.commonmark.node.Code
import org.commonmark.node.Emphasis
import org.commonmark.node.FencedCodeBlock
import org.commonmark.node.HardLineBreak
import org.commonmark.node.Heading
import org.commonmark.node.HtmlBlock
import org.commonmark.node.HtmlInline
import org.commonmark.node.Image
import org.commonmark.node.IndentedCodeBlock
import org.commonmark.node.Link
import org.commonmark.node.ListItem
import org.commonmark.node.Node
import org.commonmark.node.OrderedList
import org.commonmark.node.Paragraph
import org.commonmark.node.SoftLineBreak
import org.commonmark.node.StrongEmphasis
import org.commonmark.node.Text
import org.commonmark.node.ThematicBreak
import org.commonmark.parser.Parser

/** Inline content of a block (the render tree, independent of the parser). */
sealed interface MdInline {
    data class Text(val text: String) : MdInline
    data class Emphasis(val children: List<MdInline>) : MdInline
    data class Strong(val children: List<MdInline>) : MdInline
    data class Strike(val children: List<MdInline>) : MdInline
    data class Code(val text: String) : MdInline
    data class Link(val destination: String, val children: List<MdInline>) : MdInline
    data class Image(val source: String, val alt: String) : MdInline
    /** A single newline: a line break in node content, a space in flowing text and tight list items. */
    data object SoftBreak : MdInline
    data object HardBreak : MdInline
}

/** A block of the render tree. */
sealed interface MdBlock {
    data class Paragraph(val inlines: List<MdInline>) : MdBlock
    data class Heading(val level: Int, val inlines: List<MdInline>) : MdBlock
    data class Quote(val blocks: List<MdBlock>) : MdBlock
    data class ListBlock(val ordered: Boolean, val start: Int, val tight: Boolean, val items: List<Item>) : MdBlock {
        /** One item; [checked] is set for task list items (`- [ ]` / `- [x]`). */
        data class Item(val blocks: List<MdBlock>, val checked: Boolean? = null)
    }
    /** A code block; raw HTML shows as one too (the web shows it as code). */
    data class CodeBlock(val info: String?, val code: String) : MdBlock
    data object Rule : MdBlock
    data class Table(val header: List<List<MdInline>>, val rows: List<List<List<MdInline>>>) : MdBlock
}

/**
 * Markdown to the render tree (§3.24): GFM tables, strikethrough and task
 * lists; smart punctuation off; raw HTML shown as code, HTML comments
 * dropped. Nesting deeper than [MAX_DEPTH] is shown as plain text, so a
 * hostile document cannot exhaust the stack.
 */
object MarkdownModel {
    const val MAX_DEPTH = 40

    private val parser: Parser = Parser.builder()
        .extensions(listOf(TablesExtension.create(), StrikethroughExtension.create(), TaskListItemsExtension.create()))
        .build()

    private val htmlComment = Regex("^\\s*<!--.*?-->\\s*$", RegexOption.DOT_MATCHES_ALL)

    /** Parsed documents, the last 256 (the iPhone's render-tree cache): lists re-render the same texts. */
    private val cache = object : LinkedHashMap<String, List<MdBlock>>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, List<MdBlock>>?) = size > CACHE_SIZE
    }
    private const val CACHE_SIZE = 256

    /** The clipper's linked images repaired first ([MarkdownLinkedImages]). */
    fun parse(markdown: String): List<MdBlock> {
        synchronized(cache) { cache[markdown] }?.let { return it }
        val blocks = blocks(parser.parse(MarkdownLinkedImages.normalize(markdown)), 0)
        synchronized(cache) { cache[markdown] = blocks }
        return blocks
    }

    private fun children(node: Node): List<Node> {
        val out = mutableListOf<Node>()
        var child = node.firstChild
        while (child != null) {
            out += child
            child = child.next
        }
        return out
    }

    private fun blocks(parent: Node, depth: Int): List<MdBlock> = children(parent).mapNotNull { block(it, depth) }

    private fun block(node: Node, depth: Int): MdBlock? {
        if (depth > MAX_DEPTH) return MdBlock.Paragraph(listOf(MdInline.Text(plainText(node))))
        return when (node) {
            is Paragraph -> MdBlock.Paragraph(inlines(node, depth + 1))
            is Heading -> MdBlock.Heading(node.level, inlines(node, depth + 1))
            is BlockQuote -> MdBlock.Quote(blocks(node, depth + 1))
            is BulletList -> MdBlock.ListBlock(false, 1, node.isTight, items(node, depth + 1))
            is OrderedList -> MdBlock.ListBlock(true, node.markerStartNumber ?: 1, node.isTight, items(node, depth + 1))
            is FencedCodeBlock -> MdBlock.CodeBlock(node.info?.takeIf { it.isNotBlank() }, node.literal.removeSuffix("\n"))
            is IndentedCodeBlock -> MdBlock.CodeBlock(null, node.literal.removeSuffix("\n"))
            is HtmlBlock -> if (htmlComment.matches(node.literal)) null else MdBlock.CodeBlock(null, node.literal.removeSuffix("\n"))
            is ThematicBreak -> MdBlock.Rule
            is TableBlock -> table(node, depth + 1)
            else -> {
                val text = plainText(node)
                if (text.isBlank()) null else MdBlock.Paragraph(listOf(MdInline.Text(text)))
            }
        }
    }

    private fun items(list: Node, depth: Int): List<MdBlock.ListBlock.Item> = children(list).filterIsInstance<ListItem>().map { item ->
        val marker = (item.firstChild as? Paragraph)?.firstChild as? TaskListItemMarker
            ?: item.firstChild as? TaskListItemMarker
        MdBlock.ListBlock.Item(blocks(item, depth).filterNot { it is MdBlock.Paragraph && it.inlines.isEmpty() }, marker?.isChecked)
    }

    private fun table(node: TableBlock, depth: Int): MdBlock.Table {
        var header = emptyList<List<MdInline>>()
        val rows = mutableListOf<List<List<MdInline>>>()
        for (section in children(node)) {
            for (row in children(section).filterIsInstance<TableRow>()) {
                val cells = children(row).filterIsInstance<TableCell>().map { inlines(it, depth + 1) }
                if (section is TableHead) header = cells else if (section is TableBody) rows += cells
            }
        }
        return MdBlock.Table(header, rows)
    }

    /** A node's inlines, adjacent texts merged, then GFM autolink literals found (never inside a link's text). */
    private fun inlines(parent: Node, depth: Int, insideLink: Boolean = false): List<MdInline> {
        val merged = mutableListOf<MdInline>()
        for (inline in children(parent).mapNotNull { inline(it, depth, insideLink) }) {
            val last = merged.lastOrNull()
            if (inline is MdInline.Text && last is MdInline.Text) merged[merged.size - 1] = MdInline.Text(last.text + inline.text) else merged += inline
        }
        if (insideLink) return merged
        return merged.flatMap { if (it is MdInline.Text) AutolinkScanner.split(it.text) else listOf(it) }
    }

    private fun inline(node: Node, depth: Int, insideLink: Boolean = false): MdInline? {
        if (depth > MAX_DEPTH) return MdInline.Text(plainText(node))
        return when (node) {
            is Text -> MdInline.Text(node.literal)
            is Emphasis -> MdInline.Emphasis(inlines(node, depth + 1, insideLink))
            is StrongEmphasis -> MdInline.Strong(inlines(node, depth + 1, insideLink))
            is Strikethrough -> MdInline.Strike(inlines(node, depth + 1, insideLink))
            is Code -> MdInline.Code(node.literal)
            is Link -> MdInline.Link(node.destination, inlines(node, depth + 1, insideLink = true))
            is Image -> MdInline.Image(node.destination, plainText(node))
            is SoftLineBreak -> MdInline.SoftBreak
            is HardLineBreak -> MdInline.HardBreak
            // Comments are dropped; any other raw HTML shows as code.
            is HtmlInline -> if (node.literal.startsWith("<!--")) null else MdInline.Code(node.literal)
            is TaskListItemMarker -> null
            else -> plainText(node).takeIf { it.isNotEmpty() }?.let { MdInline.Text(it) }
        }
    }

    /** The text of a subtree, collected without recursion. */
    fun plainText(node: Node): String {
        val out = StringBuilder()
        val stack = ArrayDeque<Node>()
        stack.addLast(node)
        while (stack.isNotEmpty()) {
            when (val n = stack.removeLast()) {
                is Text -> out.append(n.literal)
                is Code -> out.append(n.literal)
                is SoftLineBreak, is HardLineBreak -> out.append('\n')
                else -> children(n).asReversed().forEach(stack::addLast)
            }
        }
        return out.toString()
    }

    /** The plain text of inlines (for accessibility and copy). */
    fun plainText(inlines: List<MdInline>): String = buildString {
        fun walk(list: List<MdInline>) {
            for (i in list) when (i) {
                is MdInline.Text -> append(i.text)
                is MdInline.Code -> append(i.text)
                is MdInline.Emphasis -> walk(i.children)
                is MdInline.Strong -> walk(i.children)
                is MdInline.Strike -> walk(i.children)
                is MdInline.Link -> walk(i.children)
                is MdInline.Image -> append(i.alt)
                MdInline.SoftBreak, MdInline.HardBreak -> append('\n')
            }
        }
        walk(inlines)
    }
}
