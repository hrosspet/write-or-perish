package org.loore.core.model

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.net.LooseUrl
import org.loore.core.text.JsText
import java.time.Instant

/** A `{quote:N}` entry as `GET /api/nodes/<id>/resolve-quotes` gives it. */
data class QuotedNode(
    val id: Int,
    val deleted: Boolean = false,
    val content: String? = null,
    val username: String? = null,
    val userId: Int? = null,
    val createdAt: Instant? = null,
    /** The person spoke over it (`interrupted`). */
    val spokenOver: SpokenOver? = null,
) {
    /** The card's text: 250 characters, then "...". Of an answer that was spoken over, what was said. */
    val excerpt: String get() = shortened(spokenOver?.said?.takeIf { it.isNotEmpty() } ?: content ?: "")

    /** Its two parts, the rest shortened too; null when what was said fills the card already. */
    val parts: SpokenOver? get() = spokenOver?.takeIf { it.said.length <= EXCERPT }?.let { it.copy(rest = shortened(it.rest)) }

    companion object {
        private const val EXCERPT = 250
        private fun shortened(text: String) = if (text.length > EXCERPT) JsText.prefix(text, EXCERPT) + "..." else text

        fun from(o: JsonObject) = QuotedNode(
            o.requireInt("id"), o.bool("deleted", false), o.string("content"), o.string("username"), o.int("user_id"),
            o.instant("created_at"), SpokenOver.from(o.obj("interrupted")),
        )
    }
}

/** A `{quote_ext:N}` saved reference or gleaning pick. */
data class QuotedExternal(
    val id: Int,
    val content: String = "",
    val source: String? = null,
    val authorHandle: String? = null,
    val authorName: String? = null,
    val title: String? = null,
    val url: String? = null,
    val postedAt: Instant? = null,
    val readAt: Instant? = null,
    val feedback: String? = null,
    val recommendationKind: String? = null,
    val introVerdict: String? = null,
    val saved: Boolean? = null,
    /** The reference's owner: only they get its actions and its page. */
    val userId: Int? = null,
    /** The verdict shown is the one given on another reply. */
    val feedbackShared: Boolean = false,
    /** The verdict the model knew when it picked (`rated_before: {feedback, at}`). */
    val ratedBeforeVerdict: String? = null,
    val ratedBeforeAt: Instant? = null,
) {
    val isTweet: Boolean get() = source in TWEET_SOURCES

    /** The card's text: 500 characters, then "…". */
    val excerpt: String get() = if (content.length > 500) JsText.prefix(content, 500) + "…" else content

    /** The byline's bold name and muted handle (`QuotedContentView.byline`). */
    val byline: Pair<String?, String?>
        get() {
            fun nonEmpty(s: String?) = s?.takeIf { it.isNotEmpty() }
            if (isTweet) return nonEmpty(authorName) to "@${nonEmpty(authorHandle) ?: "unknown"}"
            val site = url?.let { LooseUrl.parse(it).host?.removePrefix("www.") }
            if (source in ARTICLE_PICK_SOURCES) return nonEmpty(title) to (nonEmpty(authorName) ?: site)
            return nonEmpty(title) to (nonEmpty(authorHandle) ?: site)
        }

    companion object {
        val TWEET_SOURCES = setOf("community_archive", "read_pick", "twitter_bookmark", "twitter_like")
        val ARTICLE_PICK_SOURCES = setOf("news_pick", "world_risk_pick")

        fun from(o: JsonObject) = QuotedExternal(
            id = o.requireInt("id"),
            content = o.string("content", ""),
            source = o.string("source"),
            authorHandle = o.string("author_handle"),
            authorName = o.string("author_name"),
            title = o.string("title"),
            url = o.string("url"),
            postedAt = o.instant("posted_at"),
            readAt = o.instant("read_at"),
            feedback = o.string("feedback"),
            recommendationKind = o.string("recommendation_kind"),
            introVerdict = o.string("intro_verdict"),
            saved = o.bool("saved"),
            userId = o.int("user_id"),
            feedbackShared = o.bool("feedback_shared", false),
            ratedBeforeVerdict = o.obj("rated_before")?.string("feedback"),
            ratedBeforeAt = o.obj("rated_before")?.instant("at"),
        )
    }
}

/**
 * The quotes a node's content names (`QuoteData`): until [loaded] each card
 * says "Loading quote…"; a key with a null value is deleted or inaccessible.
 */
data class QuoteData(
    val loaded: Boolean = false,
    val quotes: Map<Int, QuotedNode?> = emptyMap(),
    val external: Map<Int, QuotedExternal?> = emptyMap(),
) {
    companion object {
        val NONE = QuoteData(loaded = true)

        /** `{quotes: {id: node|null}, external_quotes: {id: item|null}, has_quotes}`. */
        fun from(o: JsonObject): QuoteData {
            if (!o.bool("has_quotes", true)) return NONE
            fun <T> map(key: String, read: (JsonObject) -> T): Map<Int, T?> =
                o.obj(key)?.entries?.mapNotNull { (k, v) ->
                    val id = k.toIntOrNull() ?: return@mapNotNull null
                    id to if (v is JsonNull) null else (v as? JsonObject)?.let { runCatching { read(it) }.getOrNull() }
                }?.toMap() ?: emptyMap()
            return QuoteData(true, map("quotes", QuotedNode::from), map("external_quotes", QuotedExternal::from))
        }
    }
}
