package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.string

/**
 * An answer of Loore's that the person spoke over in a live conversation (`docs/LIVE-CALL.md`,
 * "An answer that was spoken over"): the entry's `interrupted`, beside its whole `content`.
 * [said] and [rest] are Markdown of their own; [said] is empty when the person spoke before
 * Loore did. The server writes the [line] for who reads it.
 */
data class SpokenOver(val said: String, val line: String, val rest: String) {
    /** What a card, a title or any single line shows: only what was said, or that nothing was. */
    val saidOnly: String get() = said.ifEmpty { line.substringBefore(". ").removeSuffix(".").removeSuffix(":") + "." }

    companion object {
        /** Null for every other answer. */
        fun from(o: JsonObject?): SpokenOver? {
            return SpokenOver(o?.string("said") ?: return null, o.string("line") ?: return null, o.string("rest") ?: return null)
        }
    }
}
