package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.array
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.json.stringValue

/** Where an errand is (backend `Errand.STATES`). */
enum class ErrandState {
    /** Loore writes the note. */
    WRITING,
    /** Loore's questions wait for the person's answers. */
    QUESTIONS,
    /** The note lies before the person: only "Send it" sends it. */
    NOTE,
    /** On its way. */
    AWAY,
    BACK,
    STOPPED,
    FAILED,
    /** A state of a newer server. */
    UNKNOWN;

    companion object {
        fun of(name: String?): ErrandState = entries.firstOrNull { it != UNKNOWN && it.name.lowercase() == name } ?: UNKNOWN
    }
}

/** One step of the way: a sentence it said ([line]), the [words] it searched for, or a page it opened ([url]). */
data class ErrandStep(
    val kind: String = "",
    val line: String = "",
    val words: String = "",
    val url: String = "",
    /** The page as it is named on the way, with its part when it is long: shown as it comes. */
    val host: String = "",
) {
    companion object {
        fun from(o: JsonObject) = ErrandStep(
            kind = o.string("kind", ""), line = o.string("line", ""), words = o.string("words", ""),
            url = o.string("url", ""), host = o.string("host", ""),
        )
    }
}

/** What came back, as far as the errand's own page shows it; all of it stands in the session. */
data class ErrandResult(
    val answer: String = "",
    /** Ready sentences of the server's about the work itself, each a paragraph under the answer. */
    val remarks: List<String> = emptyList(),
    val draft: String = "",
) {
    companion object {
        fun from(o: JsonObject) = ErrandResult(o.string("answer", ""), o.strings("remarks"), o.string("draft", ""))
    }
}

/** `GET /api/errands/<id>` (backend `errands.view`, A.240; docs/ERRANDS.md): the errand for the person it belongs to. */
data class Errand(
    val id: Int,
    val state: ErrandState,
    /** While away: searching, writing_up, rereading, checking, meaning. */
    val step: String? = null,
    /** The entry the errand was agreed in. */
    val nodeId: Int? = null,
    /** The errand that repeats this one ("Send it again"). */
    val nextId: Int? = null,
    val intention: String = "",
    val questions: List<String> = emptyList(),
    /** The note as it is kept. */
    val text: String = "",
    /** What stays with the person; empty when struck. */
    val hers: String = "",
    val leftOut: List<String> = emptyList(),
    /** The note that went out. */
    val sent: String = "",
    /** "Anthropic", "OpenAI", or null. */
    val provider: String? = null,
    /** Another errand holds the place: this one has not begun. */
    val waiting: Boolean = false,
    val trail: List<ErrandStep> = emptyList(),
    val result: ErrandResult? = null,
    val resultNodeId: Int? = null,
    /** Loore's own words on what came back (markdown), or the sentence in their place. */
    val meaning: String = "",
    /** Why it ended without a result, in the server's words. */
    val message: String = "",
    val fine: Boolean = false,
    val sentAt: String? = null,
) {
    /** The server works on it: the page asks again. */
    val works: Boolean get() = state == ErrandState.WRITING || state == ErrandState.AWAY

    /** The entry "the session" opens at. */
    val sessionNodeId: Int? get() = resultNodeId ?: nodeId

    companion object {
        fun from(o: JsonObject) = Errand(
            id = o.requireInt("id"),
            state = ErrandState.of(o.string("state")),
            step = o.string("step"),
            nodeId = o.int("node_id"),
            nextId = o.int("next_id"),
            intention = o.string("intention", ""),
            questions = o.list("questions") { it.string("q") },
            text = o.string("text", ""),
            hers = o.string("hers", ""),
            leftOut = o.strings("left_out"),
            sent = o.string("sent", ""),
            provider = o.string("provider"),
            waiting = o.bool("waiting", false),
            trail = o.list("trail") { ErrandStep.from(it) },
            result = o.obj("result")?.let(ErrandResult::from),
            resultNodeId = o.int("result_node_id"),
            meaning = o.string("meaning", ""),
            message = o.string("message", ""),
            fine = o.bool("fine", false),
            sentAt = o.string("sent_at"),
        )
    }
}

private fun JsonObject.strings(key: String): List<String> = array(key)?.mapNotNull { it.stringValue } ?: emptyList()
