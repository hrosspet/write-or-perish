package org.loore.core.feature

import org.loore.core.text.JsText

/**
 * A link shared into Loore from another app (Android's share sheet,
 * `ACTION_SEND` with text): the web's share target (`linkFromShare` in
 * `SaveLinkField.js`) reads `save`, `text` and `title`; Android sends the
 * text (`EXTRA_TEXT`, where apps put the link, often after a title) and a
 * subject (`EXTRA_SUBJECT`, a page's title). The link opens "Save a
 * reference" with the field filled; nothing is saved until the person
 * presses Save.
 */
object SharedLink {
    /**
     * When the shared text holds no link. The web opens References without a
     * sentence; these are the iPhone share extension's words (`ShareSave.swift`).
     */
    const val NO_LINK = "There is no web link in what you shared. Loore saves pages and links."

    /** How much of the text and of the subject is read: apps put the link first, or after a title or a sentence. */
    const val READ_LENGTH = 8_000

    private val WHOLE_LINK = Regex("^https?://\\S+$", RegexOption.IGNORE_CASE)
    private val LINK_IN_TEXT = Regex("https?://[^\\s<>\"']+", RegexOption.IGNORE_CASE)

    /** What ends a sentence around a link rather than the link: dropped from its end. */
    private const val TRAILING = ".,;:!?)]}'\""

    /** The first http(s) link in the first [READ_LENGTH] characters of [text], else of [subject]; null when neither has one. */
    fun from(text: String?, subject: String?): String? {
        for (raw in listOf(text, subject)) {
            val value = JsText.trim((raw ?: continue).take(READ_LENGTH))
            if (WHOLE_LINK.matches(value)) return value
            LINK_IN_TEXT.find(value)?.let { return withoutTrailing(it.value) }
        }
        return null
    }

    private fun withoutTrailing(link: String): String {
        var end = link.length
        while (end > 0 && link[end - 1] in TRAILING) end--
        return link.substring(0, end)
    }
}
