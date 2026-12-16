package org.loore.app

import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.isHeading
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.isSelected
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performFirstLinkClick
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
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
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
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

    private fun app(user: CurrentUser = CurrentUser(id = 5, approved = true, termsUpToDate = true)): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(user)
        }
    }

    /**
     * The first-visit stories (2026-12-14, the web's PR 910): with the account's External
     * references switch off, the sheet says that what is saved is kept and when Loore
     * searches it, once, above the PDF part; "Account" closes the sheet and opens Account.
     */
    @Test
    fun withExternalReferencesOffTheSheetSaysWhenLooreSearchesASave() {
        val app = app(CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentAvailable = true, externalContentEnabled = false))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app) } }
        compose.onNodeWithTag("references.add").performClick()
        compose.onNodeWithTag("saveLink.referencesOff").assertTextEquals(
            "External references are off. What you save here is kept, and Loore searches and quotes it only after you turn them on in Account.",
        ).performFirstLinkClick()
        compose.waitForIdle()
        compose.onNodeWithTag("saveReference").assertDoesNotExist()
        assertTrue(AppTab.entries.any { app.router.path(it).lastOrNull() == AppRoute.Account("references") })
    }

    /** The switch on, or no switch on this server: nothing to turn on, no line. */
    @Test
    fun withExternalReferencesOnOrNoSwitchThereIsNoLine() {
        for (user in listOf(
            CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentAvailable = true, externalContentEnabled = true),
            CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentAvailable = false, externalContentEnabled = false),
        )) {
            assertFalse(SaveLinkCopy.referencesOff(user))
        }
        assertFalse(SaveLinkCopy.referencesOff(null))
        val app = app(CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentAvailable = true, externalContentEnabled = true))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app) } }
        compose.onNodeWithTag("references.add").performClick()
        compose.onNodeWithTag("saveReference").assertExists()
        compose.onNodeWithTag("saveLink.referencesOff").assertDoesNotExist()
    }

    private fun label(text: String) = SemanticsMatcher.expectValue(SemanticsProperties.ContentDescription, listOf(text))

    private val isNotHeading = SemanticsMatcher.keyNotDefined(SemanticsProperties.Heading)

    /**
     * Peter, 2026-12-14: the web's two-part header, "Log | References". On References,
     * References is the heading and the Log beside it opens the Log tab at its root; Search
     * and the plus stay where they were. Opened from More too.
     */
    @Test
    fun theHeaderNamesTheLogBesideReferencesAndTheLogOpensIt() {
        val app = app()
        app.open(AppRoute.References())
        assertEquals(AppTab.MORE, app.router.selectedTab.value)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app) } }
        compose.onNodeWithTag("records.references").assertTextEquals("References").assert(isHeading()).assert(isSelected())
        compose.onNodeWithTag("records.log").assertTextEquals("Log").assert(hasClickAction()).assert(isNotHeading)
        compose.onNodeWithTag("references.search").assertExists()
        compose.onNodeWithTag("references.add").assertExists()
        compose.onNodeWithTag("records.log").performClick()
        compose.waitForIdle()
        assertEquals(AppTab.LOG, app.router.selectedTab.value)
        assertEquals(emptyList<AppRoute>(), app.router.path(AppTab.LOG))
        // More keeps its own page, as with any tab switch.
        assertEquals(listOf<AppRoute>(AppRoute.References()), app.router.path(AppTab.MORE))
    }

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
        compose.setContent { LooreTheme(ThemeChoice.DARK) { EmptyReferences(onSave = { opened += 1 }) } }
        compose.onNodeWithTag("references.empty").assertTextEquals(
            "Nothing saved yet. Save a link or a PDF, or add references from the sources below.",
        )
        assertEquals(0, opened)
    }
}
