package org.loore.app

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.click
import androidx.compose.ui.test.isHeading
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.isSelected
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performFirstLinkClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.unit.dp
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
import org.loore.app.state.LocalSessionModels
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.ImportReferencesModel
import org.loore.core.feature.ReferencesCopy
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
 * field first and, under a hairline, "Add from other sources" with a PDF
 * someone else wrote and the source cards (2026-12-16). The app points at a
 * closed port: every request fails as with no connection.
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

    private fun state(text: String) = SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, text)

    /** The session's models resume on the main looper, which only a node lookup runs otherwise. */
    private fun idle() = org.robolectric.shadows.ShadowLooper.idleMainLooper()

    private fun top(tag: String) = compose.onNodeWithTag(tag).fetchSemanticsNode().positionInRoot.y

    /**
     * Peter, 2026-12-16: "Pls move this menu into the dialog that opens after clicking the plus icon. The dialog
     * should open with the menu collapsed. The choose a pdf should be part of the collapsed menu". The link first;
     * under it "Add from other sources", closed at every plus; open, the PDF part and then the cards.
     */
    @Test
    fun thePlusOpensSaveAReferenceWithTheSourcesClosed() {
        val app = app(CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentEnabled = true))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app) } }
        // Not on the screen any more.
        compose.onNodeWithTag("references.sourcesToggle").assertDoesNotExist()
        compose.onNodeWithTag("references.add").assert(label("Save a reference")).performClick()
        compose.onNodeWithTag("saveReference").assertExists()
        compose.onNodeWithText("Save a reference").assertExists()
        compose.onNodeWithTag("saveLink.save").assertIsNotEnabled()
        compose.onNodeWithTag("saveLink.field").performTextInput("https://example.com/a")
        compose.onNodeWithTag("saveLink.save").assertIsEnabled()
        compose.onNodeWithTag("references.sourcesToggle").assertTextEquals("Add from other sources")
            .assert(hasClickAction()).assert(state("Collapsed"))
        compose.onNodeWithTag("savePdf.line").assertDoesNotExist()
        compose.onNodeWithTag("savePdf.choose").assertDoesNotExist()
        compose.onNodeWithTag("import.caCard").assertDoesNotExist()

        compose.onNodeWithTag("references.sourcesToggle").performClick()
        compose.onNodeWithTag("references.sourcesToggle").assert(state("Expanded"))
        compose.onNodeWithTag("savePdf.line").assertTextEquals(SaveLinkCopy.PDF_LINE)
        compose.onNodeWithTag("savePdf.choose").assertTextEquals("Choose a PDF").assertIsEnabled()
        assertTrue("the link above the row", top("saveLink.field") < top("references.sourcesToggle"))
        assertTrue("the PDF part first", top("references.sourcesToggle") < top("savePdf.line"))
        assertTrue(top("savePdf.choose") < top("import.caCard"))
        assertTrue(top("import.caCard") < top("import.xCard"))
        assertTrue(top("import.xCard") < top("import.shareSheetCard"))
        // The title row with Close stays while the rest scrolls.
        compose.onNodeWithTag("import.shareSheetCard").performScrollTo()
        compose.onNodeWithTag("saveReference.close").assertIsDisplayed()

        compose.onNodeWithTag("saveReference.close").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("saveReference").assertDoesNotExist()
        compose.onNodeWithTag("references.add").performClick()
        compose.onNodeWithTag("references.sourcesToggle").assert(state("Collapsed"))
        compose.onNodeWithTag("savePdf.line").assertDoesNotExist()
        compose.onNodeWithTag("saveLink.field").assertTextContains("https://example.com/a")
    }

    /**
     * An arrival to use a source (Account's "References page", Import's own tweets card and its PDF sentence,
     * X notices, the X connect's return): the sheet opens with "Add from other sources" open; once per arrival,
     * so the screen brought back (here: its saved state restored) does not open it again.
     */
    @Test
    fun anArrivalForASourceOpensTheSheetWithTheSourcesOpen() {
        val app = app()
        val restore = StateRestorationTester(compose)
        var anchor by mutableStateOf("pdf")
        restore.setContent { LooreTheme(ThemeChoice.DARK) { key(anchor) { ReferencesScreen(app, anchor = anchor) } } }
        compose.onNodeWithTag("saveReference").assertExists()
        compose.onNodeWithTag("references.sourcesToggle").assert(state("Expanded"))
        compose.onNodeWithTag("savePdf.choose").assertExists()
        compose.onNodeWithTag("saveReference.close").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("saveReference").assertDoesNotExist()
        restore.emulateSavedInstanceStateRestore()
        compose.waitForIdle()
        compose.onNodeWithTag("saveReference").assertDoesNotExist()

        for (next in listOf("sources", "x-bookmarks")) {
            anchor = next
            compose.waitForIdle()
            compose.onNodeWithTag("saveReference").assertExists()
            compose.onNodeWithTag("references.sourcesToggle").assert(state("Expanded"))
            compose.onNodeWithTag("import.xCard").assertExists()
            compose.onNodeWithTag("saveReference.close").performClick()
            compose.waitForIdle()
        }
    }

    /**
     * The empty list: "the sources below" is false now, so both parts are links to the sheet with
     * "Add from other sources" open (the first at the top, the second at the row).
     */
    @Test
    fun anEmptyListNamesTheClipperOnlyWhenItIsInTheStore() {
        compose.setContent { LooreTheme(ThemeChoice.DARK) { EmptyReferences(onSave = {}, onSources = {}, clipperInStore = true) } }
        compose.onNodeWithTag("references.empty").assertTextEquals(
            "Nothing saved yet. Save a link or a PDF, or add references from other sources. " +
                "On a computer, the Loore Clipper for Chrome saves the page you are reading with one key press.",
        )
    }

    @Test
    fun anEmptyListSaysHowToAddOne() {
        var saved = 0
        var sources = 0
        compose.setContent { LooreTheme(ThemeChoice.DARK) { EmptyReferences(onSave = { saved += 1 }, onSources = { sources += 1 }) } }
        compose.onNodeWithTag("references.empty").assertTextEquals(
            "Nothing saved yet. Save a link or a PDF, or add references from other sources.",
        )
        compose.onNodeWithTag("references.empty").performFirstLinkClick { (it.item as? LinkAnnotation.Clickable)?.tag == "sources" }
        assertEquals(0 to 1, saved to sources)
        compose.onNodeWithTag("references.empty").performFirstLinkClick()
        assertEquals(1 to 1, saved to sources)
    }

    /**
     * Peter, 2026-12-16: the intro moves into a popup from the References title, "as it's done usually"; only on
     * References. A "?" beside the name (touch area 48 dp) opens the same words in a menu under it; its "Import
     * page" closes the menu and opens Import.
     */
    @Test
    fun theQuestionMarkBesideReferencesSaysWhatAReferenceIs() {
        val app = app()
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app) } }
        compose.onNodeWithTag("references.intro").assertDoesNotExist()
        compose.onNodeWithText(ReferencesCopy.INTRO_LEAD, substring = true).assertDoesNotExist()
        val info = compose.onNodeWithTag("references.info").assert(label("What is a reference?")).assert(hasClickAction())
        val left = { tag: String -> compose.onNodeWithTag(tag).fetchSemanticsNode().positionInRoot.x }
        assertTrue("right of the name", left("references.info") > left("records.references"))
        assertTrue("left of Search", left("references.info") < left("references.search"))
        // A tap 8 dp beside the 28 dp box of the plain "?" (no ring since 2026-12-17) still opens it (the 48 dp
        // touch area).
        info.performTouchInput { click(Offset(-8.dp.toPx(), centerY)) }
        compose.onNodeWithTag("references.intro").assertTextEquals(
            ReferencesCopy.INTRO_LEAD + ReferencesCopy.INTRO_LINK + ReferencesCopy.INTRO_TAIL,
        ).performFirstLinkClick()
        compose.waitForIdle()
        compose.onNodeWithTag("references.intro").assertDoesNotExist()
        assertTrue(AppTab.entries.any { app.router.path(it).lastOrNull() == AppRoute.ImportData() })
    }

    /**
     * The cards' state is the screen's (2026-12-16): closing the sheet stops nothing, the card keeps its line,
     * and a line that arrives with the sheet closed is a toast too.
     */
    @Test
    fun aLineThatArrivesAfterTheSheetClosedIsAToastAndStaysInItsCard() {
        val app = app()
        val models = SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalSessionModels provides models) { ReferencesScreen(app, anchor = "sources") }
            }
        }
        compose.onNodeWithTag("import.caCard").assertExists()
        val sources = models.keep<ImportReferencesModel>("import/references") { error("the screen keeps it") }
        compose.onNodeWithTag("import.caUsername").performScrollTo().performTextInput("someone")
        compose.onNodeWithTag("import.caFetch").performScrollTo().performClick()
        compose.waitUntil(5_000) { idle(); sources.state.value.caStatus != null && !sources.state.value.busy }
        val line = sources.state.value.caStatus!!
        assertTrue("shown in the card: no toast", app.toasts.toasts.value.isEmpty())

        compose.onNodeWithTag("saveReference.close").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("saveReference").assertDoesNotExist()
        sources.fetchCommunityArchive()
        compose.waitUntil(5_000) { idle(); app.toasts.toasts.value.isNotEmpty() }
        assertEquals(line, app.toasts.toasts.value.last().message)

        compose.waitUntil(5_000) { idle(); !sources.state.value.busy }
        compose.onNodeWithTag("references.add").performClick()
        compose.onNodeWithTag("references.sourcesToggle").performClick()
        compose.onNodeWithTag("import.caUsername").performScrollTo().assertTextContains("someone")
        compose.onNodeWithTag("import.status").performScrollTo().assertTextEquals(line)
        models.close()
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

}
