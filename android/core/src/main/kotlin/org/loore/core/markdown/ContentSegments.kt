package org.loore.core.markdown

/**
 * The custom syntax handled before markdown (port of `ContentSegments.swift`;
 * web `QuotedContent`): `{quote:N}`, `{quote_ext:N}` and the `{user_*}`
 * artifact placeholders split the content, and each text piece between them
 * is its own markdown document.
 */
sealed interface ContentSegment {
    data class Text(val markdown: String) : ContentSegment
    data class Quote(val id: Int) : ContentSegment
    data class ExternalQuote(val id: Int) : ContentSegment
    data class Artifact(val placeholder: ArtifactPlaceholder) : ContentSegment
}

/** `{user_<kind>}` placeholders in system-prompt nodes, with the web's labels. */
enum class ArtifactPlaceholder(val raw: String, val label: String) {
    PROFILE("profile", "User Profile"),
    TODO("todo", "User TODO"),
    RECENT_RAW("recent_raw", "Recent Context Raw"),
    RECENT("recent", "Recent Context Summary"),
    AI_PREFERENCES("ai_preferences", "AI Preferences"),
    MEMORY("memory", "Memory"),
    SCRATCHPAD("scratchpad", "Scratchpad"),
    INTENTIONS("intentions", "Intentions"),
}

object ContentSegmenter {
    /** `COMBINED_PATTERN` (recent_raw before recent, quote_ext before quote). */
    private val combined = Regex(
        "\\{quote_ext:([0-9]+)\\}|\\{quote:([0-9]+)\\}|\\{user_(profile|todo|recent_raw|recent|ai_preferences|memory|scratchpad|intentions)\\}",
    )
    private val quoteMarker = Regex("\\{quote(?:_ext)?:[0-9]+\\}")
    private val shareGuidance = Regex("\\{share_guidance\\}\\n?")
    private val externalGuidance = Regex("\\{external_content_guidance\\}\\n?")
    private val shareFence = Regex("^:::(?:share(?:[ \\t]+[A-Za-z]+)?)?[ \\t]*\\r?$", RegexOption.IGNORE_CASE)

    /** Replaces the guidance markers (and one following newline) with the texts the model received, or removes them. */
    fun applyGuidance(content: String, shareGuidance: String?, externalGuidance: String?): String {
        var s = content
        val share = shareGuidance.orEmpty()
        s = this.shareGuidance.replace(s) { if (share.isEmpty()) "" else share + "\n" }
        val external = externalGuidance.orEmpty()
        s = this.externalGuidance.replace(s) { if (external.isEmpty()) "" else external + "\n" }
        return s
    }

    /** Splits content on the markers, dropping empty pieces. */
    fun segments(content: String): List<ContentSegment> {
        val out = mutableListOf<ContentSegment>()
        var cursor = 0
        for (m in combined.findAll(content)) {
            if (m.range.first > cursor) out += ContentSegment.Text(content.substring(cursor, m.range.first))
            val (ext, quote, artifact) = m.destructured
            out += when {
                ext.isNotEmpty() -> ext.toIntOrNull()?.let { ContentSegment.ExternalQuote(it) } ?: ContentSegment.Text(m.value)
                quote.isNotEmpty() -> quote.toIntOrNull()?.let { ContentSegment.Quote(it) } ?: ContentSegment.Text(m.value)
                else -> ArtifactPlaceholder.entries.firstOrNull { it.raw == artifact }?.let { ContentSegment.Artifact(it) }
                    ?: ContentSegment.Text(m.value)
            }
            cursor = m.range.last + 1
        }
        if (cursor < content.length) out += ContentSegment.Text(content.substring(cursor))
        return out
    }

    fun hasQuoteMarkers(content: String?): Boolean = quoteMarker.containsMatchIn(content.orEmpty())

    /** The quote markers a text holds, joined (the refetch key). */
    fun quoteMarkerKey(content: String?): String = quoteMarker.findAll(content.orEmpty()).joinToString(",") { it.value }

    /** A reply's text while it is written: quote markers removed and `:::share` fence lines dropped. */
    fun partialReplyText(text: String?): String =
        quoteMarker.replace(text.orEmpty(), "").split("\n").filterNot { shareFence.matches(it) }.joinToString("\n")
}
