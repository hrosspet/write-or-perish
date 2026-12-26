package org.loore.core.feature

/**
 * A recording's text in a form's box, while it is dictated or recovered (port of the web's `utils/lateWords.js`,
 * `docs/DRAFTS.md`). The server answers the whole text so far each time, and the person can change the box meanwhile.
 * What they changed stays, and nothing is taken out of the box. The paragraphs that are new are added at their place
 * in the recording; where the person changed the text at that place, at the end, and the form says so ([moved]).
 * [box]: the form's text when the recording begins.
 */
internal class SpokenText(box: String = "") {
    /** What stood in the box when the recording began, and the recording's text as it came last. */
    private var typed = box
    private var had = ""

    /** The box as the person last left it, whether words of the recording stood there then, and as it was last put together. */
    private var written = box
    private var writtenHasWords = false
    private var shown = box

    /** Something is at the end that belongs elsewhere. */
    var moved = false
        private set

    /** Whether words of the recording have come. */
    val hasWords: Boolean get() = had.isNotEmpty()

    /** The text for the [box], with the recording's text as it [has] it now. */
    fun put(has: String, box: String): String {
        if (box != shown) {
            written = box
            writtenHasWords = hasWords
        }
        shown = withLateWords(box, has)
        had = has
        return shown
    }

    /** "Discard draft" while the recording goes on: what was written goes, its text so far stays in the box. */
    fun discardWritten(): String {
        typed = ""
        written = ""
        writtenHasWords = false
        moved = false
        shown = had
        return shown
    }

    /** The text for the [box] when an earlier [text] of the place comes in while the recording goes on: before all of it. */
    fun putBefore(text: String, box: String): String {
        fun before(rest: String) = if (rest.isEmpty()) text else text + gapAfter(text) + rest
        typed = before(typed)
        written = before(written)
        shown = before(shown)
        return before(box)
    }

    /** The text for the [box] when the form doesn't get the recording after all: as the person last left it. */
    fun without(box: String): String = if (box == shown) written else box

    /** Whether words of the recording are in that text: the person changed the box after they had come. */
    fun leavesWords(box: String): Boolean =
        (if (box == shown) writtenHasWords else hasWords) && without(box).isNotBlank()

    private fun withLateWords(box: String, has: String): String {
        val start = typed + gapAfter(typed)
        val before = if (had.isEmpty()) typed else start + had
        val known = paragraphs(had)
        val now = paragraphs(has)
        val new = whatIsNew(known, now)
        // The recording's text is another one, and nobody changed it here.
        if (new == null && box == before) return if (has.isEmpty()) box else start + has

        val inserts = mutableListOf<Insert>()
        val atEnd = mutableListOf<String>()
        for (run in new ?: listOf(Run(PLACE_UNKNOWN, now.filter { it !in known }))) {
            if (run.after == known.size) {
                atEnd += run.words
                continue
            }
            // Before the first words: right after what was typed before.
            val isFirst = run.after == 0 && box.startsWith(start)
            val at = when {
                isFirst -> start.length
                run.after > 0 -> samePlace(box, before, start.length + known.take(run.after).joinToString(GAP).length)
                run.after == 0 && typed.isNotBlank() -> samePlace(box, before, start.length - GAP.length)
                else -> null
            }
            val hasHeading = run.words.firstOrNull()?.let(HEADING::containsMatchIn) == true
            val words = if (hasHeading && (at == null || box.substring(at).isBlank())) run.words.drop(1) else run.words
            if (words.isEmpty()) continue
            if (at == null) {
                atEnd += words
                if (box.isNotBlank()) moved = true
            } else {
                val text = words.joinToString(GAP)
                inserts += Insert(at, if (isFirst) text + GAP else GAP + text)
            }
        }
        if (atEnd.isNotEmpty()) inserts += Insert(box.length, gapAfter(box) + atEnd.joinToString(GAP))
        return inserts.sortedBy { it.at }.foldRight(box) { insert, text ->
            text.substring(0, insert.at) + insert.text + text.substring(insert.at)
        }
    }

    companion object {
        const val WORDS_AT_THE_END =
            "Some of what you said became text later. It is at the end, because you had changed the text where it belongs."

        private const val GAP = "\n\n"
        private const val PLACE_UNKNOWN = -1

        /**
         * INTRODUCED HEURISTIC (the web's `NEXT_TO_IT`): a place between two paragraphs is found again when so many
         * characters before it, or after it, stand in the box as they came, once, with the empty line.
         */
        private const val NEXT_TO_IT = 40

        /**
         * What the server puts above the text of a finished dictation that begins a thread. Nobody said it, so it may
         * be left out.
         */
        private val HEADING = Regex("""^# \d{4}-\d\d-\d\d \d\d:\d\d:\d\d """)

        /** [words] come after the first [after] paragraphs of the recording's earlier text. */
        private class Run(val after: Int, words: List<String>) {
            val words = words.toMutableList()
        }

        private class Insert(val at: Int, val text: String)

        private fun paragraphs(text: String): List<String> = if (text.isEmpty()) emptyList() else text.split(GAP)

        /** What makes an empty line between [text] and what comes after it. */
        private fun gapAfter(text: String): String = when {
            text.isBlank() || text.endsWith(GAP) -> ""
            text.endsWith("\n") -> "\n"
            else -> GAP
        }

        /** The paragraphs of [has] that aren't in [had] yet; null when [has] isn't [had] with something added. */
        private fun whatIsNew(had: List<String>, has: List<String>): List<Run>? {
            val runs = mutableListOf<Run>()
            var after = 0
            for (paragraph in has) {
                val last = runs.lastOrNull()
                when {
                    paragraph == had.getOrNull(after) -> after++
                    last != null && last.after == after -> last.words += paragraph
                    else -> runs += Run(after, listOf(paragraph))
                }
            }
            return runs.takeIf { after == had.size }
        }

        /** Where [box] has the empty line that [text] has at [at]; null if it can't be said. */
        private fun samePlace(box: String, text: String, at: Int): Int? {
            if (box == text) return at
            val after = at + GAP.length
            return listOf(maxOf(0, at - NEXT_TO_IT) to after, at to minOf(text.length, after + NEXT_TO_IT))
                .firstNotNullOfOrNull { (from, to) ->
                    val part = text.substring(from, to)
                    val found = box.indexOf(part)
                    (found + at - from).takeIf { found >= 0 && box.indexOf(part, found + 1) < 0 }
                }
        }
    }
}
