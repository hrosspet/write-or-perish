package org.loore.core.text

/**
 * Line diff for version history (port of `LineDiff.swift` / the web's
 * `utils/diff.js`: `computeLineDiff`, `refineWordDiffs`, `collapseUnchanged`)
 * plus the counts the history sheet derives from it. Kotlin strings compare
 * by UTF-16 units, as JS `===` does.
 */
object LineDiff {
    enum class Kind(val letter: Char) { SAME('s'), ADD('a'), DEL('d') }

    /** A run of a paired line: [changed] marks words that differ. */
    data class Segment(val changed: Boolean, val text: String)

    /** One line of the diff; [segments] is set on paired del/add lines that are alike enough. */
    data class Op(val type: Kind, val text: String, val segments: List<Segment>? = null)

    /** A display row: a line, or a fold of [Skip.count] unchanged lines. */
    sealed interface Row {
        data class Line(val op: Op) : Row
        data class Skip(val count: Int) : Row
    }

    /** One change object of jsdiff's `diffWordsWithSpace`. */
    data class WordChange(val value: String, val added: Boolean, val removed: Boolean, val count: Int)

    /** Past this many differing lines the middle is one del block and one add block. */
    const val LCS_LINE_CAP = 1500

    /** Paired lines get word segments from this similarity up. */
    const val WORD_REFINE_MIN_SIMILARITY = 0.4

    /** Trim the common prefix and suffix, then LCS on the middle (coarse past [LCS_LINE_CAP]). */
    fun computeLineDiff(oldText: String?, newText: String?): List<Op> {
        val a = (oldText ?: "").split("\n")
        val b = (newText ?: "").split("\n")
        val interner = HashMap<String, Int>()
        fun id(s: String) = interner.getOrPut(s) { interner.size }
        val ia = IntArray(a.size) { id(a[it]) }
        val ib = IntArray(b.size) { id(b[it]) }
        var start = 0
        while (start < a.size && start < b.size && ia[start] == ib[start]) start++
        var endA = a.size
        var endB = b.size
        while (endA > start && endB > start && ia[endA - 1] == ib[endB - 1]) {
            endA--
            endB--
        }
        val ops = ArrayList<Op>(a.size + b.size)
        for (i in 0 until start) ops += Op(Kind.SAME, a[i])
        val n = endA - start
        val m = endB - start
        if (n > LCS_LINE_CAP || m > LCS_LINE_CAP) {
            for (i in start until endA) ops += Op(Kind.DEL, a[i])
            for (j in start until endB) ops += Op(Kind.ADD, b[j])
        } else if (n > 0 || m > 0) {
            val w = m + 1
            // (n+1) x (m+1) LCS lengths, row-major; at most 1500, so a short is enough.
            val table = ShortArray((n + 1) * w)
            for (i in n - 1 downTo 0) {
                for (j in m - 1 downTo 0) {
                    table[i * w + j] = if (ia[start + i] == ib[start + j]) {
                        (table[(i + 1) * w + j + 1] + 1).toShort()
                    } else {
                        maxOf(table[(i + 1) * w + j], table[i * w + j + 1])
                    }
                }
            }
            var i = 0
            var j = 0
            while (i < n && j < m) {
                when {
                    ia[start + i] == ib[start + j] -> {
                        ops += Op(Kind.SAME, a[start + i])
                        i++
                        j++
                    }
                    table[(i + 1) * w + j] >= table[i * w + j + 1] -> ops += Op(Kind.DEL, a[start + i++])
                    else -> ops += Op(Kind.ADD, b[start + j++])
                }
            }
            while (i < n) ops += Op(Kind.DEL, a[start + i++])
            while (j < m) ops += Op(Kind.ADD, b[start + j++])
        }
        for (i in endA until a.size) ops += Op(Kind.SAME, a[i])
        return ops
    }

    /** Within each del-run→add-run block, the i-th deleted and i-th added lines get word segments when alike enough. */
    fun refineWordDiffs(input: List<Op>): List<Op> {
        val ops = input.toMutableList()
        var i = 0
        while (i < ops.size) {
            if (ops[i].type != Kind.DEL) {
                i++
                continue
            }
            val delStart = i
            while (i < ops.size && ops[i].type == Kind.DEL) i++
            val addStart = i
            while (i < ops.size && ops[i].type == Kind.ADD) i++
            val pairs = minOf(addStart - delStart, i - addStart)
            for (k in 0 until pairs) {
                refinePair(ops[delStart + k].text, ops[addStart + k].text)?.let { (del, add) ->
                    ops[delStart + k] = ops[delStart + k].copy(segments = del)
                    ops[addStart + k] = ops[addStart + k].copy(segments = add)
                }
            }
        }
        return ops
    }

    /** Similarity = unchanged UTF-16 units / the longer line's length. */
    private fun refinePair(delText: String, addText: String): Pair<List<Segment>, List<Segment>>? {
        val parts = diffWordsWithSpace(delText, addText)
        val common = parts.filter { !it.added && !it.removed }.sumOf { it.value.length }
        val similarity = common.toDouble() / maxOf(delText.length, addText.length, 1).toDouble()
        if (similarity < WORD_REFINE_MIN_SIMILARITY) return null
        val del = parts.filter { !it.added }.map { Segment(it.removed, it.value) }
        val add = parts.filter { !it.removed }.map { Segment(it.added, it.value) }
        return del to add
    }

    /** Folds long unchanged runs, keeping [context] lines next to each change (none at the document's ends). */
    fun collapseUnchanged(ops: List<Op>, context: Int = 2): List<Row> {
        val rows = mutableListOf<Row>()
        val sameRun = mutableListOf<Op>()
        fun flush(isLast: Boolean) {
            if (sameRun.isEmpty()) return
            val keepHead = if (rows.isEmpty()) 0 else context
            val keepTail = if (isLast) 0 else context
            if (sameRun.size > keepHead + keepTail + 1) {
                sameRun.take(keepHead).forEach { rows += Row.Line(it) }
                rows += Row.Skip(sameRun.size - keepHead - keepTail)
                sameRun.takeLast(keepTail).forEach { rows += Row.Line(it) }
            } else {
                sameRun.forEach { rows += Row.Line(it) }
            }
            sameRun.clear()
        }
        for (op in ops) {
            if (op.type == Kind.SAME) {
                sameRun += op
            } else {
                flush(isLast = false)
                rows += Row.Line(op)
            }
        }
        flush(isLast = true)
        return rows
    }

    fun changedCount(ops: List<Op>) = ops.count { it.type != Kind.SAME }

    /** More than half the ops changed and more than 40 of them: the sheet opens such a version in Full text. */
    fun isHeavyRewrite(ops: List<Op>): Boolean {
        val changed = changedCount(ops)
        return changed > ops.size * 0.5 && changed > 40
    }

    fun hasNoChanges(rows: List<Row>) = rows.all { it !is Row.Line || it.op.type == Kind.SAME }

    fun skipLabel(count: Int) = "⋯ $count unchanged ${if (count == 1) "line" else "lines"} ⋯"

    private class Component(val count: Int, val added: Boolean, val removed: Boolean, val previous: Component?)
    private class Path(var oldPos: Int, var last: Component?)

    /** jsdiff `diffWordsWithSpace`: its tokenizer and the base Myers diff, without post-processing. */
    fun diffWordsWithSpace(oldStr: String, newStr: String): List<WordChange> {
        val oldTokens = wordsWithSpaceTokens(oldStr)
        val newTokens = wordsWithSpaceTokens(newStr)
        val interner = HashMap<String, Int>()
        fun id(s: String) = interner.getOrPut(s) { interner.size }
        val oldIds = IntArray(oldTokens.size) { id(oldTokens[it]) }
        val newIds = IntArray(newTokens.size) { id(newTokens[it]) }
        val oldLen = oldIds.size
        val newLen = newIds.size
        fun extractCommon(path: Path, diagonal: Int): Int {
            var oldPos = path.oldPos
            var newPos = oldPos - diagonal
            var common = 0
            while (newPos + 1 < newLen && oldPos + 1 < oldLen && oldIds[oldPos + 1] == newIds[newPos + 1]) {
                newPos++
                oldPos++
                common++
            }
            if (common > 0) path.last = Component(common, added = false, removed = false, previous = path.last)
            path.oldPos = oldPos
            return newPos
        }
        fun addToPath(path: Path, added: Boolean, removed: Boolean, oldPosInc: Int): Path {
            val last = path.last
            return if (last != null && last.added == added && last.removed == removed) {
                Path(path.oldPos + oldPosInc, Component(last.count + 1, added, removed, last.previous))
            } else {
                Path(path.oldPos + oldPosInc, Component(1, added, removed, last))
            }
        }
        fun buildValues(lastComponent: Component?): List<WordChange> {
            val components = generateSequence(lastComponent) { it.previous }.toList().asReversed()
            val out = mutableListOf<WordChange>()
            var newPos = 0
            var oldPos = 0
            for (c in components) {
                val value: String
                if (!c.removed) {
                    value = newTokens.subList(newPos, newPos + c.count).joinToString("")
                    newPos += c.count
                    if (!c.added) oldPos += c.count
                } else {
                    value = oldTokens.subList(oldPos, oldPos + c.count).joinToString("")
                    oldPos += c.count
                }
                out += WordChange(value, c.added, c.removed, c.count)
            }
            return out
        }
        val maxEditLength = newLen + oldLen
        val offset = maxEditLength + 1
        val bestPath = arrayOfNulls<Path>(2 * maxEditLength + 3)
        val seed = Path(-1, null)
        var newPos = extractCommon(seed, 0)
        bestPath[offset] = seed
        if (seed.oldPos + 1 >= oldLen && newPos + 1 >= newLen) return buildValues(seed.last)
        var minDiagonal = Int.MIN_VALUE
        var maxDiagonal = Int.MAX_VALUE
        for (editLength in 1..maxEditLength) {
            var diagonal = maxOf(minDiagonal, -editLength)
            while (diagonal <= minOf(maxDiagonal, editLength)) {
                val removePath = bestPath[offset + diagonal - 1]
                val addPath = bestPath[offset + diagonal + 1]
                if (removePath != null) bestPath[offset + diagonal - 1] = null
                val canAdd = addPath != null && (addPath.oldPos - diagonal).let { it in 0 until newLen }
                val canRemove = removePath != null && removePath.oldPos + 1 < oldLen
                if (!canAdd && !canRemove) {
                    bestPath[offset + diagonal] = null
                    diagonal += 2
                    continue
                }
                val basePath = if (!canRemove || (canAdd && removePath!!.oldPos < addPath!!.oldPos)) {
                    addToPath(addPath!!, added = true, removed = false, oldPosInc = 0)
                } else {
                    addToPath(removePath!!, added = false, removed = true, oldPosInc = 1)
                }
                newPos = extractCommon(basePath, diagonal)
                if (basePath.oldPos + 1 >= oldLen && newPos + 1 >= newLen) return buildValues(basePath.last)
                bestPath[offset + diagonal] = basePath
                if (basePath.oldPos + 1 >= oldLen) maxDiagonal = minOf(maxDiagonal, diagonal - 1)
                if (newPos + 1 >= newLen) minDiagonal = maxOf(minDiagonal, diagonal + 1)
                diagonal += 2
            }
        }
        return emptyList() // Unreachable: the edit graph is always crossed within maxEditLength.
    }

    /** jsdiff's `WordsWithSpaceDiff.tokenize`, on code points like the `u` flag. */
    fun wordsWithSpaceTokens(value: String): List<String> {
        val tokens = mutableListOf<String>()
        var i = 0
        fun cp(at: Int) = value.codePointAt(at)
        fun next(at: Int) = at + Character.charCount(cp(at))
        while (i < value.length) {
            val c = cp(i)
            var end = next(i)
            if (c == '\r'.code && end < value.length && value[end] == '\n') {
                end++
            } else if (c == '\n'.code) {
                // a single newline token
            } else if (isExtendedWordChar(c)) {
                while (end < value.length && isExtendedWordChar(cp(end))) end = next(end)
            } else if (isJSWhitespace(c) && c != '\r'.code) {
                while (end < value.length && isJSWhitespace(cp(end)) && value[end] != '\n' && value[end] != '\r') end = next(end)
            }
            tokens += value.substring(i, end)
            i = end
        }
        return tokens
    }

    /** jsdiff `extendedWordChars`: ASCII word characters plus most Latin letters with diacritics. */
    fun isExtendedWordChar(c: Int): Boolean = when (c) {
        in 0x61..0x7A, in 0x41..0x5A, in 0x30..0x39, 0x5F -> true
        0xAD, in 0xC0..0xD6, in 0xD8..0xF6, in 0xF8..0x2C6, in 0x2C8..0x2D7, in 0x2DE..0x2FF, in 0x1E00..0x1EFF -> true
        else -> false
    }

    /** JS regex `\s`. */
    fun isJSWhitespace(c: Int): Boolean = when (c) {
        in 0x09..0x0D, 0x20, 0xA0, 0x1680, in 0x2000..0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF -> true
        else -> false
    }
}

/** One version against the next older one: word-refined line ops plus the sheet's derived values. */
class VersionDiff private constructor(val ops: List<LineDiff.Op>) {
    constructor(old: String?, new: String?) : this(LineDiff.refineWordDiffs(LineDiff.computeLineDiff(old, new)))

    val changedCount: Int get() = LineDiff.changedCount(ops)
    val isHeavyRewrite: Boolean get() = LineDiff.isHeavyRewrite(ops)
    val rows: List<LineDiff.Row> by lazy { LineDiff.collapseUnchanged(ops, context = 2) }
    val hasNoChanges: Boolean get() = LineDiff.hasNoChanges(rows)

    companion object {
        /** Lines the server already diffed, word-refined. */
        fun fromLines(lines: List<LineDiff.Op>) = VersionDiff(LineDiff.refineWordDiffs(lines))
    }
}
