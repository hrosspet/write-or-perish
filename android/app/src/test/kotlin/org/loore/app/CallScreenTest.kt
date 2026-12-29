package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.call.CallActions
import org.loore.app.feature.call.CallScreen
import org.loore.core.call.CallController
import org.loore.core.call.CallEndReason
import org.loore.core.call.CallOutcome
import org.loore.core.call.CallPicture
import org.loore.core.call.CallPlace
import org.loore.core.call.CallProblem
import org.loore.core.call.CallScreenState
import org.loore.core.call.CallScreenState.Phase
import org.robolectric.annotation.Config

/** The call's screen under Robolectric: each state's words and buttons, and that the buttons stay where they are. */
@RunWith(AndroidJUnit4::class)
@Config(qualifiers = "w411dp-h891dp")
class CallScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private var state by mutableStateOf(CallScreenState())
    private val pressed = mutableListOf<String>()
    private val actions = CallActions(
        start = { pressed += "start" }, mute = { pressed += "mute $it" }, goOn = { pressed += "continue" }, end = { pressed += "end" },
        choose = { pressed += it.name }, openThread = { pressed += "thread $it" }, signIn = { pressed += "sign in" }, accountSettings = { pressed += "account" },
        phoneSettings = { pressed += "settings" }, back = { pressed += "back" },
    )

    private fun show(state: CallScreenState) {
        this.state = state
        compose.setContent { LooreTheme(ThemeChoice.DARK) { CallScreen(this.state, null, "What's on your mind?", actions) } }
    }

    private fun picture(
        now: CallPicture.State = CallPicture.State.LISTENING, muted: Boolean = false, blocked: String? = null,
        words: String? = null, loore: String? = null, note: String? = null,
    ) = CallPicture(now, muted, blocked, words, loore, note, over = null, node = null)

    private fun live(picture: CallPicture, held: String? = null) = CallScreenState(Phase.LIVE, picture, held = held)

    @Test
    fun beforeACallTheQuestionAndTheButton() {
        show(CallScreenState())
        listOf("Speak as you would", "speak over it", "Headphones work best").forEach {
            compose.onNodeWithText(it, substring = true).assertDoesNotExist()
        }
        compose.onNodeWithText("What's on your mind?").assertIsDisplayed()
        compose.onNodeWithTag("nav.back").assertIsDisplayed()
        compose.onNodeWithTag("call.start").assertIsEnabled().performClick()
        assertEquals(listOf("start"), pressed)
        compose.runOnIdle { state = CallScreenState(Phase.STARTING, asksForMicrophone = true) }
        compose.onNodeWithText("Starting. Your phone asks for the microphone.").assertIsDisplayed()
        compose.onNodeWithTag("call.start").assertIsNotEnabled()
    }

    @Test
    fun whyItHasNotStarted() {
        show(CallScreenState(problem = CallProblem(CallController.MICROPHONE_OFF_TEXT, CallProblem.Help.PHONE_SETTINGS)))
        compose.onNodeWithText("The call hasn't started").assertIsDisplayed()
        compose.onNodeWithTag("call.phoneSettings").performClick()
        compose.runOnIdle { state = CallScreenState(problem = CallProblem("AI usage is off.", CallProblem.Help.ACCOUNT_SETTINGS)) }
        compose.onNodeWithTag("call.accountSettings").performClick()
        assertEquals(listOf("settings", "account"), pressed)
        compose.onNodeWithTag("call.start").assertIsEnabled()
    }

    @Test
    fun aCallsWordsAndButtons() {
        show(live(picture()))
        compose.onNodeWithTag("nav.back").assertDoesNotExist()
        compose.onNodeWithText("Listening").assertIsDisplayed()
        compose.onNodeWithText("What's on your mind?").assertIsDisplayed()
        val end = compose.onNodeWithTag("call.end").getUnclippedBoundsInRoot()

        compose.runOnIdle { state = live(picture(words = "I slept badly")) }
        compose.onNodeWithContentDescription("You: I slept badly").assertIsDisplayed()
        compose.onNodeWithText("What's on your mind?").assertDoesNotExist()

        compose.runOnIdle { state = live(picture(CallPicture.State.SPEAKING, loore = "What kept you awake?")) }
        compose.onNodeWithContentDescription("Loore: What kept you awake?").assertIsDisplayed()
        compose.onNodeWithText("Speaking").assertIsDisplayed()

        compose.runOnIdle { state = live(picture(CallPicture.State.RECONNECTING, words = "word ".repeat(400))) }
        compose.onNodeWithText("Reconnecting").assertIsDisplayed()
        assertEquals("the buttons stay in their place", end, compose.onNodeWithTag("call.end").getUnclippedBoundsInRoot())

        // Icons alone: their names are not written out.
        compose.onNodeWithContentDescription("End").assertExists()
        compose.onNodeWithText("End").assertDoesNotExist()
        compose.onNodeWithText("Mute").assertDoesNotExist()
        compose.onNodeWithTag("call.mute").performClick()
        compose.runOnIdle { state = live(picture(CallPicture.State.MUTED, muted = true)) }
        compose.onNodeWithContentDescription("Unmute").performClick()
        compose.onNodeWithTag("call.end").performClick()
        assertEquals(listOf("mute true", "mute false", "end"), pressed)
    }

    @Test
    fun aHeldCallOffersContinue() {
        show(live(picture(), held = CallController.HELD_TEXT))
        compose.onNodeWithText("No microphone").assertIsDisplayed()
        compose.onNodeWithText(CallController.HELD_TEXT).assertIsDisplayed()
        compose.onNodeWithTag("call.mute").assertDoesNotExist()
        compose.onNodeWithTag("call.continue").performClick()
        assertEquals(listOf("continue"), pressed)
    }

    @Test
    fun whereLooresVoiceIsHeard() {
        val buds = CallPlace.headset("Buds", 7)
        show(live(picture()).copy(place = buds, places = listOf(buds, CallPlace.PHONE, CallPlace.SPEAKER)))
        compose.onNodeWithContentDescription("Sound: Buds").performClick()
        compose.onNodeWithTag("call.place.speaker").performClick()
        assertEquals(listOf("Speaker"), pressed)

        // Nothing to choose: a tablet without a headset.
        compose.runOnIdle { state = live(picture()).copy(place = CallPlace.SPEAKER, places = listOf(CallPlace.SPEAKER)) }
        compose.onNodeWithTag("call.place").assertIsNotEnabled()
    }

    @Test
    fun afterACall() {
        show(CallScreenState(Phase.OVER, nodeId = 12, over = CallOutcome(CallEndReason.QUIET, node = 12)))
        compose.onNodeWithText("The call is over").assertIsDisplayed()
        compose.onNodeWithText("The call ended because nobody spoke for three minutes.").assertIsDisplayed()
        compose.onNodeWithText("What you both said is in the thread.").assertIsDisplayed()
        compose.onNodeWithTag("call.openThread").performClick()
        compose.onNodeWithTag("call.startAgain").performClick()
        assertEquals(listOf("thread 12", "start"), pressed)
    }

    @Test
    fun lastWordsThatAreNotSavedStandThere() {
        val over = CallOutcome(CallEndReason.PERSON, unsaved = "and one more thing", trying = true)
        show(CallScreenState(Phase.OVER, over = over))
        compose.onNodeWithText("Your last words are not saved yet. Loore keeps trying while this page is open. To be safe, copy them:").assertIsDisplayed()
        compose.onNodeWithText("and one more thing").assertIsDisplayed()
        compose.onNodeWithTag("call.startAgain").assertDoesNotExist()
        compose.onNodeWithTag("call.copy").performClick()
        compose.onNodeWithText("Copied").assertIsDisplayed()
        compose.runOnIdle { state = state.copy(over = over.copy(trying = false)) }
        compose.onNodeWithText("Your last words could not be saved. To be safe, copy them:").assertIsDisplayed()
        compose.onNodeWithTag("call.startAgain").assertIsDisplayed()
    }

    @Test
    fun aSignInThatEndedWithTheCall() {
        val over = CallOutcome(CallEndReason.REFUSED, message = "You are signed out. Sign in again to call Loore.", node = 12, unsaved = "and then")
        show(CallScreenState(Phase.OVER, nodeId = 12, over = over, isSignedOut = true))
        compose.onNodeWithText("You are signed out. Sign in again to call Loore.").assertIsDisplayed()
        compose.onNodeWithText("and then").assertIsDisplayed()
        compose.onNodeWithTag("call.openThread").assertDoesNotExist()
        compose.onNodeWithTag("call.startAgain").assertDoesNotExist()
        compose.onNodeWithTag("call.signIn").performClick()
        assertEquals(listOf("sign in"), pressed)
    }

    private fun theButtonsAreInReach(height: Float) {
        show(live(picture(words = "word ".repeat(400))))
        for (tag in listOf("call.mute", "call.end", "call.place")) {
            val bounds = compose.onNodeWithTag(tag).assertIsDisplayed().getUnclippedBoundsInRoot()
            assertTrue("$tag ends at ${bounds.bottom}", bounds.bottom <= height.dp)
        }
    }

    @Test
    @Config(qualifiers = "w320dp-h480dp", fontScale = 2f)
    fun theButtonsAreInReachOnASmallPhoneWithTheLargestText() = theButtonsAreInReach(480f)

    @Test
    @Config(qualifiers = "w740dp-h312dp-land", fontScale = 1.3f)
    fun theButtonsAreInReachOnItsSide() = theButtonsAreInReach(312f)
}
