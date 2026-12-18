package org.loore.core.markdown

/**
 * GFM autolink literals (port of the iPhone's `AutolinkScanner`): `https://…`,
 * `http://…`, `www.…` and bare emails, with the spec's trailing-punctuation
 * and parenthesis rules. The app's own scanner, not commonmark's extension,
 * so its results match the iPhone's tests.
 */
object AutolinkScanner {
    private val url = Regex("""(?<![A-Za-z0-9])(?:https?://|(?<![^\s*_~(])www\.)[^\s<]+""")
    private val email = Regex("""(?<![A-Za-z0-9.+_-])[A-Za-z0-9.+_-]+@[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+""")
    private val entity = Regex("""&[A-Za-z0-9]+;$""")

    fun split(text: String): List<MdInline> {
        data class Found(val start: Int, val end: Int, val visible: String, val href: String)
        val found = mutableListOf<Found>()
        for (m in url.findAll(text)) {
            val trimmed = trimTrailing(m.value)
            if (!isValidDomain(trimmed)) continue
            val href = if (trimmed.lowercase().startsWith("www.")) "http://$trimmed" else trimmed
            found += Found(m.range.first, m.range.first + trimmed.length, trimmed, href)
        }
        for (m in email.findAll(text)) {
            val raw = m.value.trimEnd('.')
            if (raw.isEmpty() || raw.last() == '-' || raw.last() == '_') continue
            val start = m.range.first
            val end = start + raw.length
            if (found.any { it.start < end && start < it.end }) continue
            found += Found(start, end, raw, "mailto:$raw")
        }
        if (found.isEmpty()) return listOf(MdInline.Text(text))
        val out = mutableListOf<MdInline>()
        var cursor = 0
        for (f in found.sortedBy { it.start }) {
            if (f.start < cursor) continue
            if (f.start > cursor) out += MdInline.Text(text.substring(cursor, f.start))
            out += MdInline.Link(f.href, listOf(MdInline.Text(f.visible)))
            cursor = f.end
        }
        if (cursor < text.length) out += MdInline.Text(text.substring(cursor))
        return out
    }

    /** Drops trailing punctuation, unbalanced closing parentheses or brackets and a trailing entity, repeatedly. */
    fun trimTrailing(link: String): String {
        var s = link
        while (true) {
            val last = s.lastOrNull() ?: return s
            if (last in "?!.,:*_~\"'") {
                s = s.dropLast(1)
                continue
            }
            if (last == ')' || last == ']') {
                val open = if (last == ')') '(' else '['
                if (s.count { it == last } > s.count { it == open }) {
                    s = s.dropLast(1)
                    continue
                }
            }
            if (last == ';') {
                val m = entity.find(s)
                if (m != null) {
                    s = s.dropLast(m.value.length)
                    continue
                }
            }
            return s
        }
    }

    /** Labels of letters, digits, `-`, `_`; no underscore in the last two; `www.` needs a further period. */
    fun isValidDomain(link: String): Boolean {
        val lower = link.lowercase()
        val rest = when {
            lower.startsWith("https://") -> link.drop(8)
            lower.startsWith("http://") -> link.drop(7)
            else -> link
        }
        val domain = rest.takeWhile { it.isLetterOrDigit() || it == '-' || it == '_' || it == '.' }
        val labels = domain.split(".")
        if (labels.first().isEmpty()) return false
        if (lower.startsWith("www.") && labels.count { it.isNotEmpty() } < 2) return false
        return labels.takeLast(2).none { it.contains('_') }
    }
}
