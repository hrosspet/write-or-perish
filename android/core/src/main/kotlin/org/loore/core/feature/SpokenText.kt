package org.loore.core.feature

/**
 * A recording's text in a form's box, while it is dictated or recovered (port
 * of `SpokenText.swift`). The server answers the whole text so far each time,
 * and the person may write in the box meanwhile: what they write stays, and
 * what the recording adds goes after it. [box]: the form's text when the
 * recording begins.
 */
internal class SpokenText(box: String = "") {
    /** The box as the person last left it, and what of the recording's text stood in it then. */
    private var written = box
    private var inWritten = ""

    /** The recording's text and the whole box as they were last put together. */
    private var spoken = ""
    private var shown = box

    /** Whether words of the recording have come. */
    val hasWords: Boolean get() = spoken.isNotEmpty()

    /** The text for the [box], with the recording's [text] as it is now. */
    fun put(text: String, box: String): String {
        if (box != shown) {
            written = box
            inWritten = spoken
        }
        spoken = text
        shown = join(written, inWritten, text)
        return shown
    }

    /** "Discard draft" while the recording goes on: what was written goes, its text so far stays in the box. */
    fun discardWritten(): String {
        written = ""
        inWritten = ""
        shown = spoken
        return shown
    }

    /** The text for the [box] when the form doesn't get the recording after all: as the person last left it. */
    fun without(box: String): String = if (box == shown) written else box

    private companion object {
        /** A word, and where it stands in its text. */
        class Word(val text: String, val start: Int) {
            val end: Int get() = start + text.length
        }

        fun words(text: String): List<Word> {
            val words = mutableListOf<Word>()
            var start = 0
            for (i in 0..text.length) {
                if (i < text.length && !text[i].isWhitespace()) continue
                if (i > start) words += Word(text.substring(start, i), start)
                start = i + 1
            }
            return words
        }

        fun List<Word>.sameAs(others: List<Word>) = map { it.text } == others.map { it.text }

        fun sameFromStart(a: List<Word>, b: List<Word>): Int = a.zip(b).takeWhile { (x, y) -> x.text == y.text }.size

        /**
         * [written] (in which the recording's text [had] stands already, as the person left it) and what [now] has
         * more. A blank line between them, unless the box ends where the recording goes on.
         */
        fun join(written: String, had: String, now: String): String {
            val old = words(had)
            val new = words(now)
            val same = sameFromStart(old, new)
            val added = more(old.drop(same), new.drop(same)).filter { it.isNotEmpty() }
                .joinToString(" ") { now.substring(it.first().start, it.last().end) }
            if (added.isEmpty()) return written
            val before = written.trimEnd()
            if (before.isEmpty()) return added
            val goesOn = old.isNotEmpty() && same == old.size && words(before).takeLast(3).sameAs(old.takeLast(3))
            return before + (if (goesOn) now.substring(new[same - 1].end, new[same].start) else "\n\n") + added
        }

        /**
         * What of [new] isn't in [old], both from the first word on that differs. Where a piece came late, all of
         * [old] stands in [new] after it. Where words were put differently, everything up to the common end counts
         * as new: a word twice, but none lost.
         */
        fun more(old: List<Word>, new: List<Word>): List<List<Word>> {
            if (old.isEmpty()) return listOf(new)
            val place = (0..new.size - old.size).firstOrNull { new.subList(it, it + old.size).sameAs(old) }
            if (place != null) return listOf(new.take(place), new.drop(place + old.size))
            return listOf(new.dropLast(sameFromStart(old.asReversed(), new.asReversed())))
        }
    }
}
