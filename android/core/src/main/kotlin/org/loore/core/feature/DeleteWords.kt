package org.loore.core.feature

import org.loore.core.model.AncestorNode
import org.loore.core.model.LogCard
import org.loore.core.model.NodeDetail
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

    /** A reply pinned in somebody else's thread, from its Log card: the reply and what is below it, not the thread. */
    const val PINNED_BODY =
        "This reply and everything below it is deleted, yours and Loore's. What other people wrote stays."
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
     * it, or one of the replies below it on the page, or one of these is
     * somebody else's.
     */
    fun othersMayReply(privacy: PrivacyLevel?, replies: List<TreeNode> = emptyList(), me: Int? = null): Boolean =
        (privacy != null && privacy != PrivacyLevel.PRIVATE) || replies.any { reply ->
            (!reply.inaccessible && isSomebodyElses(reply.userId, reply.nodeType, reply.llmModel, me)) ||
                othersMayReply(reply.privacyLevel, reply.children, me)
        }

    /**
     * The same for an ancestor of the entry the page shows: it comes without its
     * replies, and the page holds the ones that lead here.
     */
    fun othersMayReply(ancestor: AncestorNode, page: NodeDetail?, me: Int?): Boolean {
        if (othersMayReply(ancestor.privacyLevel)) return true
        val at = page?.ancestors?.indexOfFirst { it.id == ancestor.id } ?: -1
        if (page == null || at < 0) return false
        return page.ancestors.drop(at + 1).any {
            othersMayReply(it.privacyLevel) || isSomebodyElses(it.userId, it.nodeType, it.llmModel, me)
        } || isSomebodyElses(page.user?.id, page.nodeType, page.llmModel, me) ||
            othersMayReply(page.privacyLevel, page.children, me)
    }

    private fun isSomebodyElses(writer: Int?, type: NodeType, model: String?, me: Int?) =
        type != NodeType.LLM && model == null && me != null && writer != null && writer != me

    /**
     * Whether "What other people wrote stays" is said for a Log card's thread:
     * a card of it is one that others read. A card without a level shows
     * somebody else's reply; a public reply without a card is not known here.
     */
    fun othersReadThread(card: LogCard, cards: List<LogCard>): Boolean =
        (cards + card).any { it.threadRootId == card.threadRootId && it.privacyLevel != PrivacyLevel.PRIVATE }
}
