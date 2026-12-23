package org.loore.app

import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performFirstLinkClick
import androidx.compose.ui.text.LinkAnnotation
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.gates.TermsScreen
import org.loore.app.feature.updates.UpdatesSheet
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.UpdatesModel
import org.loore.core.model.ChangelogSection
import org.loore.core.model.CurrentUser
import org.loore.core.model.UpdatesPayload
import org.loore.core.nav.WebPresentation
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * The links of the Beta announcement and of the Terms (2026-12-22): the page
 * for the phone's browser leaves the announcement and the Terms where they
 * are; the vision opens as a web page at its part, over the Terms too.
 */
@RunWith(AndroidJUnit4::class)
class ChangelogLinksTest {
    @get:Rule
    val compose = createComposeRule()

    private val section = ChangelogSection(
        id = "beta-opens", title = "Loore enters its Beta", date = "2026-12-22",
        body = "A challenging [vision](https://loore.org/vision#find-your-people).\n\n" +
            "One of three [subscription levels](https://loore.org/pricing).",
    )

    private fun app(termsUpToDate: Boolean): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, username = "ana", approved = true, termsUpToDate = termsUpToDate))
            pendingUpdates.value = UpdatesPayload(changelog = listOf(section))
            updatesBeforeTerms.value = !termsUpToDate
        }
    }

    /** The sheet as `RootScreen` shows it: over the Terms before they are accepted. */
    private fun show(app: AppState, terms: Boolean) = compose.setContent {
        LooreTheme(ThemeChoice.DARK) {
            if (terms) TermsScreen(app, onLink = { app.openLink(it) })
            val updates by app.pendingUpdates.collectAsState()
            updates?.let { payload ->
                val model = remember(payload) { UpdatesModel(payload, app.api, CoroutineScope(SupervisorJob() + Dispatchers.Main)) }
                UpdatesSheet(app, model, onClose = app::updatesClosed)
            }
        }
    }

    private fun follow(text: String, address: String) {
        compose.onAllNodes(hasText(text, substring = true)).onFirst()
            .performFirstLinkClick { (it.item as? LinkAnnotation.Clickable)?.tag == address }
        compose.waitForIdle()
        compose.mainClock.advanceTimeBy(1_000)
        compose.waitForIdle()
    }

    private val browser = WebPresentation("https://loore.org/pricing", WebPresentation.Kind.SYSTEM)
    private val vision = WebPresentation("https://loore.org/vision#find-your-people", WebPresentation.Kind.BROWSER)

    @Test
    fun theLevelsOpenInTheBrowserAndTheAnnouncementStays() {
        val app = app(termsUpToDate = true)
        show(app, terms = false)
        follow("subscription levels", "https://loore.org/pricing")
        assertEquals(browser, app.router.presentedWeb.value)
        assertNotNull(app.pendingUpdates.value)
        compose.onNodeWithTag("updates").assertIsDisplayed()
    }

    @Test
    fun beforeTheTermsTheAnnouncementStaysOverThem() {
        val app = app(termsUpToDate = false)
        show(app, terms = true)
        follow("subscription levels", "https://loore.org/pricing")
        assertEquals(browser, app.router.presentedWeb.value)
        assertNotNull(app.pendingUpdates.value)
        compose.onNodeWithTag("updates").assertIsDisplayed()
        compose.onNodeWithTag("terms.agree").assertExists()
    }

    @Test
    fun theTermsOwnLinkOpensInTheBrowserAndTheTermsStay() {
        val app = app(termsUpToDate = false)
        app.updatesClosed()
        show(app, terms = true)
        follow("The prices of the levels", "https://loore.org/pricing")
        assertEquals(browser, app.router.presentedWeb.value)
        compose.onNodeWithTag("terms.agree").assertExists()
    }

    /** The vision opens over the Terms, at its part; the Terms are there on return. */
    @Test
    fun beforeTheTermsTheVisionOpensAtItsPart() {
        val app = app(termsUpToDate = false)
        show(app, terms = true)
        follow("A challenging", "https://loore.org/vision#find-your-people")
        assertEquals(vision, app.router.presentedWeb.value)
        assertNull(app.pendingUpdates.value)
        compose.onNodeWithTag("terms.agree").assertExists()
    }
}
