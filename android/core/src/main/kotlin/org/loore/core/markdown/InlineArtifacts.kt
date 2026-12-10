package org.loore.core.markdown

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import java.util.Locale

/**
 * `{user_<kind>}` in a system prompt: what the model received, from the
 * node's `context_artifacts` (port of `InlineArtifactSection`, the web's):
 * a collapsed card "User Profile v3" that expands to the text, or for the
 * raw recent context its date range.
 */
object InlineArtifacts {
    data class Versioned(val versionNumber: Int?, val content: String)
    data class RecentRaw(val coversStart: String?, val coversEnd: String?, val sourceTokens: Int?)

    /** The text behind [placeholder]: profile, todo and recent are fixed keys; the other kinds are keyed by name. */
    fun versioned(context: JsonObject?, placeholder: ArtifactPlaceholder): Versioned? {
        if (context == null || placeholder == ArtifactPlaceholder.RECENT_RAW) return null
        val o = context.obj(placeholder.raw) ?: return null
        return Versioned(o.int("version_number"), o.string("content", ""))
    }

    fun recentRaw(context: JsonObject?): RecentRaw? =
        context?.obj("recent_raw")?.let { RecentRaw(it.string("covers_start"), it.string("covers_end"), it.int("source_tokens")) }

    /** "User Profile v3"; the recent summary has no version. */
    fun headerLabel(placeholder: ArtifactPlaceholder, artifact: Versioned): String = when {
        placeholder == ArtifactPlaceholder.RECENT -> placeholder.label
        artifact.versionNumber != null -> "${placeholder.label} v${artifact.versionNumber}"
        else -> placeholder.label
    }

    /** "Recent Context Raw — Covers <start> to <end> (1.2M tokens)". */
    fun rangeText(raw: RecentRaw): String {
        val start = raw.coversStart ?: return "Date range unavailable"
        val end = raw.coversEnd ?: return "Date range unavailable"
        return "Covers $start to $end" + (formatTokens(raw.sourceTokens)?.let { " ($it)" } ?: "")
    }

    /** "1.2M tokens" / "10K tokens" / "512 tokens". */
    fun formatTokens(n: Int?): String? {
        if (n == null || n <= 0) return null
        fun short(v: Double): String {
            val s = String.format(Locale.US, "%.1f", v)
            return if (s.endsWith(".0")) s.dropLast(2) else s
        }
        return when {
            n >= 1_000_000 -> "${short(n / 1_000_000.0)}M tokens"
            n >= 1_000 -> "${short(n / 1_000.0)}K tokens"
            else -> "$n tokens"
        }
    }

    fun unavailable(placeholder: ArtifactPlaceholder) = "[${placeholder.label} not available]"
}
