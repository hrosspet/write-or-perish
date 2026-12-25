package org.loore.app

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.Density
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
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * A thread's title keeps its one line, and what stands beside it stays on the
 * screen, on a narrow phone in craft mode (where Voice Mode and Auto-generate
 * both stand there), with large text too. Measured with the app's own fonts;
 * the thread comes from inside the client.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ThreadHeaderTest {
    @get:Rule
    val compose = createComposeRule()

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val thread = request.url.encodedPath == "/api/nodes/7"
        val body = if (thread) {
            """{"id":7,"content":"The kitchen is quiet again.","node_type":"user","privacy_level":"private","ai_usage":"chat",
               "user":{"id":5,"username":"ana"},"ancestors":[],"children":[],"created_at":"2026-12-20T09:00:00Z"}"""
        } else {
            "{}"
        }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(if (thread) 200 else 404).message("stand-in")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build()

    /** The header at [fontScale]: the title in one line; Voice Mode and Auto-generate inside the screen's width. Returns the tops of the three. */
    private fun header(fontScale: Float): List<Float> {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, username = "ana", approved = true, termsUpToDate = true, craftMode = true, defaultAIUsage = AIUsage.CHAT))
        }
        val models = SessionModels(app)
        val thread = ThreadModel(7, null, app, null, models.scope)
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, fontScale)) {
                LooreTheme(ThemeChoice.DARK) {
                    ThreadScreen(thread, app, models, ThreadPage(AppTab.LOG, 0), openNode = {}, onLink = {}, severalGleanSources = false)
                }
            }
        }
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("thread.autoGenerate").fetchSemanticsNodes().isNotEmpty() }
        val layouts = mutableListOf<TextLayoutResult>()
        compose.onNodeWithText("Thread").fetchSemanticsNode().config[SemanticsActions.GetTextLayoutResult].action!!(layouts)
        assertEquals("the title's lines", 1, layouts.single().lineCount)
        val title = compose.onNodeWithText("Thread").getUnclippedBoundsInRoot()
        val voice = compose.onNodeWithTag("thread.voiceMode").getUnclippedBoundsInRoot()
        val auto = compose.onNodeWithTag("thread.autoGenerate").getUnclippedBoundsInRoot()
        val width = compose.onRoot().getUnclippedBoundsInRoot().right
        assertTrue("Voice Mode ends at ${voice.right}, the switch at ${auto.right}, the screen at $width", voice.right <= width && auto.right <= width)
        assertTrue("the title ends at ${title.right}, Voice Mode begins at ${voice.left}", title.bottom <= voice.top || title.right <= voice.left)
        models.close()
        return listOf(title, voice, auto).map { (it.top + it.bottom).value / 2 }
    }

    @Test
    @Config(qualifiers = "w411dp-h891dp-xxhdpi")
    fun onAnOrdinaryPhoneAllStandInOneRow() {
        val (title, voice, auto) = header(1f)
        assertEquals(title, voice, 1f)
        assertEquals(title, auto, 1f)
    }

    @Test
    @Config(qualifiers = "w360dp-h640dp-xhdpi")
    fun onANarrowPhoneTheSwitchStandsBelow() {
        val (title, voice, auto) = header(1f)
        assertEquals(title, voice, 1f)
        assertTrue("$auto below $voice", auto > voice + 16)
    }

    @Test
    @Config(qualifiers = "w360dp-h640dp-xhdpi")
    fun withLargeTextEachKeepsItsPlace() {
        val (_, voice, auto) = header(1.5f)
        assertTrue("$auto below $voice", auto > voice + 16)
    }
}
