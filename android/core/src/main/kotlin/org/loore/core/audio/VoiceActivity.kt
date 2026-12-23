package org.loore.core.audio

/**
 * The conversation's lock-screen state (port of the iPhone's
 * `VoiceActivityAttributes.ContentState` and the Live Activity widget's
 * texts). On Android it is the audio service's notification (design §3.18).
 */
data class VoiceActivityState(
    val phase: Phase,
    /** Elapsed seconds when the clock runs from now (recording) or shows a fixed time (paused, interrupted). */
    val elapsed: Int = 0,
    val clockRunning: Boolean = false,
    /** The Glean button where Record shows, in Glean conversations. */
    val glean: GleanButton? = null,
    /** A gleaning finished (ready phase): "Open Loore to read it". */
    val gleaned: Boolean = false,
    /** The glean was accepted by the server (gleaning phase). */
    val gleanAccepted: Boolean = false,
    /** A change waits for approval: no Record button; the line says so. */
    val approvalWaiting: Boolean = false,
) {
    enum class Phase { READY, STARTING, RECORDING, PAUSED, INTERRUPTED, SENDING, THINKING, REPLYING, FINISHED, GLEANING }

    /** `ready`: Glean can run; `waiting`: dimmed while the reply comes. */
    enum class GleanButton { READY, WAITING }

    enum class Button { PAUSE, RESUME, STOP, RECORD, GLEAN }

    companion object {
        const val APPROVAL_WAITING_LINE = "Approve or reject the change in Loore"

        fun clock(seconds: Int): String = "${seconds / 60}:${"%02d".format(seconds % 60)}"
    }

    val title: String
        get() = when (phase) {
            Phase.READY -> if (gleaned) "Gleaning ready" else "Voice"
            Phase.STARTING -> "Starting…"
            Phase.RECORDING -> "Recording"
            Phase.PAUSED -> "Paused"
            Phase.INTERRUPTED -> "Recording paused"
            Phase.SENDING -> "Sending…"
            Phase.THINKING -> "Thinking…"
            Phase.REPLYING -> "Loore is replying"
            Phase.FINISHED -> "Reply finished"
            Phase.GLEANING -> if (gleanAccepted) "Gleaning" else "Gleaning…"
        }

    /** The second line; null while recording (the running clock stands there). */
    val detail: String?
        get() {
            if (approvalWaiting && phase in setOf(Phase.READY, Phase.REPLYING, Phase.FINISHED)) return APPROVAL_WAITING_LINE
            return when (phase) {
                Phase.RECORDING -> null
                Phase.PAUSED -> clock(elapsed)
                Phase.INTERRUPTED -> "${clock(elapsed)} · a call or another app took the microphone"
                Phase.READY -> if (gleaned) "Open Loore to read it" else "Loore · Voice"
                Phase.GLEANING -> if (gleanAccepted) "Open Loore to read it when it's ready" else "Loore · Glean"
                else -> "Loore · Voice"
            }
        }

    /** Record is offered after the reply and when ready, unless a change waits for approval. */
    val offersRecord: Boolean get() = phase in setOf(Phase.READY, Phase.REPLYING, Phase.FINISHED) && !approvalWaiting

    /** The buttons, as the widget shows them. */
    val buttons: List<Button>
        get() = when (phase) {
            Phase.RECORDING -> listOf(Button.PAUSE, Button.STOP)
            Phase.PAUSED, Phase.INTERRUPTED -> listOf(Button.RESUME, Button.STOP)
            Phase.READY, Phase.REPLYING, Phase.FINISHED -> buildList {
                if (offersRecord) add(Button.RECORD)
                if (glean == GleanButton.READY) add(Button.GLEAN)
            }
            else -> emptyList()
        }

    /** The record button's label: "Record" when ready, else "Record a reply". */
    val recordLabel: String get() = if (phase == Phase.READY) "Record" else "Record a reply"
}
