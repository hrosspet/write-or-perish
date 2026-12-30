package org.loore.core.voice

import org.loore.core.call.CallAlone
import org.loore.core.call.CallPicture
import org.loore.core.call.CallRules
import org.loore.core.call.LiveState

/**
 * What happens while an account with the live conversation records, in a word: on the
 * screen and in the notification (the web's `call/CallScreen.js`). [explanation]: the
 * sentence with it.
 */
enum class LiveWord(val text: String, val explanation: String? = null) {
    STARTING("Starting"),
    LISTENING("Listening"),
    THINKING("Thinking"),
    SPEAKING("Speaking"),
    MUTED("Muted"),
    RECONNECTING(
        "Reconnecting",
        "The connection is gone for the moment. Go on speaking: Loore keeps what you say and answers when it is back.",
    ),
    NO_MICROPHONE(
        "No microphone",
        "Loore can't hear you: the microphone was disconnected, or another app is using it. " +
            "The conversation goes on when it is back.",
    ),
    STOPPING("Stopping"),

    /** They asked Loore only to listen. */
    UNTIL_STOP("Listening until you press Stop"),
    RECORDING("Recording", "Loore answers when you press Stop."),

    /** The start got no answer. */
    SLOW("Recording", CallRules.SLOW_START_TEXT),
    PAUSED("Paused", "Recording paused: another app took the microphone. Everything up to then is saved.");

    /** Not that Loore thinks or speaks: TalkBack would say it over Loore's voice, in every turn. */
    val isSaidAloud: Boolean get() = this != THINKING && this != SPEAKING

    companion object {
        fun of(turn: VoiceTurnController.Snapshot, live: LiveState): LiveWord {
            val picture = live.picture
            return when {
                // Stop was pressed as Loore began to speak: this answer is said to its end.
                !live.isLast && (turn.isStopping || live.phase == LiveState.Phase.STOPPING) -> STOPPING
                live.isOn && live.held != null -> NO_MICROPHONE
                live.phase == LiveState.Phase.LIVE -> of(picture?.state)
                // Muted while it only starts: the microphone is off already.
                live.phase == LiveState.Phase.STARTING || turn.state == VoiceTurnController.State.STARTING ->
                    if (live.isMuted) MUTED else STARTING
                turn.isInterrupted -> PAUSED
                live.isMuted || turn.isPaused -> MUTED
                turn.alone == CallAlone.UNTIL_STOP -> UNTIL_STOP
                turn.alone == CallAlone.SLOW -> SLOW
                else -> RECORDING
            }
        }

        private fun of(state: CallPicture.State?): LiveWord = when (state) {
            null, CallPicture.State.LISTENING -> LISTENING
            CallPicture.State.THINKING -> THINKING
            CallPicture.State.SPEAKING -> SPEAKING
            CallPicture.State.MUTED -> MUTED
            CallPicture.State.RECONNECTING -> RECONNECTING
            CallPicture.State.NO_MICROPHONE -> NO_MICROPHONE
            CallPicture.State.ENDING, CallPicture.State.ENDED -> STOPPING
        }
    }
}
