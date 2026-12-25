package org.loore.app

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeDown
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.account.DeleteAccountSection
import org.loore.app.feature.account.DeleteContentSection
import org.loore.app.state.LocalSessionModels
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.Phase
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.ShadowDialog
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * The deletions' sheets while a request is on its way. The answers come from
 * inside the client, once a test lets them go; nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class DeletionSheetsTest {
    @get:Rule
    val compose = createComposeRule()

    private val asked: MutableList<String> = Collections.synchronizedList(mutableListOf())
    private val answered = CountDownLatch(1)

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val call = "${request.method} ${request.url.encodedPath}"
        asked += call
        val (status, answer) = when (call) {
            ACCOUNT, CONTENT -> {
                answered.await(10, TimeUnit.SECONDS)
                502 to """{"error":"$REFUSAL"}"""
            }
            CONFIRM -> {
                answered.await(10, TimeUnit.SECONDS)
                202 to """{"status":"scheduled","delete_on":"2027-01-24T05:00:00Z","grace_days":30}"""
            }
            "GET /api/account/data" -> 200 to """{"status":null,"grace_days":30}"""
            else -> 200 to "{}"
        }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(status).message("stand-in")
            .header("Content-Type", "application/json").body(answer.toResponseBody("application/json".toMediaType())).build()
    }.build()

    private var models: SessionModels? = null

    @After
    fun close() {
        answered.countDown()
        models?.close()
    }

    private fun show(section: @Composable (AppState) -> Unit): AppState {
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(
            api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(),
            CoroutineScope(SupervisorJob() + Dispatchers.Main),
        ).apply {
            useForTesting(
                CurrentUser.from(
                    LooreJson.parseObject(
                        """{"id":5,"username":"ana","email":"ana@example.test","approved":true,"terms_up_to_date":true,
                           "account_deletion":{"grace_days":30,"username_reserve_days":365,"confirm_by_email":true,"link_expires_in":3600},
                           "data_deletion":{"status":null,"grace_days":30}}""",
                    ),
                ),
            )
        }
        val kept = SessionModels(app).also { models = it }
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalSessionModels provides kept) {
                    Column(Modifier.verticalScroll(rememberScrollState())) { section(app) }
                }
            }
        }
        return app
    }

    /** Waits for [what], letting the app's answers through (they come back on the main thread). */
    private fun waitFor(what: () -> Boolean) = compose.waitUntil(5_000) {
        shadowOf(android.os.Looper.getMainLooper()).idle()
        what()
    }

    private fun shows(tag: String) = compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty()

    @Test
    fun theAccountsSheetStaysUntilItsRequestIsAnswered() {
        show { DeleteAccountSection(it) }
        staysUntilAnswered("deleteAccount", ACCOUNT)
    }

    @Test
    fun theContentsSheetStaysUntilItsRequestIsAnswered() {
        show { DeleteContentSection(it) }
        staysUntilAnswered("deleteContent", CONTENT)
    }

    /** While the request runs neither "Keep …", a swipe down nor Back closes the sheet, and it says that it failed; then it closes. */
    private fun staysUntilAnswered(name: String, request: String) {
        compose.onNodeWithTag("$name.open").performScrollTo().performClick()
        compose.onNodeWithTag("$name.confirmField").performScrollTo().performTextInput("ana")
        compose.onNodeWithTag("$name.confirm").performScrollTo().performClick()
        waitFor { request in asked }
        keep(name).assertIsNotEnabled()
        swipeAway(name)
        back()
        answered.countDown()
        waitFor { shows("$name.error") }
        compose.waitForIdle()
        compose.onNodeWithTag("$name.error").performScrollTo().assertIsDisplayed().assertTextEquals(REFUSAL)
        keep(name).assertIsEnabled()
        swipeAway(name)
        waitFor { !shows("$name.sheet") }
        assertEquals("one request", 1, asked.count { it == request })
    }

    /** "Keep my account" or "Keep my content". */
    private fun keep(name: String) = compose.onNode(hasClickAction() and hasAnyAncestor(hasTestTag("$name.keep")))

    private fun swipeAway(name: String) {
        compose.onNodeWithTag("$name.keep").performScrollTo()
        compose.onNodeWithTag("$name.sheet").performTouchInput { swipeDown(startY = top + 5f) }
        compose.waitForIdle()
    }

    private fun back() {
        compose.runOnUiThread { @Suppress("DEPRECATION") ShadowDialog.getLatestDialog().onBackPressed() }
        compose.waitForIdle()
    }

    /** The emailed link, pasted and confirmed: the account is deleted, and the app says so, also when the sheet was closed at once. */
    @Test
    fun aConfirmationGoesOnWhenItsSheetIsClosed() {
        val app = show { DeleteAccountSection(it) }
        compose.onNodeWithTag("deleteAccount.haveLink").performScrollTo().performClick()
        compose.onNodeWithTag("confirmAccountDeletion.pasteField").performTextInput("https://loore.org/confirm-account-deletion?token=abc")
        compose.onNodeWithTag("confirmAccountDeletion.pasteContinue").performScrollTo().performClick()
        compose.onNodeWithTag("confirmAccountDeletion.confirm").performScrollTo().performClick()
        waitFor { CONFIRM in asked }
        compose.onNode(hasText("Close") and hasClickAction()).performClick()
        waitFor { !shows("confirmAccountDeletion.paste") }
        answered.countDown()
        waitFor { app.phase.value is Phase.AccountDeleted }
    }

    private companion object {
        const val ACCOUNT = "POST /api/account/delete"
        const val CONTENT = "DELETE /api/account/data"
        const val CONFIRM = "POST /api/account/delete/confirm"
        const val REFUSAL = "Not now. Please try again."
    }
}
