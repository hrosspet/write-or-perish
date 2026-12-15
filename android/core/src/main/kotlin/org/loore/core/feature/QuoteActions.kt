package org.loore.core.feature

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.string
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import java.time.Instant

/**
 * The owner's actions on a saved reference shown in a reply (port of
 * `ExternalQuoteBubble`'s calls, `ReferenceFeedbackControl` and
 * `PickSaveBookmark`): the read mark (opening the original marks it read),
 * the ⊕/⊖ verdict, and on a gleaning's pick the bookmark that saves it to
 * the references.
 */
object QuoteActions {
    /** `POST` (mark read) or `DELETE` (unread) `…/read {node_id?, via?}`; the answer's `read_at`. */
    suspend fun setRead(api: ApiClient, itemId: Int, want: Boolean, nodeId: Int?, via: String? = null): Instant? {
        val body = buildJsonObject {
            nodeId?.let { put("node_id", it) }
            via?.let { put("via", it) }
        }
        val answer = api.send(ApiRequest.json(if (want) "POST" else "DELETE", ApiPath.externalItemRead(itemId), body)) { it }
        return answer.instant("read_at")
    }

    data class FeedbackAnswer(val feedback: String?, val readAt: Instant?)

    /** The verdict a tap sends: the lit one clears it. */
    fun nextFeedback(current: String?, tapped: String): String? = if (current == tapped) null else tapped

    /** `POST …/feedback {feedback: good|bad|null, node_id?}`. */
    suspend fun setFeedback(api: ApiClient, itemId: Int, feedback: String?, nodeId: Int?): FeedbackAnswer {
        val body = buildJsonObject {
            put("feedback", feedback?.let(::JsonPrimitive) ?: JsonNull)
            nodeId?.let { put("node_id", it) }
        }
        return api.post(ApiPath.externalItemFeedback(itemId), body) { FeedbackAnswer(it.string("feedback"), it.instant("read_at")) }
    }

    /** The pick's bookmark: `POST …/save` saves it to the references, `DELETE` takes it back out. The state the server confirmed. */
    suspend fun setSaved(api: ApiClient, itemId: Int, want: Boolean): Boolean {
        val answer = api.send(ApiRequest(if (want) "POST" else "DELETE", ApiPath.externalItemSave(itemId))) { it }
        return answer.bool("saved") ?: want
    }

    const val READ_FAILED = "Could not update the read mark."
    const val FEEDBACK_FAILED = "Could not save your feedback."
    const val VERDICT_FAILED = "Could not save your verdict."
    const val SAVE_FAILED = "Could not update your references."
    const val SAVE_LABEL = "Save to references"
    const val SAVED_LABEL = "Saved to references"
}

/**
 * The verdicts on one pick of a gleaning (port of `PickVerdict`, #502): at
 * rest one ⊕ ⊖ pair ("Good pick" / "Bad pick"); a tap gives both parts that
 * verdict and opens the pair into "The intro ⊕ ⊖  The tweet ⊕ ⊖". A lit glyph
 * clears its part; with both cleared the pair closes again.
 */
object PickVerdict {
    enum class Subject(val wire: String) { PICK("pick"), INTRO("intro"), TWEET("tweet") }

    data class Marks(val intro: String? = null, val tweet: String? = null) {
        val opened: Boolean get() = intro != null || tweet != null
        fun value(subject: Subject): String? = when (subject) {
            Subject.PICK -> null
            Subject.INTRO -> intro
            Subject.TWEET -> tweet
        }
    }

    data class Answer(val introVerdict: String?, val feedback: String?, val feedbackShared: Boolean, val readAt: Instant?) {
        companion object {
            fun from(o: JsonObject) = Answer(o.string("intro_verdict"), o.string("feedback"), o.bool("feedback_shared", false), o.instant("read_at"))
        }
    }

    fun label(subject: Subject, value: String, noun: String = "tweet"): String {
        val good = value == "good"
        return when (subject) {
            Subject.PICK -> if (good) "Good pick" else "Bad pick"
            Subject.INTRO -> if (good) "Good intro" else "Bad intro"
            Subject.TWEET -> if (good) "Good $noun" else "Bad $noun"
        }
    }

    fun partTitle(subject: Subject, noun: String = "tweet") = if (subject == Subject.INTRO) "The intro" else "The $noun"

    /** The pick's tap sets both parts; a part's tap only its own; a lit glyph clears it. */
    fun body(subject: Subject, value: String, marks: Marks): JsonObject = when (subject) {
        Subject.PICK -> buildJsonObject {
            put("intro", value)
            put("tweet", value)
        }
        else -> buildJsonObject { put(subject.wire, if (marks.value(subject) == value) JsonNull else JsonPrimitive(value)) }
    }

    /** `POST /api/nodes/<id>/feed-picks/<item>/verdict`. */
    suspend fun send(api: ApiClient, nodeId: Int, itemId: Int, body: JsonObject): Answer =
        api.post(ApiPath.feedPickVerdict(nodeId, itemId), body, Answer::from)
}
