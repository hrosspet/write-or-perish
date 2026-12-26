package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.array
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.json.stringValue

/**
 * `audience` on a shared node, for its author and its readers: the people who
 * read the entry and the replies in its thread (`docs/CIRCLES.md`). The server
 * sends it only while Circles is on for the viewer. Nobody can be chosen on
 * Android yet; the app says who reads what is shared already.
 */
data class NodeAudience(
    /** The shared entry the thread belongs to. */
    val entryId: Int,
    /** "" in a thread Loore opened for two people: it belongs to neither. */
    val author: String = "",
    val readers: List<String> = emptyList(),
    /** The node is the shared entry itself, not a reply in its thread. */
    val isEntry: Boolean = false,
) {
    /** Everyone who sees a reply in the shared thread, except the one writing it. */
    fun replyReaders(me: String?): List<String> = (listOf(author) + readers).filter { it.isNotEmpty() && it != me }

    companion object {
        fun from(o: JsonObject): NodeAudience? {
            val entryId = o.int("entry_id") ?: return null
            return NodeAudience(
                entryId, author = o.string("author", ""),
                readers = o.array("readers")?.mapNotNull { it.stringValue } ?: emptyList(), isEntry = o.bool("is_entry", false),
            )
        }
    }
}

/** Who can read what is shared: the web's sentences (`utils/circles.js`, `PrivacySelector.js`, `CircleDialogs.js`). */
object CirclesWording {
    const val WHO_CAN_READ = "Who can read this"
    /** An entry at Circles that nobody was chosen for. */
    const val NOBODY_ELSE = "No other user can read this."
    /** The entry's readers are not known here (its answer hasn't come): never that nobody can see it. */
    const val CHOSEN_PEOPLE = "The people you chose can see this note."
    const val THREADS_PEOPLE = "The people this thread is shared with"
    /** A reply in a thread that everybody else has left, or was taken out of. */
    const val NOBODY_LEFT = "No other user can read this now."

    /** "@ben"; a name that already has its "@" keeps the one. */
    fun at(name: String): String = name.trimStart('@').let { if (it.isEmpty()) "" else "@$it" }

    /** ["a", "b", "c"] → "@a, @b and @c". */
    fun joinNames(names: List<String>): String {
        val list = names.map(::at).filter { it.isNotEmpty() }
        return if (list.size < 2) list.joinToString("") else list.dropLast(1).joinToString(", ") + " and " + list.last()
    }

    /** Under the level of a shared entry that is being edited; [readers] null: not known. */
    fun entryNote(readers: List<String>?): String = when {
        readers == null -> CHOSEN_PEOPLE
        readers.isEmpty() -> NOBODY_ELSE
        else -> "${joinNames(readers)} can read this entry and reply to it. No other user can."
    }

    /** In place of the level of a reply in a shared thread: its people read it. [readers] null: not known yet. */
    fun threadNote(readers: List<String>?): String = when {
        readers == null -> "$THREADS_PEOPLE."
        readers.isEmpty() -> NOBODY_LEFT
        else -> "${joinNames(readers)} will see it, with your name. No other user can."
    }

    /** Under the level of a reply in a shared thread that is being edited. */
    fun replyNote(readers: List<String>): String =
        if (readers.isEmpty()) NOBODY_LEFT else "${joinNames(readers)} can read this reply. No other user can."

    /** "Send this reply?", before a reply goes into a shared thread; [readers] null: not known. */
    fun replyQuestion(readers: List<String>?): String =
        "${if (readers == null) THREADS_PEOPLE else joinNames(readers)} will see it, with your name."
}
