package org.loore.app

import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextReplacement
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.log.LogScreen
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * Write New Entry reads the account's defaults again when it opens (A.254):
 * what another device set shows in it, and a form that holds text keeps what
 * is stricter, with its selectors shown. The client answers itself; nothing
 * reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class AccountDefaultsScreenTest {
    @get:Rule
    val compose = createComposeRule()

    /** The account's two defaults as the server has them. */
    @Volatile private var account = "private" to "none"

    @Volatile private var now = 1_000_000L

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private fun app(craftMode: Boolean): AppState {
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val whoAmI = chain.request().url.encodedPath == "/api/dashboard/"
            val user = """{"user":{"id":5,"default_privacy_level":"${account.first}","default_ai_usage":"${account.second}"}}"""
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(if (whoAmI) 200 else 404).message("stand-in")
                .body((if (whoAmI) user else "{}").toResponseBody("application/json".toMediaType())).build()
        }.build()
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val auth = AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION))
        return AppState(api, auth, InMemoryPrefs(), scope, clock = { now }).apply {
            useForTesting(
                CurrentUser(
                    id = 5, approved = true, termsUpToDate = true, craftMode = craftMode,
                    defaultAIUsage = AIUsage.CHAT, defaultPrivacyLevel = PrivacyLevel.PUBLIC,
                ),
            )
        }
    }

    private fun log(app: AppState, test: () -> Unit) {
        val models = SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { LogScreen(app, models.log, models, onOpenNode = {}) }
        }
        compose.onNodeWithTag("log.write").performClick()
        test()
        models.close()
    }

    private fun waitFor(tag: String, text: String) {
        compose.waitUntil(5_000) {
            compose.onAllNodes(hasTestTag(tag) and hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()
        }
    }

    @Test
    fun aNewEntryShowsWhatAnotherDeviceSet() = log(app(craftMode = true)) {
        waitFor("privacy.select", "Private")
        waitFor("aiUsage.select", "None")
    }

    @Test
    fun aFormWithTextKeepsTheStricterOnesAndShowsThem() {
        val app = app(craftMode = false)
        log(app) {
            compose.waitUntil(5_000) {
                compose.waitForIdle() // the answer is taken on the main thread
                app.user.value?.defaultPrivacyLevel == PrivacyLevel.PRIVATE
            }
            compose.onNodeWithTag("privacy.select").assertDoesNotExist()
            compose.onNodeWithTag("nodeForm.text.new").performTextReplacement("The river was high.")
            account = "public" to "chat"
            now += 31_000
            scope.launch { app.refreshOnReturn() }
            waitFor("privacy.select", "Private")
            compose.onNodeWithTag("aiUsage.select").assertTextContains("None", substring = true)
            compose.onNodeWithTag("nodeForm.text.new").assertTextEquals("The river was high.")
        }
    }
}
