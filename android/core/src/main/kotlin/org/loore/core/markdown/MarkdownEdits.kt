package org.loore.core.markdown

import org.loore.core.text.JsText

/**
 * Text edits behind the checklists (port of `MarkdownEdits.swift`, the web's
 * `markdownEdits.js`): a tick matches every `- [ ]` line whose label,
 * stripped of inline markdown, equals the item's plain text; "+" inserts a
 * sibling after the item and its children with the same indent and style.
 */
object MarkdownEdits {
    private val WS = JsText.WS

    private val image = Regex("""!\[([^\]]*)\]\([^)]*\)""")
    private val link = Regex("""\[([^\]]+)\]\([^)]*\)""")
    private val bold = Regex("""\*\*([^*]+?)\*\*""")
    private val boldUnderscore = Regex("""__([^_]+?)__""")
    private val strike = Regex("""~~([^~]+?)~~""")
    private val code = Regex("""`([^`]+?)`""")
    private val italic = Regex("""(?<![*A-Za-z0-9_])\*([^*\n]+?)\*(?![A-Za-z0-9_])""")
    private val italicUnderscore = Regex("""(?<![_A-Za-z0-9_])_([^_\n]+?)_(?![A-Za-z0-9_])""")
    private val checkboxLine = Regex("""^($WS*)- \[([ xX])\]$WS+(.+)""")
    private val itemLine = Regex("""^($WS*)([-*])$WS+(\[[ xX]\]$WS+)?(.*)$""")
    private val leading = Regex("""^($WS*)""")

    fun stripInlineMarkdown(text: String): String {
        var s = text
        for (r in listOf(image, link, bold, boldUnderscore, strike, code, italic, italicUnderscore)) {
            s = r.replace(s, "$1")
        }
        return s
    }

    private fun lines(content: String): List<String> = content.split("\n")

    fun toggleCheckbox(content: String, itemText: String, currentChecked: Boolean): String =
        lines(content).joinToString("\n") { line ->
            val m = checkboxLine.find(line) ?: return@joinToString line
            val label = m.groupValues[3]
            if (JsText.trim(stripInlineMarkdown(label)) != itemText) return@joinToString line
            val indent = m.groupValues[1]
            if (currentChecked) "$indent- [ ] $label" else "$indent- [x] $label"
        }

    fun insertItemAfter(content: String, afterItemText: String, newText: String): String {
        val text = JsText.trim(newText)
        if (text.isEmpty()) return content
        val lines = lines(content).toMutableList()
        var idx = -1
        var indent = ""
        var bullet = "-"
        var checkbox = ""
        for ((i, line) in lines.withIndex()) {
            val m = itemLine.find(line) ?: continue
            if (JsText.trim(stripInlineMarkdown(m.groupValues[4])) == afterItemText) {
                idx = i
                indent = m.groupValues[1]
                bullet = m.groupValues[2]
                checkbox = if (m.groups[3] != null) "[ ] " else ""
                break
            }
        }
        if (idx < 0) return content
        var insertAt = idx + 1
        var i = idx + 1
        while (i < lines.size) {
            val lead = leading.find(lines[i])?.groupValues?.get(1) ?: ""
            if (JsText.trim(lines[i]).isNotEmpty() && lead.length > indent.length) {
                insertAt = i + 1
                i += 1
            } else {
                break
            }
        }
        lines.add(insertAt, "$indent$bullet $checkbox$text")
        return lines.joinToString("\n")
    }
}
