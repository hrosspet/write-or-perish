package org.loore.app

import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.references.EmptyReferences
import org.loore.app.feature.references.ReferencesScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.SaveLinkCopy
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * The References plus (Peter, 2026-12-11): "Save a reference" with the link
 * field first and, under a hairline, a PDF someone else wrote. The app points
 * at a closed port: every request fails as with no connection.
 */
@RunWith(AndroidJUnit4::class)
class ReferencesPlusTest {
    @get:Rule
    val compose = createComposeRule()

    private fun app(): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true))
        }
    }

    private fun label(text: String) = SemanticsMatcher.expectValue(SemanticsProperties.ContentDescription, listOf(text))

    @Test
    fun thePlusOpensSaveAReferenceWithTheLinkFirstAndThePdfBelow() {
        val app = app()
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app) } }
        compose.onNodeWithTag("references.add").assert(label("Save a reference")).performClick()
        compose.onNodeWithTag("saveReference").assertExists()
        compose.onNodeWithText("Save a reference").assertExists()
        compose.onNodeWithTag("saveLink.save").assertIsNotEnabled()
        compose.onNodeWithTag("saveLink.field").performTextInput("https://example.com/a")
        compose.onNodeWithTag("saveLink.save").assertIsEnabled()
        compose.onNodeWithTag("savePdf.line").assertTextEquals(SaveLinkCopy.PDF_LINE)
        compose.onNodeWithTag("savePdf.choose").assertTextEquals("Choose a PDF").assertIsEnabled()
    }

    /** A save that gets no answer: the sentence under the field, the sheet open, the link kept. */
    @Test
    fun aRefusalShowsUnderTheFieldAndTheSheetStays() {
        val app = app()
        compose.setContent { LooreTheme(ThemeChoice.LIGHT) { ReferencesScreen(app) } }
        compose.onNodeWithTag("references.add").performClick()
        compose.onNodeWithTag("saveLink.field").performTextInput("https://example.com/a")
        compose.onNodeWithTag("saveLink.save").performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("saveLink.refusal").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("saveLink.refusal").assertTextEquals("Loore could not be reached. Try again.")
        compose.onNodeWithTag("saveReference").assertExists()
    }

    @Test
    fun anEmptyListSaysHowToAddOne() {
        var opened = 0
        compose.setContent { LooreTheme(ThemeChoice.DARK) { EmptyReferences(onSave = { opened += 1 }, onImportPage = {}) } }
        compose.onNodeWithTag("references.empty").assertTextEquals(
            "Nothing saved yet. Save a link or a PDF, or add references from the sources on the Import page.",
        )
        assertEquals(0, opened)
    }
}
