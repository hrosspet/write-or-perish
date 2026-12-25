package org.loore.core.audio

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.ChosenSettings
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.RecordingHooks
import org.loore.core.voice.InterruptedDraft
import org.loore.core.voice.StreamingSessionStatus
import org.loore.core.voice.StreamingStatus

/**
 * How a recording that waits for the person is offered, in the web's words
 * (`RecoveryBanner`): one that was left behind, one that Loore made for audio
 * that came after its recording had ended ([InterruptedDraft.note]), or one
 * another tab or device still holds (A.247).
 */
data class RecordingOffer(val title: String, val note: String?, val goOn: String, val dismiss: String) {
    companion object {
        /** [inForm]: a writing form offers it, which wants its text. Voice goes on recording it. */
        fun of(recording: InterruptedDraft, inForm: Boolean = false): RecordingOffer {
            fun note(vararg more: String?) = listOfNotNull(recording.note, *more).joinToString(" ").ifEmpty { null }
            return if (recording.liveElsewhere) {
                RecordingOffer(
                    title = "You have a recording open in another tab or on another device.",
                    note = note(
                        "Continue it here, and it stops there.",
                        "The recording is turned into text in this box.".takeIf { inForm },
                    ),
                    goOn = "Continue here",
                    dismiss = "Leave it there",
                )
            } else {
                RecordingOffer(
                    title = "Unfinished ${recording.label ?: "Voice"} recording",
                    note = note("Recover turns the recording into text in this box.".takeIf { inForm }),
                    goOn = if (inForm) "Recover" else "Continue recording",
                    dismiss = "Discard",
                )
            }
        }
    }
}

/**
 * What Voice and the writing form do with a recording they offer (port of
 * `LeftRecording.swift`, the web's `leftRecording.js`, A.247).
 */
class LeftRecording(
    private val api: ApiClient,
    /** This phone's upload queue, and the key it records with; null in tests and previews. */
    private val hooks: RecordingHooks?,
    /** Between two looks at the recording. */
    private val lookAgainAfterMs: Long = 3_000,
    private val now: () -> Long = System::currentTimeMillis,
) {
    /** What became of a recording a form asked for its text. */
    sealed interface Outcome {
        /** The form has it: its text (empty: no words were heard), and what it has now (null: a server from before). */
        data class Text(val text: String, val settings: ChosenSettings?) : Outcome

        /** Not now: it stays on offer. */
        data class Stays(val problem: String) : Outcome

        /** The form does not get it. */
        data class NotHere(val problem: String) : Outcome
    }

    /** Discards the recording, with what this phone still holds of it. Returns null once it is gone, else why it is still there. */
    suspend fun discard(sessionId: String): String? {
        try {
            api.send(ApiRequest("DELETE", ApiPath.streamingDiscard(sessionId), query = device))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if ((e as? ApiError)?.isNotFound != true) return words(e) ?: DISCARD_FAILED
        }
        hooks?.forget(sessionId)
        return null
    }

    /**
     * The text of a recording for the form that takes it over, which ends it.
     * [accepted]: the recording is this form's now, and its text on the way;
     * [onText]: the text so far. A form that goes away cancels it, and the
     * recording is offered again.
     */
    suspend fun text(recording: InterruptedDraft, accepted: suspend () -> Unit, onText: (String) -> Unit): Outcome {
        val sessionId = recording.sessionId
        // What this phone still has of it belongs to its text.
        if (hooks?.sendRest(sessionId) == false) return Outcome.Stays(TEXT_FAILED)
        try {
            if (recording.liveElsewhere) takeFromElsewhere(sessionId)
            api.send(ApiRequest.json("POST", ApiPath.streamingTranscribeRemaining(sessionId), null))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val refusal = e as? ApiError
            val why = NOT_FOR_THE_FORM[refusal?.code] ?: ENDED.takeIf { refusal?.isNotFound == true }
            return if (why != null) Outcome.NotHere(why) else Outcome.Stays(words(e) ?: TEXT_FAILED)
        }
        accepted()
        var seen: List<Int>? = null
        var newAt = now()
        while (true) {
            try {
                val status = api.get(ApiPath.streamingStatus(sessionId), poll = true, read = StreamingSessionStatus::from)
                // Somebody has gone on recording: it is theirs.
                if (status.live) return Outcome.NotHere(GOES_ON)
                if (status.streamingStatus == StreamingStatus.COMPLETED || status.streamingStatus == StreamingStatus.FAILED) {
                    return Outcome.Text(status.content, status.recorded)
                }
                if (status.content.isNotEmpty()) onText(status.content)
                val news = listOf(status.completedChunks, status.failedChunks, status.content.length)
                // Only an answer says that nothing is new: not a phone that slept or has no connection.
                if (news != seen) {
                    seen = news
                    newAt = now()
                } else if (now() - newAt >= NOTHING_NEW_FOR_MS) {
                    return Outcome.Stays(NOT_READY)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if ((e as? ApiError)?.isNotFound == true) return Outcome.NotHere(ENDED)
                // No answer: look again.
            }
            delay(lookAgainAfterMs)
        }
    }

    /** The device that holds the recording stops, and it lies there as one that was left behind, also when the form goes away now. */
    private suspend fun takeFromElsewhere(sessionId: String) = withContext(NonCancellable) {
        val claim = buildJsonObject {
            hooks?.deviceKey?.let { put("device_key", it) }
            put("take_over", true)
        }
        api.send(ApiRequest.json("POST", ApiPath.streamingClaim(sessionId), claim))
        api.send(ApiRequest("POST", ApiPath.streamingRelease(sessionId), query = device))
    }

    private val device: List<Pair<String, String>> get() = listOfNotNull(hooks?.deviceKey?.let { "device_key" to it })

    /** The server's sentence about a refusal; its faults have none for a person. */
    private fun words(e: Exception): String? =
        (e as? ApiError)?.takeIf { it.code != null || (it.status ?: 500) < 500 }?.serverMessage

    companion object {
        const val DISCARD_FAILED = "The recording couldn't be discarded. Please try again."
        const val TEXT_FAILED = "The recording couldn't be turned into text. Please try again."
        const val NOT_READY = "The text of this recording isn't ready yet. Please try again in a few minutes."
        const val NO_WORDS = "Loore didn't hear any words in this recording. Its audio is saved with what you write and send here."
        const val GOES_ON = "This recording is still in progress in another tab or on another device."
        const val ENDED = "This recording was ended in another tab or on another device."

        /** Why the form can't have the recording, by the server's code. Any other refusal may pass: the recording stays on offer. */
        private val NOT_FOR_THE_FORM = mapOf(
            "session_live" to GOES_ON,
            "session_not_found" to ENDED,
            "session_not_active" to ENDED,
            "recording_held" to "Open Voice to continue or discard this recording.",
        )

        /** INTRODUCED HEURISTIC (the web's): a form that waits for a recording's text gives up when nothing new has come for this long. */
        const val NOTHING_NEW_FOR_MS = 5L * 60 * 1000
    }
}
