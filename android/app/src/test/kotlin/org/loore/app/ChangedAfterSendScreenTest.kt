package org.loore.app

import androidx.compose.foundation.layout.Column
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performFirstLinkClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.text.AnnotatedString
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.write.NodeForm
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodeFormConfig
import org.loore.core.feature.NodeFormModel
import org.loore.core.feature.NodeFormResult
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.shadows.ShadowLooper
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

private const val PLACE = "GET /api/drafts/"

/**
 * What the writing form shows about its drafts and what was sent (#1014, #1024): the box stays open while an answer
 * is on the way, and the lines below it. The client answers itself; nothing here reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class ChangedAfterSendScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private val answers = ConcurrentHashMap(mapOf(PLACE to (404 to """{"error":"No draft found"}""")))

    /** The answer to Send waits for this. */
    private val saved = CountDownLatch(1)
    private val went = CopyOnWriteArrayList<NodeFormResult>()
    private val stayed = CopyOnWriteArrayList<NodeFormResult>()

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val call = chain.request().run { "$method ${url.encodedPath}" }
        if (call == "POST /api/nodes/") saved.await(10, TimeUnit.SECONDS)
        val (code, body) = answers[call] ?: (200 to """{"id":30,"content":""}""")
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(code).message("stand-in")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build()

    private lateinit var app: AppState

    /** Runs [test] on a new entry's form. */
    private fun form(test: () -> Unit) {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, craftMode = true, defaultAIUsage = AIUsage.CHAT))
        val models = SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                Column { NodeForm("test", NodeFormConfig(parentId = null), app, models, onSuccess = { went += it }, onSavedMeanwhile = { stayed += it }) }
            }
        }
        test()
        models.close()
    }

    private fun waitUntil(what: () -> Boolean) = compose.waitUntil(8_000) {
        ShadowLooper.idleMainLooper(100, TimeUnit.MILLISECONDS)
        what()
    }

    private fun isShown(tag: String) = compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty()

    private fun holds(text: String) =
        hasTestTag("nodeForm.text.new") and SemanticsMatcher.expectValue(SemanticsProperties.EditableText, AnnotatedString(text))

    private fun type(text: String) = compose.onNodeWithTag("nodeForm.text.new").performTextReplacement(text)

    @Test
    fun theBoxStaysOpenAfterSendAndSaysWhatBecameOfWhatWasSent() = form {
        type("Good morning.")
        compose.onNodeWithTag("nodeForm.send.new").performSemanticsAction(SemanticsActions.OnClick)
        compose.onNodeWithTag("privacy.select").assertIsNotEnabled()
        type("Good morning. It snows.")
        saved.countDown()
        waitUntil { isShown("nodeForm.savedMeanwhile") }
        compose.onNodeWithTag("nodeForm.savedMeanwhile")
            .assertTextEquals("What you sent is saved as an entry. Send saves this text as a new one.")
        assertEquals(1, compose.onAllNodes(holds("Good morning. It snows.")).fetchSemanticsNodes().size)
        assertEquals(1 to 0, stayed.size to went.size)
        compose.onNodeWithTag("nodeForm.savedMeanwhile").performFirstLinkClick()
        waitUntil { app.router.path(app.router.selectedTab.value).lastOrNull() == AppRoute.Thread(30) }

        compose.onNodeWithTag("nodeForm.send.new").performSemanticsAction(SemanticsActions.OnClick)
        waitUntil { went.size == 1 }
        assertEquals(false, isShown("nodeForm.savedMeanwhile"))
    }

    @Test
    fun aDraftThatCouldNotBeAskedForIsSaidAndComesInLater() {
        answers[PLACE] = 503 to "{}"
        form {
            waitUntil { isShown("nodeForm.notChecked") }
            compose.onNodeWithTag("nodeForm.notChecked").assertTextEquals(NodeFormModel.DRAFT_NOT_CHECKED)
            type("Today.")
            answers[PLACE] = 200 to """{"id":4,"content":"Yesterday.","version":"4-a","updated_at":"2026-12-24T09:00:00Z"}"""
            waitUntil { !isShown("nodeForm.notChecked") }
            compose.onNodeWithContentDescription("Older draft").assertExists()
            compose.onNodeWithText("Yesterday.").assertExists()
            compose.onNodeWithText("Use my edit").assertDoesNotExist()
            compose.onNodeWithText("Discard").performScrollTo().performClick()
            compose.onNodeWithContentDescription("Older draft").assertDoesNotExist()
            assertEquals(1, compose.onAllNodes(holds("Today.")).fetchSemanticsNodes().size)
        }
    }
}
