package org.loore.core.text

import org.loore.core.model.GleanSources

/**
 * The collapsed card text rules of the web's `Bubble` (`splitPreview` and the
 * thread-name rule), pinned by `Bubble.test.js` (port of `BubblePreview` in
 * `Features/Thread/Bubble.swift`).
 */
object BubblePreview {
    data class Split(val title: String, val body: String, val isHeading: Boolean)

    data class Display(val heading: String, val body: String)

    private val headingMarker = Regex("^#${JsText.WS}+")
    private val errandHeading = Regex("^### (Errand${JsText.WS}+|(?=What came back\\n))", RegexOption.MULTILINE)
    private val quoteMarker = Regex("[ \\t]*\\{quote(?:_ext)?:[0-9]+\\}[ \\t]*")
    private val spacesBeforeNewline = Regex(" +\\n")
    private val manyNewlines = Regex("\\n{3,}")
    private val whitespaceRun = Regex("${JsText.WS}+")

    /** First line (a leading `# ` stripped) and the rest, trimmed. */
    fun split(text: String?): Split {
        val raw = text ?: ""
        val isHeading = headingMarker.containsMatchIn(raw)
        val display = headingMarker.replaceFirst(raw, "")
        val newline = display.indexOf('\n')
        return Split(
            title = if (newline > 0) display.substring(0, newline) else display,
            body = if (newline > 0) JsText.trim(display.substring(newline + 1)) else "",
            isHeading = isHeading,
        )
    }

    /** Title and body a card shows. A thread name replaces the title; the first line is dropped only when it was a heading. */
    fun display(text: String?, threadName: String?): Display {
        val parts = split(text)
        val name = JsText.trim(threadName ?: "")
        val heading = name.ifEmpty { parts.title }
        val body = if (name.isNotEmpty() && !parts.isHeading) JsText.trim(text ?: "") else parts.body
        return Display(heading, body)
    }

    /** Quote markers read as raw markup in a card, so they are left out (web `stripQuoteMarkers`). */
    fun stripQuoteMarkers(text: String): String {
        var s = quoteMarker.replace(text, " ")
        s = spacesBeforeNewline.replace(s, "\n")
        s = manyNewlines.replace(s, "\n\n")
        return JsText.trim(s)
    }

    /**
     * On a card of an AI reply the heading over an errand's offer, and the
     * one over what an errand brought back, are left out; their text stays
     * (web `Bubble`, A.240).
     */
    fun withoutErrandHeading(text: String): String = errandHeading.replaceFirst(text, "")

    /** Whether the collapsed card hides something (title > 120, body > 250, > 2 lines). */
    fun canExpand(content: String?, text: String?): Boolean {
        if (content == null) return false
        val parts = split(text)
        return parts.title.length > 120 || parts.body.length > 250 || parts.body.split("\n").size > 2
    }

    /** Prompt tags: a glean's prompt is "Glean" (or with its source); others capitalised, `_` as a space. */
    fun promptLabel(key: String, severalSources: Boolean = false): String {
        GleanSources.promptTag(key, severalSources)?.let { return it }
        if (key.isEmpty()) return key
        return (key.substring(0, 1).uppercase() + key.substring(1)).replace("_", " ")
    }

    /** The collapsed heading: at most 120 characters, then "...". */
    fun cardHeading(heading: String): String =
        if (heading.length > 120) JsText.prefix(heading, 120) + "..." else heading

    /**
     * The collapsed body: at most 250 characters, then "...", with runs of
     * white space (newlines included) shown as one space, as the web's
     * `white-space: normal`.
     */
    fun cardBody(body: String): String {
        val cut = if (body.length > 250) JsText.prefix(body, 250) + "..." else body
        return whitespaceRun.replace(cut, " ")
    }
}
