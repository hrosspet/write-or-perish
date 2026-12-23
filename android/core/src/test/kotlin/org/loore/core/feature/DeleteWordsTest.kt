package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.NodeType
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.TreeNode

/** The words around deleting (A.243), the same as the web's `DeleteConfirmDialog.test.js`. */
class DeleteWordsTest {
    @Test
    fun anEntryAndAReplyAreCalledByTheirNames() {
        assertEquals("Delete this entry?", DeleteWords.title(isReply = false))
        assertEquals("Delete this reply?", DeleteWords.title(isReply = true))
        assertEquals("The replies stay, and they may repeat what it said. The entry shows as deleted.", DeleteWords.onlyThisDetail(isReply = false))
        assertEquals("You changed the AI usage of an entry that has replies.", DeleteWords.settingBody("AI usage", isReply = false))
    }

    @Test
    fun otherPeopleAreNamedOnlyWhereTheyCanReadAlong() {
        assertEquals("Yours and Loore's.", DeleteWords.withRepliesDetail(othersReply = false))
        assertEquals("Yours and Loore's. What other people wrote stays.", DeleteWords.withRepliesDetail(othersReply = true))
        assertEquals("Everything you wrote in it is deleted, and so are Loore's replies.", DeleteWords.threadBody(othersReply = false))
        assertEquals("Yours and Loore's. Other people's replies don't change.", DeleteWords.settingWithRepliesDetail(othersReply = true))

        fun loores(children: List<TreeNode> = emptyList()) =
            TreeNode(id = 2, nodeType = NodeType.LLM, userId = 90, privacyLevel = PrivacyLevel.PRIVATE, children = children)
        val somebody = TreeNode(id = 3, userId = 5, privacyLevel = PrivacyLevel.PUBLIC)
        assertFalse(DeleteWords.othersMayReply(PrivacyLevel.PRIVATE, listOf(loores()), me = 1))
        assertTrue(DeleteWords.othersMayReply(PrivacyLevel.PUBLIC))
        assertTrue(DeleteWords.othersMayReply(PrivacyLevel.CIRCLES))
        // It was public once, and somebody answered below Loore's reply.
        assertTrue(DeleteWords.othersMayReply(PrivacyLevel.PRIVATE, listOf(loores(listOf(somebody))), me = 1))
    }

    @Test
    fun theNoteSaysWhatElseWent() {
        assertEquals("Deleted.", DeleteWords.note(1, promptDeleted = false))
        assertEquals("Deleted, with 1 reply.", DeleteWords.note(2, promptDeleted = false))
        assertEquals("Deleted, with the system prompt.", DeleteWords.note(2, promptDeleted = true))
        assertEquals("Deleted, with 3 replies and the system prompt.", DeleteWords.note(5, promptDeleted = true))
    }
}
