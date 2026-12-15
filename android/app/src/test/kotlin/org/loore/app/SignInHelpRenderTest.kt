package org.loore.app

import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.isPopup
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertFalse
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.signin.SignInScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.SignInModel
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/**
 * "Trouble signing in?" (Peter, 2026-12-15) drawn under Robolectric's native
 * graphics, closed and open, dark and light: the screen, and when open the
 * card's popup drawn over it where it sits. With `LOORE_SNAPSHOT_DIR` set the
 * images are written there (for a look; nothing is compared against them).
 * What is on screen before and after the tap: `ScreensTest`.
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(qualifiers = "w411dp-h891dp-xxhdpi")
class SignInHelpRenderTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun theSignInScreenDrawsClosedAndOpenInTheDark() = draw(ThemeChoice.DARK)

    @Test
    fun theSignInScreenDrawsClosedAndOpenInTheLight() = draw(ThemeChoice.LIGHT)

    private fun draw(theme: ThemeChoice) {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        val model = SignInModel(app, scope)
        compose.setContent { LooreTheme(theme) { SignInScreen(model, openRoute = {}) } }
        compose.waitForIdle()

        val screen = compose.onAllNodes(isRoot())[0]
        val closed = screen.captureToImage().asAndroidBitmap()
        compose.onNodeWithTag("signin.help").performScrollTo().performClick()
        compose.waitForIdle()
        val main = compose.onAllNodes(isRoot())[0]
        val popup = compose.onNode(isPopup())
        val card = popup.captureToImage().asAndroidBitmap()
        val at = popup.fetchSemanticsNode().positionOnScreen - main.fetchSemanticsNode().positionOnScreen
        val open = main.captureToImage().asAndroidBitmap().copy(Bitmap.Config.ARGB_8888, true)
        Canvas(open).drawBitmap(card, at.x, at.y, null)
        assertFalse("the open card drew nothing", open.sameAs(closed))

        val name = if (theme == ThemeChoice.DARK) "dark" else "light"
        System.getenv("LOORE_SNAPSHOT_DIR")?.takeIf { it.isNotEmpty() }?.let { dir ->
            write(closed, File(dir, "android-signin-help-closed-$name.png"))
            write(open, File(dir, "android-signin-help-open-$name.png"))
        }
    }

    private fun write(bitmap: Bitmap, file: File) {
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }
}
