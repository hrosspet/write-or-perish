package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.shadows.ShadowDialog
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.workspace.VersionHistorySheet
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.VersionHistorySource
import org.loore.core.feature.VersionId
import org.loore.core.feature.VersionSummary
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/** "Revert to this version" in the history asks first (#893): nothing is reverted before the yes. */
@RunWith(AndroidJUnit4::class)
class RevertQuestionScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private val reverted = mutableListOf<Int>()
    private var closed = 0

    private fun openOlderVersion() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        val source = VersionHistorySource(
            "Todo History",
            "todo list",
            loadVersions = { listOf(VersionSummary(VersionId.Row(20), 2), VersionSummary(VersionId.Row(10), 1)) },
            loadContent = { "- [ ] milk" },
            revert = { reverted += it.versionNumber },
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { VersionHistorySheet(app, source, onClose = { closed += 1 }) } }
        compose.onNodeWithTag("versionHistory.v1").performClick()
        compose.onNodeWithTag("versionHistory.revert").performClick()
        compose.onNodeWithTag("revertQuestion").assertIsDisplayed()
        assertEquals("nothing before the yes", emptyList<Int>(), reverted)
    }

    private fun assertLeftAsItWas() {
        compose.waitForIdle()
        assertEquals(0, compose.onAllNodesWithTag("revertQuestion").fetchSemanticsNodes().size)
        assertEquals(emptyList<Int>(), reverted)
        assertEquals("the history stays open", 0, closed)
        compose.onNodeWithTag("versionHistory.revert").assertIsDisplayed()
    }

    @Test
    fun cancelLeavesEverythingAsItWas() {
        openOlderVersion()
        compose.onNodeWithText("It replaces your current todo list. The current text stays in the Todo History.").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        assertLeftAsItWas()
    }

    @Test
    fun backLeavesEverythingAsItWas() {
        openOlderVersion()
        // The system's Back goes to the question's own window.
        @Suppress("DEPRECATION")
        compose.runOnUiThread { ShadowDialog.getLatestDialog().onBackPressed() }
        assertLeftAsItWas()
    }

    @Test
    fun theYesRevertsOnce() {
        openOlderVersion()
        compose.onNodeWithText("Revert").performClick()
        compose.waitUntil(5_000) { closed > 0 }
        assertEquals(listOf(1), reverted)
        assertEquals(0, compose.onAllNodesWithTag("revertQuestion").fetchSemanticsNodes().size)
    }
}
