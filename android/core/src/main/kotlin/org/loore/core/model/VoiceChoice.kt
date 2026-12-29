package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.list
import org.loore.core.json.string

/**
 * `GET /api/voices`: the voices Loore can read in and the one this account
 * hears. The app shows its name; it is chosen on the web page
 * (`/account/voice`). Port of `VoiceChoice.swift`.
 */
data class VoiceChoice(
    /** Null for an account that never chose: it follows the default. */
    val current: String? = null,
    val defaultId: String? = null,
    val voices: List<Voice> = emptyList(),
) {
    data class Voice(val id: String, val name: String)

    /** The chosen voice, or the default while there is no choice or the chosen one is no longer offered. */
    val inUse: Voice? get() = voices.firstOrNull { it.id == current } ?: voices.firstOrNull { it.id == defaultId }

    companion object {
        const val TITLE = "Loore's voice"
        const val HELPER = "The voice in which Loore reads aloud to you."

        fun from(o: JsonObject) = VoiceChoice(
            current = o.string("current"),
            defaultId = o.string("default"),
            voices = o.list("voices") { v ->
                val id = v.string("id")
                val name = v.string("name")
                if (id == null || name == null) null else Voice(id, name)
            },
        )
    }
}
