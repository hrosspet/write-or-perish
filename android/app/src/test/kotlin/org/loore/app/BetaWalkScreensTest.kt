package org.loore.app

import androidx.compose.foundation.layout.Column
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.performClick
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
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.feature.thread.focalAuthorName
import org.loore.app.navigation.FreePeriodNoticeBar
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.ReferencesCopy
import org.loore.core.model.CurrentUser
import org.loore.core.model.FreePeriodState
import org.loore.core.model.LogCard
import org.loore.core.model.NodeAuthor
import org.loore.core.model.NodeDetail
import org.loore.core.model.SubscriptionState
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.PrefKey
import java.time.Instant

/**
 * What the Beta walk of 2026-12-12 changed on the web and the iPhone (#897,
 * #899), on Android's screens under Robolectric (structure and texts, not
 * looks): Loore's label, the notice before the free days end, the screen
 * after they ended and the References card for the share sheet.
 */
@RunWith(AndroidJUnit4::class)
class BetaWalkScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val prefs = InMemoryPrefs()

    private fun app(user: CurrentUser): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), prefs, scope).apply {
            useForTesting(user)
        }
    }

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

    private val ends: Instant = Instant.now().plusSeconds(2 * 86_400)

    private fun ending() = CurrentUser(
        id = 5, username = "ana", approved = true, termsUpToDate = true, paymentsEnabled = true,
        subscription = SubscriptionState(state = "set_by_hand", planSetByHand = true),
        freePeriod = FreePeriodState(state = "running", endsAt = ends, endingSoon = true),
    )

    /** From `ending_soon`: the line, its link to Account, and × that keeps it away for this end date. */
    @Test
    fun theNoticeLinksToAccountAndStaysDismissed() {
        val app = app(ending())
        compose.setContent { LooreTheme(ThemeChoice.LIGHT) { Column { FreePeriodNoticeBar(app, null) } } }
        compose.onNodeWithTag("freePeriod.notice").assertIsDisplayed()
        compose.onNodeWithText("Your free period ends on ", substring = true).assertIsDisplayed()
        compose.onNodeWithTag("freePeriod.notice.subscription").assertTextContains("Subscription").performClick()
        assertTrue(AppRoute.Account("subscription") in app.router.paths.value.values.flatten())
        compose.onNodeWithContentDescription("Dismiss").performClick()
        compose.onNodeWithTag("freePeriod.notice").assertDoesNotExist()
        assertEquals(ends.epochSecond.toString(), prefs.string(PrefKey.FREE_PERIOD_NOTICE_DISMISSED))
    }

    @Test
    fun theNoticeIsNotShownOverAConversation() {
        val app = app(ending())
        compose.setContent { LooreTheme(ThemeChoice.DARK) { Column { FreePeriodNoticeBar(app, AppRoute.Thread(7)) } } }
        compose.onNodeWithTag("freePeriod.notice").assertDoesNotExist()
    }

    @Test
    fun aDismissedNoticeStaysAwayAtTheNextLaunch() {
        prefs.setString(PrefKey.FREE_PERIOD_NOTICE_DISMISSED, ends.epochSecond.toString())
        val app = app(ending())
        compose.setContent { LooreTheme(ThemeChoice.DARK) { Column { FreePeriodNoticeBar(app, AppRoute.Log) } } }
        compose.onNodeWithTag("freePeriod.notice").assertDoesNotExist()
    }

    /** After the free days: the web's subscribe page words; no price, no way to buy. */
    @Test
    fun theScreenAfterTheEndSaysTheFreeDaysHaveEnded() {
        val app = app(
            CurrentUser(
                id = 5, username = "ana", approved = true, termsUpToDate = true, paymentsEnabled = true,
                subscription = SubscriptionState(state = "none"), freePeriod = FreePeriodState(state = "ended", endsAt = ends),
            ),
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.gates.NoSubscriptionScreen(app) } }
        compose.onNodeWithText("Your free days have ended").assertIsDisplayed()
        compose.onNodeWithText("Loore opens again as soon as a subscription starts. What you wrote is kept, and you can download it below.")
            .assertExists()
        compose.onNodeWithText("Your account has no active subscription yet.").assertDoesNotExist()
        compose.onNodeWithText("Download your data").assertExists()
        // No letter known (the server is not reached here): no letter sentence.
        compose.onNodeWithTag("noSubscription.letter").assertDoesNotExist()
    }

    /**
     * After the end, a person with a letter reads that the letter and the first reflection
     * stay readable on the web (2026-12-14, as the iPhone's PR 912): a sentence, no button or link.
     */
    @Test
    fun afterTheEndAPersonWithALetterReadsWhereItStaysReadable() {
        val app = app(
            CurrentUser(
                id = 5, username = "ana", approved = true, termsUpToDate = true, paymentsEnabled = true,
                subscription = SubscriptionState(state = "none"),
                freePeriod = FreePeriodState(state = "ended", endsAt = ends, letterPath = "/invitation/abc"),
            ),
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.gates.NoSubscriptionScreen(app) } }
        compose.onNodeWithTag("noSubscription.letter")
            .assertTextEquals("Your letter and your first reflection stay readable on the web, at the link you were sent.")
            .assert(SemanticsMatcher.keyNotDefined(SemanticsActions.OnClick))
        compose.onNodeWithText("Open your letter").assertDoesNotExist()
    }

    /**
     * The waiting list's words (Peter, 2026-12-14; the web's PR 883): its heading and sentence,
     * with an address and without one; the screen's actions stay.
     */
    @Test
    fun theWaitingListWithAnAddressSaysLooreWillWrite() =
        showWaitingList("me@example.com", "Loore is open by invitation for now. We will write to you when a place opens.")

    @Test
    fun theWaitingListWithoutAnAddressSaysToSignInAgainLater() =
        showWaitingList(null, "Loore is open by invitation for now. Sign in again later to see whether a place has opened.")

    private fun showWaitingList(email: String?, body: String) {
        val app = app(CurrentUser(id = 5, username = "ana", approved = false, termsUpToDate = true, email = email))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.gates.WaitlistScreen(app) } }
        compose.onNodeWithTag("waitlist.title").assertTextEquals("You are on the waiting list")
        compose.onNodeWithTag("waitlist.body").assertTextEquals(body)
        compose.onNodeWithText("You're part of this now.").assertDoesNotExist()
        compose.onAllNodesWithText("shouldn't be long", substring = true).assertCountEquals(0)
        // The screen's actions stay.
        compose.onNodeWithText("Read the vision →").assertExists()
        compose.onNodeWithText("Logout").assertExists()
    }

    /** On a phone References explains Loore in the share sheet, not the desktop clipper's install steps (the iPhone's #899). */
    @Test
    fun referencesExplainTheShareSheetInPlaceOfTheClipper() {
        val app = app(CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentEnabled = true))
        // `/references#clipper`: "Save a reference" with its sources open at this card (2026-12-16).
        compose.setContent { LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.references.ReferencesScreen(app, anchor = "clipper") } }
        compose.onNodeWithTag("saveReference").assertExists()
        compose.onNodeWithText(ReferencesCopy.SHARE_SHEET_TITLE).assertExists()
        compose.onNodeWithTag("references.shareSheet").assertTextContains(
            "In Chrome or any app that shares a link, tap Share, then Loore. References opens with “Save a reference” and the " +
                "link filled in; nothing is saved before you press Save. Saved pages are references, not your writing: they " +
                "are searchable and quotable, and never enter your profile.",
        )
        compose.onNodeWithTag("import.clipperCard").assertDoesNotExist()
        compose.onNodeWithTag("import.createToken").assertDoesNotExist()
        compose.onNodeWithText("chrome://extensions", substring = true).assertDoesNotExist()
        // No tokens listed (the server is not reached): no tokens line.
        compose.onNodeWithText(ReferencesCopy.CLIPPER_TOKENS_LABEL).assertDoesNotExist()
        assertFalse(ReferencesCopy.SHARE_SHEET_TEXT.contains("Safari"))
    }

    /**
     * Send in view while typing (#899's defect on Android: the keyboard
     * covered a thread's reply form): the area asked for runs from the text's
     * last two lines to the row with Send, and never starts above the text.
     */
    @Test
    fun theAreaKeptInViewIsTheLastTwoLinesAndTheRowWithSend() {
        val editor = androidx.compose.ui.geometry.Rect(0f, 100f, 900f, 1100f)
        val row = androidx.compose.ui.geometry.Rect(0f, 1130f, 400f, 1250f)
        val area = org.loore.app.feature.write.SendInView.area(editor, row, width = 900f, textPaddingPx = 37f, lineHeightPx = 55f)
        assertEquals(androidx.compose.ui.geometry.Rect(0f, 1100f - 37f - 2 * 55f, 900f, 1250f), area)
        // A text of one line: from the text's top.
        val short = androidx.compose.ui.geometry.Rect(0f, 100f, 900f, 180f)
        assertEquals(100f, org.loore.app.feature.write.SendInView.area(short, row, 900f, 37f, 55f).top)
        assertEquals(2, org.loore.app.feature.write.SendInView.KEPT_LINES)
        // With the margin under the row.
        assertEquals(1258f, org.loore.app.feature.write.SendInView.area(editor, row, 900f, 37f, 55f, marginPx = 8f).bottom)
    }

    /**
     * First letters (#849): before the start, the dialog shows at once; "Not
     * now" leaves the screen with "Start the N days" (which starts them, without
     * the dialog again; Peter, 2026-12-22) and "Open your letter" (the
     * browser). No price.
     */
    @Test
    fun theScreenBeforeTheFreePeriodStartsShowsItsDialogAndTheLetter() {
        val user = CurrentUser(
            id = 5, approved = true, termsUpToDate = true,
            freePeriod = FreePeriodState(state = "not_started", days = 10, letterPath = "/invitation/abc"),
        )
        val app = app(user)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.gates.FreePeriodStartScreen(app) } }
        compose.onNodeWithText("Start your 10 free days").assertExists()
        compose.onNodeWithText("Ends", substring = true).assertExists()
        compose.onNodeWithText("Not now").performClick()
        compose.onNodeWithText("Start your 10 free days").assertDoesNotExist()
        compose.onNodeWithText("Your first reflection continues at the link in your letter.").assertExists()
        compose.onNodeWithTag("freePeriod.openLetter").performClick()
        assertEquals("https://loore.org/invitation/abc", app.router.presentedWeb.value?.url)
        // One press asks the server (a closed port here): the screen says that it failed, with no dialog.
        compose.onNodeWithTag("freePeriod.screenStart").performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("freePeriod.screenError").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("freePeriod.screenError").assertTextContains(org.loore.core.model.FreePeriodText.START_FAILED)
        compose.onNodeWithText("Start your 10 free days").assertDoesNotExist()
        compose.onAllNodesWithText("$", substring = true).assertCountEquals(0)
    }
}
