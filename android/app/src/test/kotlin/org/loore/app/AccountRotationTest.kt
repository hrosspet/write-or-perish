package org.loore.app

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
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
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.account.DeleteContentSection
import org.loore.app.state.LocalSessionModels
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.DataDeletionStatus
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Review of PR 876 (13 December): "Delete all my content" sent and the
 * screen made again (a rotation) before the answer: the request goes on in
 * the session's scope, its answer applies, and the sheet closes instead of
 * staying on "Deleting…". The answers come from inside the client; the
 * deletion route reaches no server.
 */
@RunWith(AndroidJUnit4::class)
class AccountRotationTest {
    @get:Rule
    val compose = createComposeRule()

    private val arrived = CountDownLatch(1)
    private val released = CountDownLatch(1)
    private val deletes: MutableList<String> = Collections.synchronizedList(mutableListOf())

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        if (request.method == "DELETE" && request.url.encodedPath == "/api/account/data") {
            deletes += request.url.encodedPath
            arrived.countDown()
        }
        // The screen made again asks for the state once more: asked after the deletion, it is answered after it
        // and as the server would then. An answer from before it, taken late, put the old state back here.
        val body = if (arrived.count == 0L) {
            released.await(10, TimeUnit.SECONDS)
            """{"status":"scheduled","purge_at":"2999-01-12T10:00:00Z","restorable":true,"grace_days":30}"""
        } else {
            """{"status":null,"grace_days":30}"""
        }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("stand-in")
            .header("Content-Type", "application/json")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build()

    @After
    fun release() = released.countDown()

    @Test
    fun aDeletionSentBeforeARotationAppliesAndClosesTheSheet() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(
                CurrentUser.from(
                    LooreJson.parseObject("""{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"data_deletion":{"status":null,"grace_days":30}}"""),
                ),
            )
        }
        val models = SessionModels(app)
        val restore = StateRestorationTester(compose)
        restore.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalSessionModels provides models) { DeleteContentSection(app) }
            }
        }
        compose.onNodeWithTag("deleteContent.open").performClick()
        compose.onNodeWithTag("deleteContent.confirmField").performTextInput("seowriter")
        compose.onNodeWithTag("deleteContent.confirmField").assertTextContains("seowriter")
        compose.onNode(hasText("Delete all my content") and hasClickAction()).assertIsEnabled().performClick()
        compose.mainClock.advanceTimeBy(100)
        val model = models.keep<org.loore.core.feature.DeleteContentModel>("deleteContent") { error("made by the section") }
        compose.waitUntil(5_000) { arrived.count == 0L || model.state.value.error != null }
        assertEquals(null, model.state.value.error)
        compose.onNodeWithText("Deleting…").assertExists()

        restore.emulateSavedInstanceStateRestore()
        released.countDown()
        // The answer comes back on the main thread: let its looper run while waiting.
        compose.waitUntil(5_000) {
            org.robolectric.shadows.ShadowLooper.idleMainLooper()
            !model.state.value.busy
        }
        assertEquals("busy=${model.state.value.busy} error=${model.state.value.error} user=${app.user.value?.dataDeletion}", "scheduled",
            DataDeletionStatus.from(app.user.value?.dataDeletion)?.status)
        compose.waitUntil(5_000) {
            org.robolectric.shadows.ShadowLooper.idleMainLooper()
            compose.onAllNodesWithTag("deleteContent.sheet").fetchSemanticsNodes().isEmpty()
        }
        compose.onNodeWithTag("deleteContent.restore").assertExists()
        assertEquals("one request", 1, deletes.size)
        assertTrue(compose.onAllNodesWithTag("deleteContent.confirmField").fetchSemanticsNodes().isEmpty())
        models.close()
    }

    /** Review of PR 876: after "Not now", a rotation keeps the start dialog closed (the model is kept for the session). */
    @Test
    fun notNowOnTheFreePeriodScreenSurvivesARotation() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(
                CurrentUser.from(
                    LooreJson.parseObject("""{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"free_period":{"state":"not_started","days":10}}"""),
                ),
            )
        }
        val models = SessionModels(app)
        val restore = StateRestorationTester(compose)
        restore.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalSessionModels provides models) { org.loore.app.feature.gates.FreePeriodStartScreen(app) }
            }
        }
        compose.onNodeWithText("Start your 10 free days").assertExists()
        compose.onNodeWithText("Not now").performClick()
        compose.onNodeWithText("Start your 10 free days").assertDoesNotExist()
        restore.emulateSavedInstanceStateRestore()
        compose.onNodeWithText("Start your 10 free days").assertDoesNotExist()
        compose.onNodeWithTag("freePeriod.screenStart").assertExists()
        models.close()
    }
}
