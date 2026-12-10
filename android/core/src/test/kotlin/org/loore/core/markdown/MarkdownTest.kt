package org.loore.core.markdown

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The markdown basics (§3.24) and the content split (`ContentSegments`). */
class MarkdownTest {
    private fun parse(md: String) = MarkdownModel.parse(md)

    @Test
    fun paragraphsHeadingsAndEmphasis() {
        val blocks = parse("# Title\n\nSome *soft* and **strong** ~~gone~~ `code` text.")
        assertEquals(MdBlock.Heading(1, listOf(MdInline.Text("Title"))), blocks[0])
        val p = blocks[1] as MdBlock.Paragraph
        assertTrue(p.inlines.contains(MdInline.Emphasis(listOf(MdInline.Text("soft")))))
        assertTrue(p.inlines.contains(MdInline.Strong(listOf(MdInline.Text("strong")))))
        assertTrue(p.inlines.contains(MdInline.Strike(listOf(MdInline.Text("gone")))))
        assertTrue(p.inlines.contains(MdInline.Code("code")))
    }

    @Test
    fun aSingleNewlineIsASoftBreakTheRendererShowsAsALineBreak() {
        val p = parse("one\ntwo")[0] as MdBlock.Paragraph
        assertEquals(listOf(MdInline.Text("one"), MdInline.SoftBreak, MdInline.Text("two")), p.inlines)
        assertEquals("one\ntwo", MarkdownModel.plainText(p.inlines))
    }

    @Test
    fun linksListsTasksQuotesCodeAndRules() {
        val blocks = parse(
            "[Loore](https://loore.org/node/5)\n\n- a\n- b\n\n1. one\n2. two\n\n- [ ] todo\n- [x] done\n\n> quoted\n\n```kotlin\nval x = 1\n```\n\n---",
        )
        val link = (blocks[0] as MdBlock.Paragraph).inlines[0] as MdInline.Link
        assertEquals("https://loore.org/node/5", link.destination)
        val bullets = blocks[1] as MdBlock.ListBlock
        assertEquals(false, bullets.ordered)
        assertTrue(bullets.tight)
        assertEquals(2, bullets.items.size)
        val ordered = blocks[2] as MdBlock.ListBlock
        assertEquals(true, ordered.ordered)
        assertEquals(1, ordered.start)
        val tasks = blocks[3] as MdBlock.ListBlock
        assertEquals(listOf(false, true), tasks.items.map { it.checked })
        assertTrue(blocks[4] is MdBlock.Quote)
        assertEquals(MdBlock.CodeBlock("kotlin", "val x = 1"), blocks[5])
        assertEquals(MdBlock.Rule, blocks[6])
    }

    @Test
    fun tables() {
        val table = parse("| a | b |\n|---|---|\n| 1 | 2 |")[0] as MdBlock.Table
        assertEquals(listOf(listOf<MdInline>(MdInline.Text("a")), listOf<MdInline>(MdInline.Text("b"))), table.header)
        assertEquals(1, table.rows.size)
    }

    @Test
    fun rawHtmlShowsAsCodeAndCommentsAreDropped() {
        val blocks = parse("<div>x</div>\n\n<!-- hidden -->\n\ntext <b>bold</b>")
        assertEquals(MdBlock.CodeBlock(null, "<div>x</div>"), blocks[0])
        val p = blocks[1] as MdBlock.Paragraph
        assertTrue(p.inlines.contains(MdInline.Code("<b>")))
        assertEquals(2, blocks.size)
    }

    @Test
    fun deepNestingDoesNotExhaustTheStack() {
        // Far deeper than MarkdownModel.MAX_DEPTH: shown as text below that depth.
        val blocks = parse(">".repeat(500) + " deep")
        assertEquals(1, blocks.size)
        val emphasis = parse("*".repeat(600) + "x" + "*".repeat(600))
        assertEquals(1, emphasis.size)
    }

    @Test
    fun contentSplitsOnMarkersAndPlaceholders() {
        val segments = ContentSegmenter.segments("Before {quote:12} middle {quote_ext:7}{user_recent_raw} after")
        assertEquals(
            listOf(
                ContentSegment.Text("Before "),
                ContentSegment.Quote(12),
                ContentSegment.Text(" middle "),
                ContentSegment.ExternalQuote(7),
                ContentSegment.Artifact(ArtifactPlaceholder.RECENT_RAW),
                ContentSegment.Text(" after"),
            ),
            segments,
        )
        assertTrue(ContentSegmenter.hasQuoteMarkers("x {quote:1}"))
        assertEquals("{quote:1},{quote_ext:2}", ContentSegmenter.quoteMarkerKey("{quote:1} and {quote_ext:2}"))
    }

    @Test
    fun guidanceMarkersAreReplacedOrRemoved() {
        assertEquals("Share this\nrest", ContentSegmenter.applyGuidance("{share_guidance}\nrest", "Share this", null))
        assertEquals("rest", ContentSegmenter.applyGuidance("{external_content_guidance}\nrest", null, ""))
    }

    /** Port of `MarkdownTests.testAutolinkLiterals`. */
    @Test
    fun autolinkLiterals() {
        fun link(href: String, text: String) = MdInline.Link(href, listOf(MdInline.Text(text)))
        assertEquals(
            MdBlock.Paragraph(listOf(MdInline.Text("see "), link("https://loore.org/node/5", "https://loore.org/node/5"), MdInline.Text(". Next"))),
            parse("see https://loore.org/node/5. Next").first(),
        )
        assertEquals(
            MdBlock.Paragraph(listOf(MdInline.Text("("), link("http://www.example.com/a", "www.example.com/a"), MdInline.Text(")"))),
            parse("(www.example.com/a)").first(),
        )
        assertEquals(
            MdBlock.Paragraph(listOf(MdInline.Text("mail "), link("mailto:a@b.co", "a@b.co"), MdInline.Text(" now"))),
            parse("mail a@b.co now").first(),
        )
        // Not inside code, and not inside a link's text.
        assertEquals(MdBlock.Paragraph(listOf(MdInline.Code("https://x.org"))), parse("`https://x.org`").first())
        assertEquals(MdBlock.Paragraph(listOf(link("https://y.org", "https://x.org"))), parse("[https://x.org](https://y.org)").first())
    }

    @Test
    fun autolinkTrailingRules() {
        assertEquals("https://a.org/x_(y)", AutolinkScanner.trimTrailing("https://a.org/x_(y))"))
        assertEquals("https://a.org", AutolinkScanner.trimTrailing("https://a.org&amp;"))
        assertTrue(AutolinkScanner.isValidDomain("www.example.com"))
        assertTrue(!AutolinkScanner.isValidDomain("www."))
        assertTrue(!AutolinkScanner.isValidDomain("https://a.b_c"))
    }

    @Test
    fun partialReplyTextDropsMarkersAndShareFences() {
        assertEquals("Hello \nmore", ContentSegmenter.partialReplyText("Hello {quote:3}\n:::share need\nmore"))
    }
}
