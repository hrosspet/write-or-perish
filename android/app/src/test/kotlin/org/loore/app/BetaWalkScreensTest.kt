package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.feature.thread.focalAuthorName
import org.loore.core.model.LogCard
import org.loore.core.model.NodeAuthor
import org.loore.core.model.NodeDetail

/**
 * What the Beta walk of 2026-12-12 changed on the web and the iPhone (#897,
 * #899), on Android's screens under Robolectric (structure and texts, not
 * looks): Loore's label.
 */
@RunWith(AndroidJUnit4::class)
class BetaWalkScreensTest {
    @get:Rule
    val compose = createComposeRule()

    /** A first reflection's first message, which Loore prepared, is labelled "Loore" (web `NodeFooter`, `by_loore`). */
    @Test
    fun aMessageLoorePreparedIsLabelledLoore() {
        val prepared = LogCard(id = 21, preview = "Welcome. Are you ready?", username = "gpt-6-luna", llmModel = "gpt-6-luna", byLoore = true)
        assertEquals("Loore", BubbleData.of(prepared).displayName)
        assertEquals("Loore · via ana", BubbleData.of(prepared).copy(isPublic = true, humanOwnerUsername = "ana").displayName)
        assertEquals("gpt-6-luna", BubbleData.of(prepared.copy(byLoore = false)).displayName)
        assertEquals("ana", BubbleData(id = 1, username = "ana").displayName)
        // The focal card's footer.
        val node = NodeDetail(id = 21, content = "Welcome.", llmModel = "gpt-6-luna", byLoore = true, user = NodeAuthor(3, "gpt-6-luna"))
        assertEquals("Loore", focalAuthorName(node))
        assertEquals("gpt-6-luna", focalAuthorName(node.copy(byLoore = false)))
        assertEquals("ana", focalAuthorName(NodeDetail(id = 22, content = "x", user = NodeAuthor(5, "ana"))))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { BubbleCard(BubbleData.of(prepared), onOpen = {}) } }
        compose.onNodeWithText("Loore").assertIsDisplayed()
        compose.onNodeWithText("gpt-6-luna").assertDoesNotExist()
    }
}
