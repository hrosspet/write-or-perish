package org.loore.core.feature

import org.loore.core.text.JsText

/**
 * Proposals in an AI reply (port of `ProposalParser.swift`, itself a port of
 * the web's `ProposalInline.js` with its jest cases): `### Completed`,
 * `### New Tasks`, `### Priority Order`, `### Note` (Todo changes), an issue
 * (title, description, category), feedback (and its category), and
 * `:::share <type>` fenced blocks (the legacy `### Share` headings too).
 */
object ProposalParser {
    data class Sections(
        val completed: String? = null,
        val newTasks: String? = null,
        val priority: String? = null,
        val note: String? = null,
        val issueTitle: String? = null,
        val issueDescription: String? = null,
        val issueCategory: String? = null,
        val feedback: String? = null,
        val feedbackCategory: String? = null,
        val share: String? = null,
        val shareType: String? = null,
    )

    data class ShareBlock(val content: String, val type: String)

    data class PriorityItem(val text: String, val hint: String)

    private val WS = JsText.WS
    private val shareFenceOpen = Regex("""^:::share(?:[ \t]+([A-Za-z]+))?[ \t]*\r?$""", RegexOption.IGNORE_CASE)
    private val shareFenceClose = Regex("""^:::[ \t]*\r?$""")
    private val heading = Regex("""^###$WS+(.+)""")
    private val headingSplit = Regex("""^###$WS+""", RegexOption.MULTILINE)

    private fun lines(text: String) = text.split("\n")
    private fun trim(s: String) = JsText.trim(s)

    fun stripBold(text: String): String = Regex("""__(.+?)__""").replace(Regex("""\*\*(.+?)\*\*""").replace(text, "$1"), "$1")

    fun stripProposalTag(text: String): String = Regex("""$WS*\[\w+-proposal:[^\]]*\]""").replace(text, "")

    private fun isOpenFence(line: String) = shareFenceOpen.containsMatchIn(line)
    private fun isCloseFence(line: String) = shareFenceClose.containsMatchIn(line)

    fun hasShareBlocks(text: String?): Boolean = !text.isNullOrEmpty() && lines(text).any(::isOpenFence)

    fun parseShareBlocks(text: String?): List<ShareBlock> {
        if (text.isNullOrEmpty()) return emptyList()
        val shares = mutableListOf<ShareBlock>()
        var type: String? = null
        var body = mutableListOf<String>()
        fun flush() {
            val t = type ?: return
            val content = trim(body.joinToString("\n"))
            if (content.isNotEmpty()) shares += ShareBlock(content, t)
            type = null
            body = mutableListOf()
        }
        for (line in lines(text)) {
            if (type != null) {
                if (isCloseFence(line)) flush() else body += line
                continue
            }
            shareFenceOpen.find(line)?.let { m -> type = m.groupValues[1].lowercase() }
        }
        flush()
        if (shares.isNotEmpty()) return shares
        val legacy = parseOrientResponse(text)
        val share = legacy.share
        return if (!share.isNullOrEmpty()) listOf(ShareBlock(share, legacy.shareType ?: "")) else emptyList()
    }

    fun parseTodoItems(text: String): List<String> = lines(text)
        .map { line -> trim(Regex("""^\[[ xX]\]$WS*""").replaceFirst(Regex("""^[-*]$WS*""").replaceFirst(line, ""), "")) }
        .map(::stripBold)
        .filter { it.isNotEmpty() }

    fun parsePriorityItems(text: String): List<PriorityItem> = lines(text)
        .filter { trim(it).isNotEmpty() }
        .map { line ->
            var cleaned = Regex("""^\d+[.)]$WS*""").replaceFirst(line, "")
            cleaned = Regex("""^[-*]$WS*""").replaceFirst(cleaned, "")
            cleaned = trim(Regex("""^\[[ xX]\]$WS*""").replaceFirst(cleaned, ""))
            Regex("""^(.+?)$WS*[—–]$WS*(.+)$""").find(cleaned)?.let { m ->
                return@map PriorityItem(stripBold(trim(m.groupValues[1])), trim(m.groupValues[2]))
            }
            Regex("""^(.+?)$WS*\(([^)]+)\)$WS*$""").find(cleaned)?.let { m ->
                return@map PriorityItem(stripBold(trim(m.groupValues[1])), trim(m.groupValues[2]))
            }
            PriorityItem(stripBold(cleaned), "")
        }
        .filter { it.text.isNotEmpty() }

    fun stripShareBlocks(text: String): String {
        val out = mutableListOf<String>()
        var inFence = false
        for (line in lines(text)) {
            if (inFence) {
                if (isCloseFence(line)) inFence = false
                continue
            }
            if (isOpenFence(line)) {
                inFence = true
                continue
            }
            out += line
        }
        return out.joinToString("\n")
    }

    fun parseOrientResponse(text: String): Sections {
        var s = Sections()
        val parts = headingSplit.split(stripShareBlocks(text))
        for (part in parts.drop(1)) {
            if (trim(part).isEmpty()) continue
            val firstNewline = part.indexOf('\n')
            if (firstNewline < 0) continue
            val h = trim(part.substring(0, firstNewline)).lowercase()
            val body = trim(part.substring(firstNewline + 1))
            fun firstLine(x: String) = trim(lines(x).first()).lowercase()
            s = when {
                h.contains("completed") -> s.copy(completed = body)
                h.contains("new task") -> s.copy(newTasks = body)
                h.contains("priority") -> s.copy(priority = body)
                h.contains("note") -> s.copy(note = stripProposalTag(body))
                h.contains("issue title") || h == "title" -> s.copy(issueTitle = trim(stripProposalTag(body)))
                h == "description" -> s.copy(issueDescription = trim(stripProposalTag(body)))
                h == "category" -> s.copy(issueCategory = firstLine(stripProposalTag(body)))
                h == "feedback" -> s.copy(feedback = trim(stripProposalTag(body)))
                h == "feedback category" -> s.copy(feedbackCategory = firstLine(stripProposalTag(body)))
                h == "share" -> s.copy(share = trim(stripProposalTag(body)))
                h == "share type" -> s.copy(shareType = firstLine(stripProposalTag(body)))
                else -> s
            }
        }
        return s
    }

    fun hasProposalSections(text: String?): Boolean {
        if (text.isNullOrEmpty()) return false
        if (hasShareBlocks(text)) return true
        val headings = lines(stripShareBlocks(text)).mapNotNull { heading.find(it)?.groupValues?.get(1)?.lowercase() }
        val taskKeywords = listOf("completed", "new task", "new tasks", "priority")
        val hasTodo = headings.any { h -> taskKeywords.any { h.contains(it) } }
        val hasIssue = headings.any { it.contains("issue title") || it == "title" } && headings.any { it.contains("description") }
        return hasTodo || hasIssue || headings.any { it == "feedback" } || headings.any { it == "share" }
    }

    private val sectionOrder = listOf("completed", "new task")
    private val sectionTitles = mapOf("completed" to "Completed", "new task" to "New Tasks")

    /** A tick or untick in the proposal card: the item moves between Completed and New Tasks, sections made as needed. */
    fun moveProposalItem(content: String, itemText: String, from fromSection: String, to toSection: String, prepend: Boolean = false): String {
        val lines = lines(content).toMutableList()
        data class Section(val heading: String, val start: Int, var end: Int)
        val sections = mutableListOf<Section>()
        for ((i, line) in lines.withIndex()) {
            val m = heading.find(line) ?: continue
            if (sections.isNotEmpty()) sections.last().end = i
            sections += Section(trim(m.groupValues[1]).lowercase(), i, lines.size)
        }
        if (sections.isNotEmpty()) sections.last().end = lines.size
        val from = sections.firstOrNull { it.heading.contains(fromSection) } ?: return content
        val to = sections.firstOrNull { it.heading.contains(toSection) }
        var matchIdx = -1
        var rawLine = ""
        for (i in (from.start + 1) until from.end) {
            var s = Regex("""^[-*]$WS*""").replaceFirst(lines[i], "")
            s = Regex("""^\[[ xX]\]$WS*""").replaceFirst(s, "")
            s = trim(Regex("""^\d+[.)]$WS*""").replaceFirst(s, ""))
            if (stripBold(s) == itemText) {
                matchIdx = i
                rawLine = lines[i]
                break
            }
        }
        if (matchIdx < 0) return content
        lines.removeAt(matchIdx)
        if (to != null) {
            var toInsert = -1
            for ((i, line) in lines.withIndex()) {
                val m = heading.find(line) ?: continue
                if (trim(m.groupValues[1]).lowercase().contains(toSection)) {
                    toInsert = i + 1
                    if (!prepend) {
                        while (toInsert < lines.size && !heading.containsMatchIn(lines[toInsert]) && trim(lines[toInsert]).isNotEmpty()) {
                            toInsert += 1
                        }
                    }
                    break
                }
            }
            if (toInsert >= 0) lines.add(toInsert, rawLine)
        } else {
            val newHeading = "### ${sectionTitles[toSection] ?: toSection}"
            fun rank(key: String) = sectionOrder.indexOf(key)
            if (rank(toSection) >= 0 && rank(toSection) < rank(fromSection)) {
                lines.addAll(from.start, listOf(newHeading, rawLine, ""))
            } else {
                var last = from.start
                for (i in (from.start + 1) until (from.end - 1)) if (trim(lines[i]).isNotEmpty()) last = i
                lines.addAll(last + 1, listOf("", newHeading, rawLine))
            }
        }
        return lines.joinToString("\n")
    }

    /** The reply's own words before and after its proposal sections and share fences. */
    fun splitProposalText(text: String?, shareOnly: Boolean = false): Pair<String, String> {
        if (text.isNullOrEmpty()) return "" to ""
        val before = mutableListOf<String>()
        val after = mutableListOf<String>()
        var inProposal = false
        var valueSection = false
        var valueConsumed = false
        var seenProposal = false
        val proposalHeadings = mutableListOf("completed", "new task", "new tasks", "priority", "priority order",
            "issue title", "title", "description", "category", "feedback")
        val hasTaskSection = !shareOnly &&
            Regex("""^###$WS+.*(completed|new task|priority)""", setOf(RegexOption.MULTILINE, RegexOption.IGNORE_CASE))
                .containsMatchIn(stripShareBlocks(text))
        if (hasTaskSection) proposalHeadings += "note"
        val exactProposalHeadings = listOf("share", "share type")
        fun isValueHeading(h: String) = h == "category" || h == "feedback category" || h == "share type"
        fun keep(line: String) {
            if (seenProposal) after += line else before += line
        }
        var inShareFence = false
        for (line in lines(text)) {
            if (inShareFence) {
                if (isCloseFence(line)) inShareFence = false
                continue
            }
            if (isOpenFence(line)) {
                inShareFence = true
                inProposal = false
                valueSection = false
                seenProposal = true
                continue
            }
            val headingMatch = if (shareOnly) null else heading.find(line)
            if (headingMatch != null) {
                val h = trim(headingMatch.groupValues[1]).lowercase()
                if (proposalHeadings.any { h.contains(it) || h == it } || h in exactProposalHeadings) {
                    inProposal = true
                    valueSection = isValueHeading(h)
                    valueConsumed = false
                    seenProposal = true
                    continue
                } else {
                    inProposal = false
                    valueSection = false
                }
            }
            if (inProposal && valueSection) {
                if (trim(line).isEmpty()) continue
                if (!valueConsumed) {
                    valueConsumed = true
                    continue
                }
                inProposal = false
                valueSection = false
                keep(line)
                continue
            }
            if (!inProposal) keep(line)
        }
        return trim(before.joinToString("\n")) to trim(after.joinToString("\n"))
    }

    fun stripProposalSections(text: String?): String {
        if (text.isNullOrEmpty()) return text ?: ""
        val (before, after) = splitProposalText(text)
        return listOf(before, after).filter { it.isNotEmpty() }.joinToString("\n\n")
    }
}
