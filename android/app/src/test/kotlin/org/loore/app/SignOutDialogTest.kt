package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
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
import org.loore.app.feature.gates.UnreachableScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.RecordingHooks
import org.loore.core.state.SignOutQuestion

/** The sign-out question (#763) on a gate screen: asked when unsent audio would go, and nothing goes on "Stay signed in". */
@RunWith(AndroidJUnit4::class)
class SignOutDialogTest {
    @get:Rule
    val compose = createComposeRule()

    private class Hooks(var holds: Boolean) : RecordingHooks {
        val signedOut = mutableListOf<Int?>()
        override fun signedIn(account: Int) = Unit
        override fun signedOutByPerson(account: Int?) { signedOut += account }
        override fun signedOutBySystem(deleted: DeletedAccount?) = Unit
        override fun holdsUnsentAudio(account: Int?) = holds
    }

    private fun app(hooks: Hooks): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
            .also { it.recordingHooks = hooks }
    }

    @Test
    fun unreachableWithUnsentAudioAsksInTheEveryAccountWordsAndStayKeepsIt() {
        val hooks = Hooks(holds = true)
        val app = app(hooks)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { UnreachableScreen(app, "Loore can't be reached.") } }
        compose.onNodeWithText("Sign out").performClick()
        compose.onNodeWithText(SignOutQuestion.EVERY_ACCOUNT.message!!).assertIsDisplayed()
        compose.onNodeWithText(SignOutQuestion.EVERY_ACCOUNT.confirm).assertIsDisplayed()
        compose.onNodeWithTag("signOutQuestion.cancel").performClick()
        compose.waitForIdle()
        assertTrue("Stay signed in deletes nothing", hooks.signedOut.isEmpty())
    }

    @Test
    fun withoutUnsentAudioSignOutGoesAtOnce() {
        val hooks = Hooks(holds = false)
        val app = app(hooks)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { UnreachableScreen(app, "Loore can't be reached.") } }
        compose.onNodeWithText("Sign out").performClick()
        compose.waitUntil(5_000) { hooks.signedOut.isNotEmpty() }
        assertEquals(listOf<Int?>(null), hooks.signedOut)
    }
}
