package org.loore.app

import androidx.compose.foundation.layout.Column
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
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
 * looks): Loore's label, the notice before the free days end and the
 * screen after they ended.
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
    }
}
