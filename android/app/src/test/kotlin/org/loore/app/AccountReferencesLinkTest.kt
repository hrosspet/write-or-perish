package org.loore.app

import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performFirstLinkClick
import androidx.compose.ui.test.performScrollTo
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
import org.loore.app.feature.account.AccountScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.AccountModel
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * Account's External references helper: the web's words, and its
 * "References page" opens References with its sources (web
 * `/references#sources`). The app points at a closed port.
 */
@RunWith(AndroidJUnit4::class)
class AccountReferencesLinkTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun theHelpersReferencesPageOpensTheSources() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, externalContentAvailable = true))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { AccountScreen(app, onSwitchEnvironment = null) } }
        compose.onNodeWithTag("account.external_references.helper").performScrollTo()
            .assertTextEquals(AccountModel.Switch.EXTERNAL_REFERENCES.helper!!)
            .performFirstLinkClick()
        compose.waitForIdle()
        assertEquals(AppRoute.References("sources"), app.router.path(AppTab.MORE).last())
    }
}
