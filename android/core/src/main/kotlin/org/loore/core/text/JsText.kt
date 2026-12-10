package org.loore.core.text

import java.text.BreakIterator

/**
 * The web's string operations, for rules ported from JavaScript
 * (`JSRegex.swift`). Kotlin strings are UTF-16 like JavaScript's, so lengths
 * and indexes match the web without conversion.
 */
object JsText {
    /** JavaScript `\s`: Unicode white space and line terminators. */
    const val WS = "[\\t\\n\\u000B\\f\\r \\u00A0\\u1680\\u2000-\\u200A\\u2028\\u2029\\u202F\\u205F\\u3000\\uFEFF]"

    /** JS `String.prototype.trim()`. */
    fun trim(s: String): String = s.trim { it.isWhitespace() || it == '﻿' || it == ' ' }

    /** JS `str.substring(0, n)` without leaving half a character (a surrogate pair or a combined emoji). */
    fun prefix(s: String, n: Int): String {
        if (s.length <= n) return s
        val it = BreakIterator.getCharacterInstance()
        it.setText(s)
        val cut = if (it.isBoundary(n)) n else it.preceding(n).coerceAtLeast(0)
        return s.substring(0, cut)
    }
}
