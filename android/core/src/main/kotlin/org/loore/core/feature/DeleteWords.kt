package org.loore.core.feature

import org.loore.core.model.NodeType
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.TreeNode

/**
 * The words around deleting an entry (web `utils/deleteWords`, iPhone
 * `DeleteWords`, A.243). What the person wrote is an "entry", what Loore wrote
 * a "reply"; other people are named only where they can read along.
 */
object DeleteWords {
    const val FAILED = "This could not be deleted. Please try again."
    const val TEXT = "The text is deleted, with its earlier versions."
    const val REPLIES_BELOW = "There are replies below it."
    const val WITH_REPLIES = "Delete it and the replies below it"
    const val THREAD_TITLE = "Delete the whole thread?"
    const val THREAD_DELETED = "Thread deleted."
    private const val YOURS_AND_LOORES = "Yours and Loore's."

    fun thing(isReply: Boolean) = if (isReply) "reply" else "entry"

    fun title(isReply: Boolean) = "Delete this ${thing(isReply)}?"

    fun onlyThis(isReply: Boolean) = "Delete only this ${thing(isReply)}"

    fun onlyThisDetail(isReply: Boolean) =
        "The replies stay, and they may repeat what it said. The ${thing(isReply)} shows as deleted."

    fun withRepliesDetail(othersReply: Boolean) =
        YOURS_AND_LOORES + if (othersReply) " What other people wrote stays." else ""

    fun threadBody(othersReply: Boolean) =
        "Everything you wrote in it is deleted, and so are Loore's replies." +
            if (othersReply) " What other people wrote stays, and above it your entries show as deleted." else ""

    fun promptBody(listedIn: String) =
        "Nothing else is left in this session. If you keep the system prompt, $listedIn shows the session by its text."

    /** "Apply to replies too?": what the changed setting was changed on, and the second answer's detail. */
    fun settingBody(what: String, isReply: Boolean) =
        "You changed the $what of ${if (isReply) "a reply" else "an entry"} that has replies."

    fun settingWithRepliesDetail(othersReply: Boolean) =
        YOURS_AND_LOORES + if (othersReply) " Other people's replies don't change." else ""

    /**
     * "Deleted, with 3 replies and the system prompt." [scheduled]: every entry
     * the server took, the one asked for and the prompt among them.
     */
    fun note(scheduled: Int, promptDeleted: Boolean): String {
        val replies = scheduled - 1 - if (promptDeleted) 1 else 0
        val parts = listOfNotNull(
            if (replies > 0) "$replies repl${if (replies == 1) "y" else "ies"}" else null,
            if (promptDeleted) "the system prompt" else null,
        )
        return if (parts.isEmpty()) "Deleted." else "Deleted, with ${parts.joinToString(" and ")}."
    }

    /**
     * Whether other people's replies can stand under an entry: others can read
     * it, or one of the replies on the page is somebody else's.
     */
    fun othersMayReply(privacy: PrivacyLevel?, replies: List<TreeNode> = emptyList(), me: Int? = null): Boolean =
        (privacy != null && privacy != PrivacyLevel.PRIVATE) || replies.any { reply ->
            val isLoores = reply.nodeType == NodeType.LLM || reply.llmModel != null
            val writer = reply.userId
            (!reply.inaccessible && !isLoores && me != null && writer != null && writer != me) ||
                othersMayReply(null, reply.children, me)
        }
}
