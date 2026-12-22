package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.thread.ThreadPage
import org.loore.app.feature.thread.ThreadScreen
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.ThreadModel
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.GleanSourceRow
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.annotation.Config
import java.util.concurrent.CopyOnWriteArrayList

/**
 * Glean's source on a thread (web NodeDetail's `GleanSourceGroup`): the arrow
 * beside the button with more than one source, which starts on the thread's own.
 * The requests are answered in the client itself; nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
@Config(qualifiers = "w360dp-h740dp")
class ThreadGleanSourceTest {
    @get:Rule
    val compose = createComposeRule()

    private val calls = CopyOnWriteArrayList<String>()

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val path = request.url.encodedPath
        val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
        calls += "${request.method} $path $sent".trim()
        val body = when (path) {
            "/api/nodes/10" -> NEWS_REPLY
            "/api/read/sources" -> """{"sources":[{"key":"news","name":"News","waiting":"635 articles, last day"}],"selected":"people"}"""
            else -> null
        }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(if (body == null) 404 else 200).message("stand-in")
            .body((body ?: "{}").toResponseBody("application/json".toMediaType())).build()
    }.build()

    private lateinit var app: AppState
    private lateinit var models: SessionModels

    private fun show(vararg sources: String) {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(
            CurrentUser(
                id = 5, username = "seowriter", approved = true, termsUpToDate = true, defaultAIUsage = AIUsage.CHAT,
                gleanAvailable = true, gleanEnabled = true, gleanSources = sources.map { GleanSourceRow(it) }, gleanSource = "people",
            ),
        )
        models = SessionModels(app)
        val model = ThreadModel(10, null, app, models.prefetch, scope)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                ThreadScreen(model, app, models, ThreadPage(AppTab.REFLECT, 0), {}, {}, severalGleanSources = sources.size > 1)
            }
        }
        until { compose.onAllNodes(hasTestTag("thread.glean")).fetchSemanticsNodes().isNotEmpty() }
    }

    /** Waits for [met], letting the main thread take the answers in meanwhile. */
    private fun until(met: () -> Boolean) = compose.waitUntil(5_000) {
        compose.waitForIdle()
        met()
    }

    @After
    fun close() = models.close()

    @Test
    fun aGleaningsThreadStartsOnItsOwnSourceAndTheListChangesIt() {
        show("people", "news", "world_risks")
        val glean = compose.onNodeWithTag("thread.glean")
        glean.assertTextEquals("Glean: News")
        until { app.gleanWaiting.value != null }
        compose.onNodeWithContentDescription("Glean source: News").performClick()
        compose.onNodeWithTag("gleanSource.news").assertIsSelected()
        compose.onNodeWithText("635 articles, last day", useUnmergedTree = true).assertIsDisplayed()
        // People is the person's own source already: only this thread's button changes.
        compose.onNodeWithTag("gleanSource.people").performClick()
        compose.waitForIdle()
        glean.assertTextEquals("Glean: People")
        compose.onNodeWithTag("gleanSource.people").assertDoesNotExist()
        compose.onNodeWithTag("thread.gleanSource").performClick()
        compose.onNodeWithTag("gleanSource.world_risks").performClick()
        compose.waitForIdle()
        glean.assertTextEquals("Glean: World risks")
        assertEquals("remembered for the person", "world_risks", app.user.value?.gleanSource)
        until { calls.any { it == """PUT /api/dashboard/user {"glean_source":"world_risks"}""" } }
        assertTrue("choosing starts no glean", calls.none { it.startsWith("POST /api/read") })
        // On a narrow phone the button and its model picker still fit the row.
        assertTrue(compose.onNodeWithTag("thread.modelPicker").getUnclippedBoundsInRoot().right <= 360.dp)

        glean.performClick()
        until { calls.any { it.startsWith("POST /api/read") } }
        assertTrue(calls.any { it.startsWith("POST /api/read/world-risks/from-node/10") })
    }

    @Test
    fun withOneSourceTheButtonHasNoArrow() {
        show("news")
        compose.onNodeWithTag("thread.glean").assertTextEquals("Glean")
        compose.onNodeWithTag("thread.gleanSource").assertDoesNotExist()
        assertFalse(calls.any { it.startsWith("GET /api/read/sources") })
    }

    companion object {
        /** A finished News gleaning. */
        const val NEWS_REPLY = """{"id":10,"content":"Two articles.","node_type":"llm","llm_model":"m","llm_task_status":"completed",
            "user":{"id":99,"username":"m"},"parent_user_id":5,"privacy_level":"private","ai_usage":"chat","read_reply":true,
            "glean_thread":true,"glean_source":"news","child_count":0,"children":[],
            "ancestors":[{"id":9,"content":"I keep going back and forth on the battery idea.","node_type":"user","user_id":5,"username":"seowriter"}]}"""
    }
}
