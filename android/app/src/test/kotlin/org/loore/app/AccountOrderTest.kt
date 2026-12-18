package org.loore.app

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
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
import org.loore.app.feature.account.AccountScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.PrefillText
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrefillConsent
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * The order of Account's settings (web `AccountPage.order.test.js`, the iPhone's
 * `AccountOrderTests`). Peter, 2026-12-15: "Privacy and AI usage settings should
 * be together. There is now Glean settings in between": Default AI usage right
 * under Default privacy, Glean right after it; the other rows keep their order.
 * The app points at a closed port.
 */
@RunWith(AndroidJUnit4::class)
class AccountOrderTest {
    @get:Rule
    val compose = createComposeRule()

    private fun show(user: CurrentUser) {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(user)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { AccountScreen(app, onSwitchEnvironment = null) } }
        compose.waitForIdle()
    }

    /** Where a row's label stands on the laid-out page (the column scrolls; every row is laid out). */
    private fun top(label: String): Float =
        compose.onAllNodesWithText(label)[0].fetchSemanticsNode().positionInRoot.y

    private val everything = CurrentUser(
        id = 5, approved = true, termsUpToDate = true, gleanAvailable = true, externalContentAvailable = true,
        shareV1Available = true, twitterLogin = true, prefillConsent = PrefillConsent.YES,
    )

    @Test
    fun privacyAndAIUsageStandTogetherWithGleanAfterThem() {
        show(everything)
        val order = listOf(
            "Background tasks", "Default privacy", "Default AI usage", "Glean", "External references",
            "Public sharing", PrefillText.ACCOUNT_LABEL, "Craft mode", "AI Preferences",
        )
        val tops = order.map(::top)
        order.zipWithNext().zip(tops.zipWithNext()).forEach { (names, ys) ->
            assertTrue("${names.first} (${ys.first}) above ${names.second} (${ys.second})", ys.first < ys.second)
        }
    }

    @Test
    fun withoutGleanAndTheSwitchesTheOthersKeepTheirOrder() {
        show(CurrentUser(id = 5, approved = true, termsUpToDate = true))
        val order = listOf("Background tasks", "Default privacy", "Default AI usage", "Craft mode", "AI Preferences")
        val tops = order.map(::top)
        assertEquals(tops.sorted(), tops)
        assertEquals(0, compose.onAllNodesWithText("Glean").fetchSemanticsNodes().size)
    }
}
