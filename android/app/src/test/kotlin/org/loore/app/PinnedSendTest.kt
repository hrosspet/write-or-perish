package org.loore.app

import android.content.Context
import android.view.View
import android.view.accessibility.AccessibilityManager
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.requestFocus
import androidx.compose.ui.unit.dp
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.write.NodeForm
import org.loore.app.feature.write.PinnedFormActions
import org.loore.app.feature.write.PinnedFormActionsHost
import org.loore.app.feature.write.SendInView
import org.loore.app.state.SessionModels
import org.loore.core.audio.DictationController
import org.loore.core.audio.DictationPlatform
import org.loore.core.audio.RecordedChunk
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodeFormConfig
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.voice.LocalNotice
import org.loore.core.voice.VoiceRecording
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/**
 * Send stays reachable while typing in a long entry (the iPhone's
 * `PinnedFormActions`, PR 899): the row with Send is pinned above the
 * keyboard while the text has focus and the keyboard is open, unless the
 * form fits above the keyboard or TalkBack runs; it goes back into the form
 * when the keyboard closes or the text loses focus. The keyboard here is
 * window insets given to the screen by hand. Nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
@Config(qualifiers = "w411dp-h891dp")
class PinnedSendTest {
    @get:Rule
    val compose = createComposeRule()

    private lateinit var view: View

    /** No device: nothing here records. */
    private object NoDevice : DictationPlatform {
        override val deviceKey = "KEY"
        override val usesDebugAudioFile = false
        override val voiceActive = false
        override fun makeRecorder(observer: (RecordedChunk) -> Unit): VoiceRecording = error("no recording in these tests")
        override fun activateRecording() = Unit
        override fun reactivateRecording() = Unit
        override fun deactivateRecording() = Unit
        override fun playErrorSound() = Unit
        override fun playInterruptionAlert() = Unit
        override fun playLongRecordingWarning() = Unit
        override fun postNotice(notice: LocalNotice) = Unit
        override fun withdrawNotice(notice: LocalNotice) = Unit
        override fun dictationRecording(dictation: DictationController) = Unit
        override fun dictationStopped(dictation: DictationController) = Unit
        override fun dictationInProgress(dictation: DictationController, inProgress: Boolean) = Unit
    }

    private fun app(): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, craftMode = false, defaultAIUsage = AIUsage.CHAT))
        }
    }

    /** Write New Entry's form without craft mode in a screen that offers the pinned row (as Text mode). */
    private fun show(app: AppState, models: SessionModels) {
        compose.setContent {
            view = LocalView.current
            LooreTheme(ThemeChoice.DARK) {
                val host = remember { PinnedFormActions() }
                PinnedFormActionsHost(host, Modifier.fillMaxSize(), background = Color.Black, rowPadding = PaddingValues(horizontal = 20.dp)) {
                    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                        Box(Modifier.size(40.dp).focusable().testTag("elsewhere"))
                        NodeForm("pinned", NodeFormConfig(hidePowerFeatures = true), app, models, onSuccess = {})
                    }
                }
            }
        }
    }

    /** The keyboard, [heightDp] high (0: closed), as the system gives it to the screen. */
    private fun keyboard(heightDp: Int) {
        compose.runOnIdle {
            val px = (heightDp * view.resources.displayMetrics.density).toInt()
            val insets = WindowInsetsCompat.Builder()
                .setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, px))
                .setVisible(WindowInsetsCompat.Type.ime(), px > 0)
                .build()
            ViewCompat.dispatchApplyWindowInsets(view, insets)
        }
        compose.waitForIdle()
    }

    private val sendPinned = hasTestTag("nodeForm.send.new") and hasAnyAncestor(hasTestTag("nodeForm.pinnedActions"))

    private val sendInForm = hasTestTag("nodeForm.send.new") and !hasAnyAncestor(hasTestTag("nodeForm.pinnedActions"))

    private fun accessibility() =
        shadowOf(ApplicationProvider.getApplicationContext<Context>().getSystemService(AccessibilityManager::class.java))

    @After
    fun touchExplorationOff() {
        accessibility().setTouchExplorationEnabled(false)
    }

    @Test
    fun aLongEntryPinsTheRowAboveTheKeyboardUntilItClosesOrTheTextLosesFocus() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        show(app, models)
        val text = compose.onNodeWithTag("nodeForm.text.new")
        text.requestFocus()
        keyboard(500)
        // A short entry: the whole form fits above the keyboard, so the row stays in it.
        text.performTextReplacement("One line.")
        compose.onNode(sendInForm).assertExists()
        compose.onNodeWithTag("nodeForm.pinnedActions").assertDoesNotExist()

        // A long one: the row with Send, Discard draft and Record is pinned above the keyboard.
        text.performTextReplacement((1..40).joinToString("\n") { "Line $it of a long entry." })
        compose.onNode(sendPinned).assertExists()
        compose.onNode(sendInForm).assertDoesNotExist()
        compose.onNode(hasTestTag("nodeForm.record") and hasAnyAncestor(hasTestTag("nodeForm.pinnedActions"))).assertExists()

        // The keyboard closes: back in the form.
        keyboard(0)
        compose.onNodeWithTag("nodeForm.pinnedActions").assertDoesNotExist()
        compose.onNode(sendInForm).assertExists()

        // Open again: pinned; the text loses focus: back in the form.
        keyboard(500)
        compose.onNode(sendPinned).assertExists()
        // (Another field takes it: under Robolectric a cleared focus comes back to the only field.)
        compose.onNodeWithTag("elsewhere").requestFocus()
        compose.onNodeWithTag("nodeForm.pinnedActions").assertDoesNotExist()
        compose.onNode(sendInForm).assertExists()
        models.close()
    }

    /** As the iPhone does not pin under VoiceOver: the row would move in TalkBack's reading order. */
    @Test
    fun withTalkBackTheRowStaysInTheForm() {
        accessibility().setTouchExplorationEnabled(true)
        val app = app()
        val models = SessionModels(app) { NoDevice }
        show(app, models)
        val text = compose.onNodeWithTag("nodeForm.text.new")
        text.requestFocus()
        keyboard(500)
        text.performTextReplacement((1..40).joinToString("\n") { "Line $it of a long entry." })
        compose.onNodeWithTag("nodeForm.pinnedActions").assertDoesNotExist()
        compose.onNode(sendInForm).assertExists()

        // TalkBack stops while the form is shown: the row is pinned.
        accessibility().setTouchExplorationEnabled(false)
        compose.waitForIdle()
        compose.onNode(sendPinned).assertExists()
        models.close()
    }

    /** The decision, guard by guard (sizes in px). */
    @Test
    fun theRowIsPinnedOnlyWhenTheFormIsTooTallAndThereIsRoomForTwoLines() {
        fun pinned(
            focused: Boolean = true,
            keyboardOpen: Boolean = true,
            touchExploration: Boolean = false,
            space: Float = 400f,
            formHeight: Float = 600f,
            blockHeight: Float = 56f,
            lineHeight: Float = 25f,
        ) = SendInView.pinned(
            focused, keyboardOpen, touchExploration, space, formHeight, blockHeight, lineHeight,
            marginPx = 8f, barExtraPx = 9f, textPaddingPx = 14f,
        )
        assertTrue(pinned())
        assertFalse("the text without focus", pinned(focused = false))
        assertFalse("the keyboard closed", pinned(keyboardOpen = false))
        assertFalse("TalkBack", pinned(touchExploration = true))
        // The whole form fits above the keyboard with 8 px above and under it: the row is in view with it.
        assertFalse(pinned(formHeight = 384f))
        assertTrue(pinned(formHeight = 385f))
        // Pinned, the row must leave two lines of the text: 400 - (56 + 9) - 16 - 28 = 291 px of room.
        assertTrue(pinned(lineHeight = 145.5f))
        assertFalse(pinned(lineHeight = 146f))
        assertFalse("before the sizes are measured", pinned(space = 0f))
        assertFalse(pinned(blockHeight = 0f))
        assertFalse(pinned(lineHeight = 0f))
        assertEquals(2, SendInView.KEPT_LINES)
    }

    /** What the form asks its container to show (form coordinates; the text from 0 to 500 px). */
    @Test
    fun whatIsKeptInViewNeverMovesTheCaretsLineOut() {
        val editor = Rect(0f, 0f, 900f, 500f)
        val row = Rect(0f, 560f, 400f, 616f)
        val caret = Rect(0f, 214f, 900f, 239f)
        fun keep(pinned: Boolean, fits: Boolean, caretAtEnd: Boolean, caretLine: Rect? = caret, viewport: Float = 400f) =
            SendInView.keepInView(
                pinned, fits, caretAtEnd, editor, if (pinned) null else row, formHeight = 616f, width = 900f,
                caret = caretLine, viewport = viewport, textPaddingPx = 14f, lineHeightPx = 25f, marginPx = 8f,
            )
        // The form fits: all of it, the row with it, wherever the caret is.
        assertEquals(Rect(0f, -8f, 900f, 624f), keep(pinned = false, fits = true, caretAtEnd = false))
        // In the form, too tall: the last two lines and the row with the caret at the end; else nothing.
        assertEquals(Rect(0f, 500f - 14f - 50f, 900f, 624f), keep(pinned = false, fits = false, caretAtEnd = true))
        assertNull(keep(pinned = false, fits = false, caretAtEnd = false))
        // Pinned: the last two lines with the caret at the end; else the caret's line.
        assertEquals(Rect(0f, 436f, 900f, 508f), keep(pinned = true, fits = false, caretAtEnd = true))
        assertEquals(Rect(0f, 206f, 900f, 247f), keep(pinned = true, fits = false, caretAtEnd = false))
        // The text scrolls inside itself: the whole text when it fits in the visible part, else nothing.
        assertNull(keep(pinned = true, fits = false, caretAtEnd = false, caretLine = null))
        assertEquals(Rect(0f, -8f, 900f, 508f), keep(pinned = true, fits = false, caretAtEnd = false, caretLine = null, viewport = 520f))
    }
}
