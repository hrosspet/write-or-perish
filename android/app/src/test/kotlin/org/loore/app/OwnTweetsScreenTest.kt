package org.loore.app

import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.importdata.ImportScreen
import org.loore.app.feature.references.ReferencesScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.OwnTweets
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * "Your tweets from the Community Archive" on the Import screen (A.184): the
 * card for a known X account, the line pointing to Connect X otherwise, and
 * the Community Archive card's question for the person's own handle. The app
 * points at a closed port.
 */
@RunWith(AndroidJUnit4::class)
class OwnTweetsScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private fun app(own: String?): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, ownTweetsHandle = own))
        }
    }

    @Test
    fun aKnownXAccountGetsTheCardAboveTheFileImporters() {
        val app = app("ada")
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportScreen(app) } }
        compose.onNodeWithTag("import.ownTweets").assertExists()
        compose.onNodeWithText(OwnTweets.TITLE).assertExists()
        compose.onNodeWithTag("import.ownTweetsExplained")
            .assertTextEquals(OwnTweets.EXPLAINED_LEAD + OwnTweets.EXPLAINED_LINK + OwnTweets.EXPLAINED_TAIL)
        compose.onNodeWithTag("import.ownTweetsSource").assertTextEquals(OwnTweets.source("ada"))
        compose.onNodeWithTag("import.ownTweetsFetch").assertTextEquals("Fetch my tweets").assertIsEnabled()
        compose.onNodeWithTag("import.ownTweetsHint").assertDoesNotExist()
        compose.onNodeWithTag("import.twitter").assertIsEnabled()
    }

    @Test
    fun withoutAKnownXAccountOneLinePointsToConnectX() {
        val app = app(null)
        compose.setContent { LooreTheme(ThemeChoice.LIGHT) { ImportScreen(app) } }
        compose.onNodeWithTag("import.ownTweetsHint").assertExists()
        compose.onNodeWithTag("import.ownTweetsHintText").assertTextEquals(
            "Loore can bring in your tweets as entries once it knows your X account: connect X on your Account page.",
        )
        compose.onNodeWithTag("import.ownTweets").assertDoesNotExist()
    }

    /**
     * On the Community Archive card, in "Save a reference"'s sources since
     * 2026-12-16: the question shows above the sheet; "Import as entries"
     * closes the sheet and opens Import at the own tweets card.
     */
    @Test
    fun theirOwnHandleOnTheCommunityArchiveCardAsksFirst() {
        val app = app("ada")
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ReferencesScreen(app, anchor = "sources") } }
        compose.onNodeWithTag("import.caHelp").performScrollTo().assertTextEquals(
            OwnTweets.CA_HELP_LEAD + OwnTweets.CA_HELP_LINK + OwnTweets.CA_HELP_TAIL,
        )
        compose.onNodeWithTag("import.caUsername").performScrollTo().performTextInput("@Ada")
        compose.onNodeWithTag("import.caFetch").performScrollTo().performClick()
        compose.onNodeWithTag("import.ownTweetsChoice").assertExists()
        compose.onNodeWithText("These are your own tweets").assertExists()
        compose.onNodeWithText("@ada").assertExists()
        compose.onNodeWithText(OwnTweets.CHOICE_TEXT).assertExists()
        compose.onNodeWithText("Save as references").assertExists()
        compose.onNodeWithText("Loore saves them on this page.").assertExists()
        compose.onNodeWithText("Import as entries").assertExists()
        compose.onNodeWithText("Opens the Import page, where you confirm the import.").assertExists()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("import.ownTweetsChoice").assertDoesNotExist()
        compose.onNodeWithTag("saveReference").assertExists()

        compose.onNodeWithTag("import.caFetch").performScrollTo().performClick()
        compose.onNodeWithText("Import as entries").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("import.ownTweetsChoice").assertDoesNotExist()
        compose.onNodeWithTag("saveReference").assertDoesNotExist()
        assertTrue(AppTab.entries.any { app.router.path(it).lastOrNull() == AppRoute.ImportData("own-tweets") })
    }
}
