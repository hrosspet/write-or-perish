package org.loore.app

import android.graphics.Bitmap
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.workspace.ProfileScreen
import org.loore.app.feature.workspace.WorkspaceNav
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/**
 * The Profile page says when an edit waits to be merged into the text it shows
 * (#619): between the meta line and the divider, also over the editor. With
 * `LOORE_SNAPSHOT_DIR` set the page is drawn there (for a look; nothing is
 * compared against the images). Which answers have the line:
 * `ProfileWaitingEditTest` in core.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class ProfileScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private val server = MockWebServer()

    @After
    fun stop() = server.shutdown()

    private fun open(field: String, theme: ThemeChoice = ThemeChoice.DARK) {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = MockResponse().setHeader("Content-Type", "application/json").setBody(
                when (request.requestUrl?.encodedPath) {
                    "/api/dashboard/" ->
                        """{"user":{"id":5,"username":"seowriter","approved":true},"latest_profile":{"id":7,"content":"$TEXT","generated_by":"claude-opus-5.5","source_tokens_used":120000,"created_at":"2026-12-20T09:00:00Z"$field}}"""
                    "/api/profile/versions" -> """{"versions":[{"id":7,"version_number":1}]}"""
                    else -> "{}"
                },
            )
        }
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = server.url("/").toString().trimEnd('/'))
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        val nav = WorkspaceNav(WorkspaceDocument.Profile, emptyList(), onSelect = {}, onEdit = {}, onDelete = {})
        compose.setContent { LooreTheme(theme) { ProfileScreen(app, scope, nav, editRequested = false, onEditTaken = {}, onLink = {}) } }
        compose.waitUntil(10_000) { compose.onAllNodesWithText(TEXT).fetchSemanticsNodes().isNotEmpty() }
    }

    private fun top(tag: String) = compose.onNodeWithTag(tag).fetchSemanticsNode().boundsInRoot.top

    @Test
    fun aWaitingEditIsSaidAboveTheTextAndAboveTheEditor() {
        open(",\"edits_waiting\":true")
        compose.onNodeWithTag(LINE).assertTextEquals("Some of your edits are not in this version yet. The next update adds them.")
        assertTrue("above the text", top(LINE) < compose.onNodeWithText(TEXT).fetchSemanticsNode().boundsInRoot.top)
        draw("dark")
        compose.onNodeWithTag("profile.version").performClick()
        compose.waitForIdle()
        assertTrue("above the editor", top(LINE) < top("profile.editor"))
    }

    @Test
    fun withNothingWaitingThereIsNoLine() {
        open(",\"edits_waiting\":false")
        compose.onNodeWithTag(LINE).assertDoesNotExist()
    }

    @Test
    fun theLineInTheLight() {
        open(",\"edits_waiting\":true", ThemeChoice.LIGHT)
        compose.onNodeWithTag(LINE).assertExists()
        draw("light")
    }

    private fun draw(name: String) {
        val dir = System.getenv("LOORE_SNAPSHOT_DIR")?.takeIf { it.isNotEmpty() } ?: return
        val page = compose.onAllNodes(isRoot())[0].captureToImage().asAndroidBitmap()
        File(dir, "android-profile-waiting-$name.png").outputStream().use { page.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private companion object {
        const val LINE = "profile.editsWaiting"
        const val TEXT = "Works on a field guide to rivers and wants it finished by winter."
    }
}
