package org.loore.app

import androidx.compose.foundation.layout.Column
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.gates.PrefillConsentCard
import org.loore.app.feature.gates.StepBeforeHomeScreen
import org.loore.app.feature.home.HomeScreen
import org.loore.app.navigation.FreePeriodNoticeBar
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.PrefillText
import org.loore.core.model.CurrentUser
import org.loore.core.model.FirstQuestion
import org.loore.core.model.FirstQuestionText
import org.loore.core.model.FreePeriodState
import org.loore.core.model.FreePeriodText
import org.loore.core.model.PrefillOffer
import org.loore.core.model.PreparedNotice
import org.loore.core.model.SubscriptionState
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.time.Instant

/**
 * What the web and the iPhone got on 14 December 2026, on Android's screens
 * under Robolectric (structure and texts, not looks): the notice before
 * payments are possible (PR 916), the question about the tweets, Home's first
 * question and the empty-account notice (PR 883, PR 918).
 */
@RunWith(AndroidJUnit4::class)
class FirstVisitScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val prefs = InMemoryPrefs()

    private fun app(user: CurrentUser): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), prefs, scope).apply {
            skipUpdates = true
            useForTesting(user)
        }
    }

    private val base = CurrentUser(id = 5, username = "ana", approved = true, termsUpToDate = true, twitterLogin = true, timezone = "UTC")

    /** Before payments are possible: the line says Loore stays open, with no link to the subscription. */
    @Test
    fun theNoticeWithoutPaymentsHasNoLink() {
        val app = app(
            base.copy(
                paymentsEnabled = true, paymentsOpen = false,
                subscription = SubscriptionState(state = "set_by_hand", planSetByHand = true),
                freePeriod = FreePeriodState(state = "ended", endsAt = Instant.now().minusSeconds(86_400), keptOpen = true),
            ),
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { Column { FreePeriodNoticeBar(app, null) } } }
        compose.onNodeWithText(FreePeriodText.KEPT_OPEN_NOTICE).assertExists()
        compose.onNodeWithTag("freePeriod.notice.subscription").assertDoesNotExist()
        compose.onNodeWithContentDescription("Dismiss").performClick()
        compose.onNodeWithTag("freePeriod.notice").assertDoesNotExist()
    }

    /** No offer from the server: no question (the old card asked every X sign-in). */
    @Test
    fun theTweetsQuestionIsAskedOnlyWithAnOffer() {
        val app = app(base)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { Column { PrefillConsentCard(app) } } }
        compose.onNodeWithTag("prefillConsent").assertDoesNotExist()
        app.useForTesting(base.copy(prefillOffer = PrefillOffer("ask", "bundle", profile = true, intentions = true)))
        compose.waitForIdle()
        compose.onNodeWithTag("prefill.heading").assertTextContains(PrefillText.HEADING)
        compose.onNodeWithTag("prefill.body").assertTextContains(PrefillText.body(PrefillOffer("ask", "bundle", true, true)))
        compose.onNodeWithText(PrefillText.YES).assertExists()
        compose.onNodeWithText(PrefillText.NOT_NOW).assertExists()
        compose.onNodeWithText(PrefillText.LATER).assertExists()
        compose.onNodeWithText("WHILE YOU WAIT").assertExists()
    }

    private val lead = "What brought you here, at this point in your life?"
    private val waiting = FreePeriodState(
        state = "running", source = "signup",
        question = FirstQuestion("$lead Take a moment to look back.", lead = lead, pending = true),
    )

    /**
     * After the start: the usual Home, whose heading is the first sentence of
     * the question (Peter, 2026-12-22). A failure to open its thread is said there.
     */
    @Test
    fun homeAsksTheFirstQuestionUntilThePersonHasWritten() {
        val user = base.copy(voiceModeEnabled = true, freePeriod = waiting, hasOwnEntries = false)
        val app = app(user)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        compose.onNodeWithTag("home.question").assertTextContains(lead)
        compose.onNodeWithTag("home.afterWait").assertDoesNotExist()
        // A closed port here: the thread does not open, and Home says so.
        compose.onNodeWithTag("home.text").performScrollTo().performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("home.questionError").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("home.questionError").assertTextContains(FirstQuestionText.OPEN_FAILED)
        assertTrue(app.router.paths.value.values.flatten().isEmpty())
        // What the wait for the tweets left to say stands above the greeting.
        app.useForTesting(user.copy(startingPoint = org.loore.core.model.StartingPoint("ready", kind = "tweets", profileLater = true)))
        compose.waitForIdle()
        compose.onNodeWithTag("home.afterWait").assertTextContains(PrefillText.PROFILE_LATER)
        // Written: the everyday Home, whose cards open as always.
        app.markHasOwnEntries()
        compose.waitForIdle()
        compose.onNodeWithTag("home.question").assertTextContains("What's on your mind?")
        compose.onNodeWithTag("home.afterWait").assertDoesNotExist()
        compose.onNodeWithTag("home.text").performScrollTo().performClick()
        compose.waitForIdle()
        assertTrue(app.router.paths.value.values.flatten().any { it is AppRoute.TextMode })
    }

    /** With Glean the Reflect card opens the question's thread; the Glean card stays as it is. */
    @Test
    fun forAPersonWhoGleansTheReflectCardOpensTheQuestion() {
        val app = app(base.copy(freePeriod = waiting, hasOwnEntries = false, gleanAvailable = true, gleanEnabled = true))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        compose.onNodeWithTag("home.question").assertTextContains(lead)
        compose.onNodeWithTag("home.reflect").performScrollTo().performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("home.questionError").fetchSemanticsNodes().isNotEmpty() }
        assertTrue(app.router.paths.value.values.flatten().isEmpty())
        compose.onNodeWithTag("home.glean").performScrollTo().performClick()
        compose.waitForIdle()
        assertTrue(app.router.paths.value.values.flatten().any { it == AppRoute.Voice(glean = true) })
    }

    /** Before Home: the question about the tweets with its way out; while Loore looks, the looking line. */
    @Test
    fun theTweetsQuestionComesBeforeHome() {
        val app = app(base.copy(freePeriod = waiting, prefillOffer = PrefillOffer("ask", "tweets")))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { StepBeforeHomeScreen(app) } }
        compose.onNodeWithTag("prefill.heading").assertExists()
        compose.onNodeWithText("WHILE YOU WAIT").assertDoesNotExist()
        compose.onNodeWithTag("prefill.signOut").assertExists()
        // Account opens over it; Back returns.
        compose.onNodeWithTag("prefill.account").performScrollTo().performClick()
        compose.onNodeWithTag("account").assertExists()
        compose.onNodeWithContentDescription("Back").performClick()
        compose.onNodeWithTag("prefill.heading").assertExists()
        app.useForTesting(base.copy(freePeriod = waiting, prefillOffer = PrefillOffer("checking")))
        compose.waitForIdle()
        compose.onNodeWithTag("prefill.looking").assertTextContains(PrefillText.LOOKING)
        // Home comes next, without the empty-account notice over it.
        assertTrue(app.takeHomeAfterStart())
    }

    /**
     * Home, once, for an account with no entries: a dialog (Peter, 17 December
     * 2026: "it should be a modal"), the card's words as its title and text,
     * and "Not now", which closes it.
     */
    @Test
    fun anEmptyAccountMeetsTheNoticeOnHomeOnce() {
        val app = app(base.copy(emptyAccountNotice = true))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        waitForTheNotice()
        compose.onNodeWithText(PrefillText.EMPTY_NOTICE_TITLE).assertExists()
        compose.onNodeWithTag("home.emptyNotice.text").assertTextContains(PrefillText.EMPTY_NOTICE_BODY)
        compose.onNodeWithText(PrefillText.EMPTY_NOTICE_LINK).assertExists()
        compose.onNodeWithText(PrefillText.EMPTY_NOTICE_NOT_NOW).performClick()
        compose.onNodeWithTag("home.emptyNotice").assertDoesNotExist()
        assertTrue(app.router.paths.value.values.flatten().none { it is AppRoute.ImportData })
        assertTrue(org.loore.core.feature.EmptyAccountNotice.seenHere(5, prefs))
    }

    /** The dialog's Import opens More → Import data, and the dialog goes. */
    @Test
    fun theEmptyNoticeImportOpensImport() {
        val app = app(base.copy(emptyAccountNotice = true))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        waitForTheNotice()
        compose.onNodeWithTag("home.emptyNotice.import").performClick()
        assertTrue(app.router.paths.value.values.flatten().any { it is AppRoute.ImportData })
        compose.onNodeWithTag("home.emptyNotice").assertDoesNotExist()
    }

    /** While the Terms are open the dialog waits, and shows once they are accepted. */
    @Test
    fun theEmptyNoticeWaitsForTheTerms() {
        val app = app(base.copy(emptyAccountNotice = true, termsUpToDate = false))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        // Decided while the Terms are open: not shown, and not marked seen.
        compose.waitForIdle()
        Thread.sleep(300)
        compose.waitForIdle()
        compose.onNodeWithTag("home.emptyNotice").assertDoesNotExist()
        assertFalse(org.loore.core.feature.EmptyAccountNotice.seenHere(5, prefs))
        app.useForTesting(base.copy(emptyAccountNotice = true))
        waitForTheNotice()
        compose.waitUntil(5_000) { org.loore.core.feature.EmptyAccountNotice.seenHere(5, prefs) }
    }

    /** Home decides after reading the user again (a closed port here: it keeps the one it had). */
    private fun waitForTheNotice() {
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("home.emptyNotice").fetchSemanticsNodes().isNotEmpty() }
    }

    /**
     * Peter, 15 December 2026: a prepared account whose owner got no letter is
     * told once on Home: the sentence, Account, and "Got it".
     */
    @Test
    fun aPreparedAccountMeetsTheNoticeOnHomeOnce() {
        val notice = PreparedNotice(profile = true, intentions = true)
        val app = app(base.copy(preparedAccountNotice = notice))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        compose.onNodeWithTag("home.preparedNotice.text").assertTextContains(PrefillText.preparedNotice(notice))
        compose.onNodeWithTag("home.emptyNotice").assertDoesNotExist()
        compose.onNodeWithTag("home.preparedNotice.account").performClick()
        assertTrue(app.router.paths.value.values.flatten().any { it is AppRoute.Account })
        compose.onNodeWithText(PrefillText.PREPARED_DISMISS).performClick()
        compose.onNodeWithTag("home.preparedNotice").assertDoesNotExist()
        assertTrue(org.loore.core.feature.PreparedAccountNotice.seenHere(5, prefs))
    }

    /** No notice from the server: nothing on Home. */
    @Test
    fun noPreparedNoticeWithoutTheServersWord() {
        val app = app(base)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { HomeScreen(app) } }
        compose.onNodeWithTag("home.preparedNotice").assertDoesNotExist()
    }
}
