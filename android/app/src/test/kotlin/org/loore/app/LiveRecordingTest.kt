package org.loore.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.voice.LiveActions
import org.loore.app.feature.voice.LiveRecording
import org.loore.core.call.CallAlone
import org.loore.core.call.CallController
import org.loore.core.call.CallPicture
import org.loore.core.call.CallPlace
import org.loore.core.call.LiveState
import org.loore.core.voice.LiveWord
import org.loore.core.voice.VoiceTurnController.Snapshot
import org.loore.core.voice.VoiceTurnController.State
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowSystemClock
import java.time.Duration

/** The Voice screen of an account that speaks live, while it records: each state's words, and buttons that stay where they are. */
@RunWith(AndroidJUnit4::class)
@Config(qualifiers = "w411dp-h891dp")
class LiveRecordingTest {
    @get:Rule
    val compose = createComposeRule()

    private var turn by mutableStateOf(RECORDING)
    private var live by mutableStateOf(LiveState())
    private val pressed = mutableListOf<String>()
    private val actions = LiveActions(
        stop = { pressed += "stop" }, mute = { pressed += "mute $it" }, goOn = { pressed += "continue" },
        resume = { pressed += "resume" }, choose = { pressed += it.name },
    )

    private fun show(live: LiveState, turn: Snapshot = RECORDING) {
        this.live = live
        this.turn = turn
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { LiveRecording(this.turn, this.live, null, "What's on your mind?", actions) }
        }
        // The second tap of a double tap on Record would be no Stop.
        compose.waitForIdle()
        ShadowSystemClock.advanceBy(Duration.ofSeconds(1))
    }

    private fun change(live: LiveState, turn: Snapshot = RECORDING) = compose.runOnIdle {
        this.live = live
        this.turn = turn
    }

    private fun picture(
        now: CallPicture.State = CallPicture.State.LISTENING, muted: Boolean = false,
        words: String? = null, loore: String? = null, note: String? = null,
    ) = CallPicture(now, muted, blocked = null, words, loore, note, over = null, node = null)

    private fun live(picture: CallPicture = picture(), held: String? = null) =
        LiveState(LiveState.Phase.LIVE, picture, isMuted = picture.muted, held = held)

    /** Without a word about a call, and nothing that has to be learned first. */
    @Test
    fun itStartsAndListens() {
        show(LiveState(LiveState.Phase.STARTING), Snapshot(state = State.STARTING, isLive = true))
        compose.onNodeWithTag("voice.live.state").assertIsDisplayed()
        compose.onNodeWithText("Starting").assertIsDisplayed()
        compose.onNodeWithText("What's on your mind?").assertIsDisplayed()
        val stop = compose.onNodeWithTag("voice.stop").getUnclippedBoundsInRoot()
        change(live())
        compose.onNodeWithText("Listening").assertIsDisplayed()
        compose.onNodeWithText("What's on your mind?").assertIsDisplayed()
        compose.onNodeWithText("call", substring = true, ignoreCase = true).assertDoesNotExist()
        assertEquals("the buttons stay in their place", stop, compose.onNodeWithTag("voice.stop").getUnclippedBoundsInRoot())
    }

    @Test
    fun whatIsSaidAndTheButtons() {
        show(live(picture(words = "I slept badly")))
        val stop = compose.onNodeWithTag("voice.stop").getUnclippedBoundsInRoot()
        compose.onNodeWithContentDescription("You: I slept badly").assertIsDisplayed()
        compose.onNodeWithText("What's on your mind?").assertDoesNotExist()

        change(live(picture(CallPicture.State.THINKING, words = "I slept badly")))
        compose.onNodeWithText("Thinking").assertIsDisplayed()

        change(live(picture(CallPicture.State.SPEAKING, loore = "What kept you awake?")))
        compose.onNodeWithContentDescription("Loore: What kept you awake?").assertIsDisplayed()
        compose.onNodeWithText("Speaking").assertIsDisplayed()

        change(live(picture(CallPicture.State.RECONNECTING, words = "word ".repeat(400))))
        compose.onNodeWithText("Reconnecting").assertIsDisplayed()
        assertEquals("the buttons stay in their place", stop, compose.onNodeWithTag("voice.stop").getUnclippedBoundsInRoot())

        // Icons alone: their names are not written out.
        compose.onNodeWithContentDescription("Stop").assertExists()
        compose.onNodeWithText("Stop").assertDoesNotExist()
        compose.onNodeWithTag("voice.live.mute").performClick()
        change(live(picture(CallPicture.State.MUTED, muted = true)))
        compose.onNodeWithContentDescription("Unmute").performClick()
        compose.onNodeWithTag("voice.stop").performClick()
        assertEquals(listOf("mute true", "mute false", "stop"), pressed)
    }

    @Test
    fun whileItStopsNothingCanBePressed() {
        show(LiveState(LiveState.Phase.STOPPING, picture(CallPicture.State.ENDING)), Snapshot(state = State.STOPPING, isLive = true))
        compose.onNodeWithText("Stopping").assertIsDisplayed()
        compose.onNodeWithTag("voice.live.mute").assertIsNotEnabled()
        compose.onNodeWithTag("voice.stop").performClick()
        assertTrue(pressed.isEmpty())
    }

    /** Stop as Loore began to speak: its answer goes on, nobody listens, and Stop can end it. */
    @Test
    fun theLastAnswerIsSaidToItsEnd() {
        val last = picture(CallPicture.State.SPEAKING, loore = "And then?").copy(isLast = true)
        show(live(last), Snapshot(state = State.STOPPING, isLive = true))
        compose.onNodeWithText("Speaking").assertIsDisplayed()
        compose.onNodeWithContentDescription("Loore: And then?").assertIsDisplayed()
        compose.onNodeWithTag("voice.live.mute").assertIsNotEnabled()
        compose.onNodeWithTag("voice.stop").performClick()
        assertEquals(listOf("stop"), pressed)
    }

    /** Live isn't there: it records, and one quiet sentence says when Loore answers. */
    @Test
    fun theRecordingGoesOnAlone() {
        show(LiveState(), Snapshot(state = State.RECORDING, elapsed = 42.0, alone = CallAlone.REFUSED))
        compose.onNodeWithText("Recording  00:42").assertIsDisplayed()
        compose.onNodeWithText("Loore answers when you press Stop.").assertIsDisplayed()
        compose.onNodeWithTag("voice.live.place").assertDoesNotExist()
        compose.onNodeWithTag("voice.stop").performClick()
        assertEquals(listOf("stop"), pressed)

        // The start got no answer.
        change(LiveState(), Snapshot(state = State.RECORDING, elapsed = 43.0, alone = CallAlone.SLOW))
        compose.onNodeWithText("Recording  00:43").assertIsDisplayed()
        compose.onNodeWithText("The connection is slow. Loore answers after Stop.").assertIsDisplayed()

        // "Just listen": the person asked for it, and nothing has to be explained.
        change(LiveState(), Snapshot(state = State.RECORDING, elapsed = 43.0, alone = CallAlone.UNTIL_STOP))
        compose.onNodeWithText("Listening until you press Stop", substring = true).assertIsDisplayed()
        compose.onNodeWithTag("voice.live.explanation").assertDoesNotExist()
    }

    /** Another app took the microphone of a recording that is alone: a single button, as ever. */
    @Test
    fun aloneAndInterrupted() {
        show(LiveState(), Snapshot(state = State.RECORDING, alone = CallAlone.LOST, isPaused = true, isInterrupted = true))
        compose.onNodeWithText(LiveWord.PAUSED.explanation!!).assertIsDisplayed()
        compose.onNodeWithTag("voice.stop").assertDoesNotExist()
        compose.onNodeWithTag("voice.resume").performClick()
        assertEquals(listOf("resume"), pressed)
    }

    @Test
    fun afterAPhoneCallThePersonContinues() {
        show(live(held = CallController.HELD_TEXT))
        compose.onNodeWithText("No microphone").assertIsDisplayed()
        compose.onNodeWithText(CallController.HELD_TEXT).assertIsDisplayed()
        compose.onNodeWithTag("voice.live.continue").performClick()
        assertEquals(listOf("continue"), pressed)
    }

    @Test
    fun whereLooresVoiceIsHeard() {
        val buds = CallPlace.headset("Buds", 7)
        show(live().copy(place = buds, places = listOf(buds, CallPlace.PHONE, CallPlace.SPEAKER)))
        compose.onNodeWithContentDescription("Sound: Buds").performClick()
        compose.onNodeWithTag("voice.live.place.speaker").performClick()
        assertEquals(listOf("Speaker"), pressed)

        // Nothing to choose: a tablet without a headset.
        change(live().copy(place = CallPlace.SPEAKER, places = listOf(CallPlace.SPEAKER)))
        compose.onNodeWithTag("voice.live.place").assertIsNotEnabled()
    }

    /** Record was double-tapped: the second tap is no Stop. */
    @Test
    fun aDoubleTapOnRecordDoesNotStop() {
        compose.setContent { LooreTheme(ThemeChoice.DARK) { LiveRecording(RECORDING, live(), null, "", actions) } }
        compose.onNodeWithTag("voice.stop").performClick()
        assertTrue(pressed.isEmpty())
        ShadowSystemClock.advanceBy(Duration.ofSeconds(1))
        compose.onNodeWithTag("voice.stop").performClick()
        assertEquals(listOf("stop"), pressed)
    }

    private fun theButtonsAreInReach(height: Float) {
        show(live(picture(words = "word ".repeat(400))))
        for (tag in listOf("voice.live.mute", "voice.stop", "voice.live.place")) {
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

    private companion object {
        val RECORDING = Snapshot(state = State.RECORDING, isLive = true)
    }
}
