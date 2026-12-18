package org.loore.core.text

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.text.LineDiff.Kind
import org.loore.core.text.LineDiff.Op
import org.loore.core.text.LineDiff.Row
import org.loore.core.text.LineDiff.Segment
import org.loore.core.text.LineDiff.WordChange

/** Port of `LineDiffTests.swift` (the web's `diff.test.js` plus the tokenizer and the sheet's helpers). */
class LineDiffTest {
    private fun join(ops: List<Op>) = ops.joinToString("|") { "${it.type.letter}:${it.text}" }
    private fun lines(ops: List<Op>, type: Kind) = ops.filter { it.type == type }

    @Test
    fun identicalAppendedChangedAndRemovedLines() {
        val same = LineDiff.computeLineDiff("a\nb\nc", "a\nb\nc")
        assertTrue(same.all { it.type == Kind.SAME })
        assertEquals(3, same.size)
        assertEquals("s:a|s:b|a:c", join(LineDiff.computeLineDiff("a\nb", "a\nb\nc")))
        assertEquals("s:a|d:old|a:new|s:c", join(LineDiff.computeLineDiff("a\nold\nc", "a\nnew\nc")))
        assertEquals("s:a|d:b|s:c", join(LineDiff.computeLineDiff("a\nb\nc", "a\nc")))
    }

    @Test
    fun anInsertionInTheMiddleOfALongCommonText() {
        val base = (0 until 50).map { "line $it" }
        val modified = base.subList(0, 25) + "INSERTED" + base.subList(25, 50)
        val ops = LineDiff.computeLineDiff(base.joinToString("\n"), modified.joinToString("\n"))
        assertEquals(listOf(Op(Kind.ADD, "INSERTED")), lines(ops, Kind.ADD))
        assertEquals(0, lines(ops, Kind.DEL).size)
        assertEquals(51, ops.size)
        val adds = lines(LineDiff.computeLineDiff("", "a\nb"), Kind.ADD).map { it.text }
        assertTrue(adds.containsAll(listOf("a", "b")))
    }

    @Test
    fun collapseFoldsLongUnchangedRunsKeepingContext() {
        val base = (0 until 30).map { "line $it" }
        val modified = base.subList(0, 15) + "NEW" + base.subList(15, 30)
        val rows = LineDiff.collapseUnchanged(LineDiff.computeLineDiff(base.joinToString("\n"), modified.joinToString("\n")), 2)
        assertEquals(listOf(13, 13), rows.filterIsInstance<Row.Skip>().map { it.count })
        val addIdx = rows.indexOfFirst { it is Row.Line && it.op.type == Kind.ADD }
        assertEquals(Row.Line(Op(Kind.SAME, "line 14")), rows[addIdx - 1])
        assertEquals(Row.Line(Op(Kind.SAME, "line 13")), rows[addIdx - 2])
        assertEquals(Row.Skip(13), rows[addIdx - 3])
        assertFalse(LineDiff.collapseUnchanged(LineDiff.computeLineDiff("a\nb\nold", "a\nb\nnew"), 2).any { it is Row.Skip })
    }

    @Test
    fun pairedSimilarLinesGainWordSegments() {
        val ops = LineDiff.refineWordDiffs(
            LineDiff.computeLineDiff(
                "you write a brief acknowledgment of what you are doing",
                "you should write one short sentence naming what you are doing",
            ),
        )
        val del = ops.first { it.type == Kind.DEL }
        val add = ops.first { it.type == Kind.ADD }
        assertEquals(true, del.segments?.first { it.text.contains("acknowledgment") }?.changed)
        assertEquals(true, add.segments?.first { it.text.contains("sentence") }?.changed)
        assertTrue(add.segments!!.filter { !it.changed }.joinToString("") { it.text }.contains("what you are doing"))
        assertEquals(del.text, del.segments!!.joinToString("") { it.text })
        assertEquals(add.text, add.segments!!.joinToString("") { it.text })
    }

    @Test
    fun dissimilarAndUnpairedLinesStayUnrefinedAndBlocksPairByPosition() {
        val far = LineDiff.refineWordDiffs(LineDiff.computeLineDiff("completely unrelated old line about apples", "nothing shared here whatsoever xyz"))
        assertNull(far.first { it.type == Kind.DEL }.segments)
        assertNull(far.first { it.type == Kind.ADD }.segments)
        assertNull(LineDiff.refineWordDiffs(LineDiff.computeLineDiff("a\nb", "a\nb\npure addition")).first { it.type == Kind.ADD }.segments)
        val ops = LineDiff.refineWordDiffs(
            LineDiff.computeLineDiff("first old line here\nsecond old line here", "first new line here\nsecond new line here"),
        )
        val dels = lines(ops, Kind.DEL)
        val adds = lines(ops, Kind.ADD)
        assertEquals(2, dels.size)
        assertEquals(2, adds.size)
        assertTrue(dels.all { it.segments != null } && adds.all { it.segments != null })
        assertTrue(adds[0].segments!!.first { it.changed }.text.contains("new"))
    }

    @Test
    fun wordDiffAndTokenizerMatchJsdiff() {
        assertEquals(
            listOf(
                WordChange("foo ", added = false, removed = false, count = 2),
                WordChange("bar", added = false, removed = true, count = 1),
                WordChange("qux", added = true, removed = false, count = 1),
                WordChange(" baz", added = false, removed = false, count = 2),
            ),
            LineDiff.diffWordsWithSpace("foo bar baz", "foo qux baz"),
        )
        assertEquals(emptyList<WordChange>(), LineDiff.diffWordsWithSpace("", ""))
        assertEquals(
            listOf("Čaj", ",", " ", "naïve", "  ", "x2", "\r\n", "\n", "\t", "😀", "ok"),
            LineDiff.wordsWithSpaceTokens("Čaj, naïve  x2\r\n\n\t😀ok"),
        )
        assertEquals(listOf("a", "×", "b", "\r", "c"), LineDiff.wordsWithSpaceTokens("a×b\rc"))
        val ops = LineDiff.refineWordDiffs(LineDiff.computeLineDiff("foo bar baz", "foo qux baz"))
        assertEquals(listOf(Segment(false, "foo "), Segment(true, "bar"), Segment(false, " baz")), ops[0].segments)
        assertEquals(listOf(Segment(false, "foo "), Segment(true, "qux"), Segment(false, " baz")), ops[1].segments)
    }

    @Test
    fun linesCompareByCodeUnitsAndKeepTheirCarriageReturn() {
        assertEquals("d:café|a:café", join(LineDiff.computeLineDiff("café", "café")))
        assertEquals("s:a\r|d:b|a:c", join(LineDiff.computeLineDiff("a\r\nb", "a\r\nc")))
    }

    @Test
    fun largeMiddlesFallBackToOneDelAndOneAddBlock() {
        val old = (0 until 1600).joinToString("\n") { "old $it" }
        val new = (0 until 1600).joinToString("\n") { "new $it" }
        val ops = LineDiff.computeLineDiff(old, new)
        assertEquals(3200, ops.size)
        assertTrue(ops.subList(0, 1600).all { it.type == Kind.DEL })
        assertTrue(ops.subList(1600, 3200).all { it.type == Kind.ADD })
    }

    @Test
    fun changedCountAndTheHeavyRewriteRule() {
        val small = LineDiff.computeLineDiff("a\nb", "c\nd")
        assertEquals(4, LineDiff.changedCount(small))
        assertFalse(LineDiff.isHeavyRewrite(small))
        val rewrite = LineDiff.computeLineDiff((0 until 30).joinToString("\n") { "old $it" }, (0 until 30).joinToString("\n") { "new $it" })
        assertEquals(60, LineDiff.changedCount(rewrite))
        assertTrue(LineDiff.isHeavyRewrite(rewrite))
        val base = (0 until 100).map { "line $it" }
        fun editFirst(n: Int) = LineDiff.computeLineDiff(
            base.joinToString("\n"),
            base.mapIndexed { i, line -> if (i < n) "edited $i" else line }.joinToString("\n"),
        )
        assertEquals(90, LineDiff.changedCount(editFirst(45)))
        assertTrue(LineDiff.isHeavyRewrite(editFirst(45)))
        assertEquals(50, LineDiff.changedCount(editFirst(25)))
        assertFalse(LineDiff.isHeavyRewrite(editFirst(25)))
    }

    @Test
    fun versionDiffBundlesTheSheetsValues() {
        val diff = VersionDiff("a\nold\nc", "a\nnew\nc")
        assertEquals("s:a|d:old|a:new|s:c", join(diff.ops))
        assertEquals(2, diff.changedCount)
        assertFalse(diff.isHeavyRewrite)
        assertFalse(diff.hasNoChanges)
        assertEquals(4, diff.rows.size)
        assertTrue(VersionDiff("same", "same").hasNoChanges)
        assertNull(VersionDiff("apples", "oranges").ops[0].segments)
        assertNotNull(VersionDiff("a b c d e", "z y x w v").ops[0].segments)
        assertTrue(LineDiff.hasNoChanges(emptyList()))
        assertFalse(LineDiff.hasNoChanges(LineDiff.collapseUnchanged(LineDiff.computeLineDiff("a", "b"))))
        assertEquals("⋯ 1 unchanged line ⋯", LineDiff.skipLabel(1))
        assertEquals("⋯ 13 unchanged lines ⋯", LineDiff.skipLabel(13))
    }
}
