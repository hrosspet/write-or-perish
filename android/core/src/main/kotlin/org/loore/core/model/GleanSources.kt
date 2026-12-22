package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.string

/** One source the Glean menus offer: `{key, name}` in `glean_sources`. */
data class GleanSourceRow(val key: String, val name: String = GleanSources.names[key] ?: key) {
    companion object {
        fun from(o: JsonObject): GleanSourceRow {
            val key = o.string("key", "")
            val name = o.string("name")?.takeIf { it.isNotEmpty() }
            return GleanSourceRow(key, name ?: GleanSources.names[key] ?: key)
        }
    }
}

/**
 * One of Account's "What Glean reads" switches (`glean_source_choices`,
 * iPhone `GleanSourceChoice`): a source, whether Loore can offer it now
 * ([available]; World risks needs a Sentinel sign-in), whether it is on, and
 * why it is not offered ([note], an admin's only).
 */
data class GleanSourceChoice(
    val key: String,
    val name: String = GleanSources.names[key] ?: key,
    val available: Boolean = true,
    val ticked: Boolean = false,
    val note: String? = null,
) {
    companion object {
        fun from(o: JsonObject): GleanSourceChoice {
            val key = o.string("key", "")
            val name = o.string("name")?.takeIf { it.isNotEmpty() }
            return GleanSourceChoice(
                key = key,
                name = name ?: GleanSources.names[key] ?: key,
                available = o.bool("available", false),
                ticked = o.bool("ticked", false),
                note = o.string("note")?.takeIf { it.isNotEmpty() },
            )
        }
    }
}

/**
 * Glean's sources (port of the parts of `GleanSources.swift` the shell needs;
 * web `utils/gleanSources.js`).
 */
object GleanSources {
    const val PEOPLE = "people"
    const val NEWS = "news"
    const val WORLD_RISKS = "world_risks"

    /** The server's order. */
    val order = listOf(PEOPLE, NEWS, WORLD_RISKS)

    val names = mapOf(PEOPLE to "People", NEWS to "News", WORLD_RISKS to "World risks")

    /** What each source is, in one line (web `SOURCE_ABOUT`, iPhone `GleanSources.about`). */
    val about = mapOf(
        PEOPLE to "Today's tweets from the Community Archive, where people share their Twitter archives.",
        NEWS to "The last day of articles from news sites, blogs and forums.",
        WORLD_RISKS to "The Sentinel monitor's selection: the news its forecasters flag as bearing on large-scale risks.",
    )

    /**
     * The heading of a fresh Text or Voice screen opened from Home's Glean card
     * (the owner's words, 2026-12-22; web `GLEAN_QUESTION`).
     */
    const val QUESTION = "What are you up to today?"

    /** The quiet line under that question, by the chosen source (web `gleanLine`). */
    fun line(source: String?): String {
        val what = when (source) {
            NEWS -> "today's news"
            WORLD_RISKS -> "the latest world risks"
            else -> "today's tweets"
        }
        return "Loore looks through $what for what could help. After Loore replies, press Glean."
    }

    /** The prompt a glean of each source attaches (web `SOURCE_OF_PROMPT_KEY`). */
    val sourceOfPromptKey = mapOf(
        "read" to PEOPLE, "read_thread" to PEOPLE, "read_news" to NEWS, "read_world_risks" to WORLD_RISKS,
    )

    /** The sources the Glean menus offer: the server's list, else People while Glean is on. */
    fun sources(sent: List<GleanSourceRow>?, gleanEnabled: Boolean): List<GleanSourceRow> {
        if (sent != null) return sent.filter { it.key in order }
        return if (gleanEnabled) listOf(GleanSourceRow(PEOPLE)) else emptyList()
    }

    /** The source the Glean button gleans: the user's choice while offered, else the first. */
    fun chosen(choice: String?, among: List<GleanSourceRow>): String? {
        if (choice != null && among.any { it.key == choice }) return choice
        return among.firstOrNull()?.key
    }

    /**
     * The tag a glean's prompt entry wears in a card: "Glean", or with its
     * source ("Glean: News"); People is "Glean: People" when the viewer has
     * several sources. Null for any other prompt.
     */
    fun promptTag(promptKey: String, several: Boolean = false): String? {
        val source = sourceOfPromptKey[promptKey] ?: return null
        if (source == PEOPLE && !several) return "Glean"
        return "Glean: ${names[source] ?: source}"
    }

    /**
     * A news or World risks glean refused because the source has nothing
     * (more) to read (NEWS_GLEAN_V1): the gleaning's llm-status `error_code`.
     */
    val otherSourceRefusals = setOf("news_glean_empty", "news_glean_done", "world_risks_empty", "world_risks_done")

    /** The toast when such a refusal comes without the server's words. */
    const val NOTHING_NEW_TEXT = "Nothing new to glean there yet."

    /** The Voice screen's Glean button hint, by source. */
    val voiceHints = mapOf(
        PEOPLE to "Find today's tweets worth your time, from what you have said so far",
        NEWS to "Find today's news worth your time, from what you have said so far",
        WORLD_RISKS to "Find what in the Sentinel monitor's latest digest is worth your time, from what you have said so far",
    )

    /** The Glean button's hint for a source other than People. */
    val titles = mapOf(
        NEWS to "Read the last day of news against this thread, your profile and your intentions",
        WORLD_RISKS to "Read the Sentinel monitor's latest digest against this thread, your profile and your intentions",
    )

    /** "Glean", or with several sources "Glean: <name>". */
    fun label(sources: List<GleanSourceRow>, key: String?): String {
        if (sources.size <= 1) return "Glean"
        val name = sources.firstOrNull { it.key == key }?.name ?: key?.let { names[it] } ?: ""
        return "Glean: $name"
    }

    /** The route that starts a glean of [source] under [nodeId] (web `gleanPath`). */
    fun path(source: String?, nodeId: Int): String = when (source) {
        NEWS -> org.loore.core.net.ApiPath.readNewsFromNode(nodeId)
        WORLD_RISKS -> org.loore.core.net.ApiPath.readWorldRisksFromNode(nodeId)
        else -> org.loore.core.net.ApiPath.readFromNode(nodeId)
    }

    /** `recommendation_kind` of a gleaning's picks (#502): tweets, news articles, World risks items. */
    val pickKinds = setOf("read", "news", "risk")

    /** How a pick's verdicts name the picked thing, by its kind. */
    fun pickNounForKind(kind: String?): String = when (kind) {
        "news" -> "article"
        "risk" -> "item"
        else -> "tweet"
    }

    /** What one pick of a gleaning of [source] is called. */
    fun pickNoun(source: String?): String = when (source) {
        NEWS -> "article"
        WORLD_RISKS -> "item"
        else -> "tweet"
    }
}
