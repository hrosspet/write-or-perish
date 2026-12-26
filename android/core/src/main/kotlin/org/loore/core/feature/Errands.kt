package org.loore.core.feature

import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.model.Errand
import org.loore.core.model.ErrandState
import org.loore.core.model.ErrandStep
import org.loore.core.model.ToolCallMeta
import org.loore.core.net.ApiError
import org.loore.core.text.JsText

/**
 * Errands (ERRANDS_V1, A.240; docs/ERRANDS.md), the rules of the web's
 * `utils/errands.js` and its words. An offer is the line under a
 * "### Errand" heading in a reply of Loore's; the server marks the reply
 * with a `propose_errand` entry where errands are on. What came back
 * carries an `_errand` entry with the errand's id. Without these entries a
 * reply is plain text, and nothing here shows.
 */
object Errands {
    private const val OFFER_TOOL = "propose_errand"
    private const val YES_TOOL = "apply_errand"
    private const val RESULT_NOTE = "_errand"

    private val OFFER = Regex(
        "^#{2,4}[ \\t]*Errand[ \\t]*$" + JsText.WS + "*((?!" + JsText.WS + ").+)$",
        setOf(RegexOption.MULTILINE, RegexOption.IGNORE_CASE),
    )

    data class Split(val rest: String, val line: String)

    /** The reply without its offer, and the offer's sentence (empty: no offer). */
    fun splitOffer(text: String?): Split {
        val all = text ?: ""
        val match = OFFER.find(all) ?: return Split(all, "")
        if (match.groupValues[1].startsWith("#")) return Split(all, "")
        val rest = all.substring(0, match.range.first) + all.substring(match.range.last + 1)
        return Split(rest.trimEnd(), JsText.trim(match.groupValues[1]))
    }

    private fun entry(meta: List<ToolCallMeta>?, name: String): ToolCallMeta? = meta?.firstOrNull { it.name == name }

    /** An offer under a reply: its sentence, whether it still waits for an answer, and its errand. */
    data class Offer(val line: String, val waiting: Boolean, val errandId: Int?)

    fun offer(meta: List<ToolCallMeta>?, content: String?): Offer? {
        val entry = entry(meta, OFFER_TOOL) ?: return null
        val line = splitOffer(content).line
        if (line.isEmpty()) return null
        val errandId = entry.raw.int("errand_id")
        return Offer(line, waiting = errandId == null && entry.applyStatus == "pending_approval", errandId = errandId)
    }

    /**
     * What a yes said in the session became (the web's row in "Actions
     * taken", a list this app doesn't have): the note's errand, or null
     * when it was not written.
     */
    data class Agreed(val errandId: Int?, val written: Boolean)

    fun agreed(meta: List<ToolCallMeta>?): Agreed? {
        val entry = entry(meta, YES_TOOL) ?: return null
        val written = entry.status == "success"
        return Agreed(entry.raw.int("errand_id").takeIf { written }, written)
    }

    /** The errand this entry came back from (the result, or Loore's words below it), or null. */
    fun ofResult(meta: List<ToolCallMeta>?): Int? = entry(meta, RESULT_NOTE)?.raw?.int("errand_id")

    /** A part of what came back; a long one has a [title] to be folded under. */
    data class Section(val title: String, val text: String)

    data class ResultParts(val lead: String, val sections: List<Section>)

    private val SECTION_START = Regex("""\n\n(?=\*\*)""")
    private val SECTION_HEADING = Regex("""^\*\*([^*]+)\*\*\n\n""")
    private val FINDING = Regex("""^\d+\. """, RegexOption.MULTILINE)

    /**
     * What came back, for the page that shows its entry; null for any other
     * entry. The lead is the answer. A section with its heading on a line of
     * its own ("**A draft**") is long and gets a title to fold it under; one
     * that begins with it ("**How sure this is.** ...") is a sentence or two.
     * In the server's text only Loore's own headings begin a paragraph with
     * "**": what the web said is escaped.
     */
    fun resultParts(meta: List<ToolCallMeta>?, content: String?): ResultParts? {
        val entry = entry(meta, RESULT_NOTE) ?: return null
        if (entry.raw.string("part") != "result" || content.isNullOrEmpty()) return null
        val parts = content.split(SECTION_START)
        return ResultParts(parts.first(), parts.drop(1).map(::section))
    }

    private fun section(text: String): Section {
        val heading = SECTION_HEADING.find(text) ?: return Section("", text)
        val body = text.substring(heading.range.last + 1)
        val count = FINDING.findAll(body).count()
        val title = heading.groupValues[1]
        return Section(
            when {
                title != "What it rests on" || count == 0 -> title
                count == 1 -> "1 finding with its source"
                else -> "$count findings with their sources"
            },
            body,
        )
    }

    /** What it did at once stands under the one line it said before. */
    data class TrailGroup(val line: String, val steps: List<ErrandStep>)

    fun together(steps: List<ErrandStep>): List<TrailGroup> {
        val groups = mutableListOf<Pair<String, MutableList<ErrandStep>>>()
        for (step in steps) {
            if (step.line.isNotEmpty() || groups.isEmpty()) groups += step.line to mutableListOf()
            if (step.url.isNotEmpty() || step.words.isNotEmpty()) groups.last().second += step
        }
        return groups.map { TrailGroup(it.first, it.second) }
    }

    fun searchedFor(words: String): String = "searched for “$words”"

    /** The steps shown while it is away: the line for the second reading stands last while it runs ([now]). */
    fun trailNow(errand: Errand): List<ErrandStep> =
        if (errand.step == "rereading") errand.trail.filter { it.kind != "reread" } else errand.trail

    /** What it is doing, the last line of the way. */
    fun now(errand: Errand): String = if (errand.waiting) "Waiting for its turn" else when (errand.step) {
        "writing_up" -> "Writing down what it found"
        "rereading" -> "Reading its answer again against the pages"
        "checking" -> "Opening the pages again, to see whether every quoted sentence stands there"
        "meaning" -> "Loore is writing what it means for you"
        else -> if (errand.trail.isNotEmpty()) "Looking further" else "Looking for a start"
    }

    fun canStop(errand: Errand): Boolean =
        errand.state == ErrandState.AWAY && errand.step in setOf("searching", "writing_up", "rereading")

    // How it ended

    /** Nothing went out: the note itself could not be written. */
    fun neverSent(errand: Errand): Boolean = errand.sentAt == null

    fun endTitle(errand: Errand): String = when {
        neverSent(errand) -> "The note was not written"
        errand.state == ErrandState.BACK -> "It is back"
        errand.state == ErrandState.STOPPED -> "Stopped"
        else -> "It came back without a result"
    }

    fun endText(errand: Errand): String = when {
        errand.state == ErrandState.BACK -> errand.result?.answer ?: "You deleted what came back."
        errand.state == ErrandState.STOPPED && errand.message.isEmpty() ->
            "You stopped it. What it had looked at until then stands here."
        else -> errand.message
    }

    fun deleteQuestion(errand: Errand): String = if (errand.state == ErrandState.BACK) {
        "Delete the note and what it looked at? What came back stays in your session until you delete it there."
    } else {
        "Delete the note and everything that belongs to it?"
    }

    // The note and the questions

    /** The sentence that says where the text goes. */
    fun whereItGoes(errand: Errand): String {
        val provider = errand.provider?.let { "$it, the provider of your model," } ?: "the provider of your model"
        return "The text on the sheet is all that goes out. It goes to $provider which searches the web with " +
            "words from it and passes them to a search company."
    }

    fun forIntention(intention: String): String = "For your intention “$intention”"

    fun questionsTitle(count: Int): String = if (count == 1) "One question first" else "Two questions first"

    fun questionsLead(count: Int): String = if (count == 1) {
        "With your answer the errand looks for the right thing. If you leave it empty, it looks up every case."
    } else {
        "With your answers the errand looks for the right thing. If you leave one empty, it looks up every case."
    }

    const val NO_ANSWER = "Loore did not answer. Try again in a moment."

    /** Words written on the sheet after the note had gone out: from another device, or by a press whose answer was lost. */
    const val ALREADY_OUT = "The note had already gone out. What you wrote after that isn't in it."

    /**
     * The same words, whatever the spaces: the server leaves out spaces at the ends of lines, what can't be seen and
     * what it doesn't know (`utils/errand_text.py` `seen_text`), so what went out may differ from the sheet without a
     * word less. Everything written in two units (`SURROGATE`) is left out of the comparison: emoji, of which the
     * server may not know the newest, and the invisible letters in the flags of Scotland, England and Wales.
     */
    fun sameWords(a: String, b: String): Boolean = seen(a) == seen(b)

    private fun seen(text: String) = text.filterNot {
        it.isWhitespace() || it in IGNORABLE || it.category in UNSEEN
    }

    private val UNSEEN =
        setOf(CharCategory.CONTROL, CharCategory.FORMAT, CharCategory.UNASSIGNED, CharCategory.SPACE_SEPARATOR, CharCategory.SURROGATE)

    /** Of the server's list (`_IGNORABLE`, `_BLANK`) what those categories don't have: fillers, variation selectors, the empty Braille sign. */
    private const val IGNORABLE = "\u034F\u115F\u1160\u17B4\u17B5\u180B\u180C\u180D\u180F\u2800\u3164\uFFA0" +
        "\uFE00\uFE01\uFE02\uFE03\uFE04\uFE05\uFE06\uFE07\uFE08\uFE09\uFE0A\uFE0B\uFE0C\uFE0D\uFE0E\uFE0F"

    /** What a press that did not work says (web `errandProblem`): the server's sentence, when it gave one. */
    fun problem(error: Throwable): String = when (error) {
        is ApiError.Transport -> NO_ANSWER
        is ApiError -> error.serverMessage ?: "That did not work. Try again."
        else -> "That did not work. Try again."
    }

    /** The longest texts the server takes (web `maxLength`). */
    const val MAX_NOTE = 8000
    const val MAX_ANSWER = 1000
    const val MAX_MISSING = 2000
}
