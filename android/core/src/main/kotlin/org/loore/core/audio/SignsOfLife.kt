package org.loore.core.audio

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.double
import org.loore.core.json.string
import java.time.Instant

/**
 * Tells the server that this phone still holds the recording it makes, while
 * no audio of it arrives there (A.247, `POST …/alive`): it is paused, or its
 * audio waits here for a connection ([ChunkUploader.isQuiet]). Without a word
 * for a while the server takes the recording for left behind, and a writing
 * form may take it over. The answer says what became of it meanwhile
 * ([ChunkUploader.heard]).
 *
 * Said when a pause begins and at Resume, then as often as the server asks
 * for it (every minute). While the app is not on the screen each word says
 * that the phone may suspend it, and one is then enough until more audio is
 * confirmed; that one is also said when the app leaves the screen while it
 * records, since a phone in a pocket may lose its connection. Without an
 * answer (no connection, or an older server, which does not know the request)
 * recording goes on, and the next word is tried at its time.
 *
 * One for each recorder. Confined to [scope]'s thread, like the uploader.
 */
class SignsOfLife(
    private val uploader: ChunkUploader,
    private val scope: CoroutineScope,
    /** Whether the app is on the screen. */
    private val inFront: StateFlow<Boolean>,
    private var everyMs: Long = 60_000,
    /** `POST …/alive` for the session, with `resumed` and `asleep`; null without an answer. */
    private val send: suspend (sessionId: String, resumed: Boolean, asleep: Boolean) -> Answer?,
) {
    /** [againInMs]: when the server wants to hear it again; null: not before more audio or Resume. */
    data class Answer(val state: RecordingState, val message: String?, val againInMs: Long?) {
        companion object {
            fun from(o: JsonObject) = Answer(
                state = RecordingState.from(o.string("recording")),
                message = o.string("message"),
                againInMs = o.double("again_in")?.let { (it * 1000).toLong() },
            )
        }
    }

    private var sessionId: String? = null
    private var held: CoroutineScope? = null
    private var isPaused = false

    /** The last confirmed audio when the server was told enough: nothing is said until there is more. */
    private var toldEnough: Instant? = null

    /** The recorder records [sessionId], and the server knows it as this phone's. */
    fun begin(sessionId: String) {
        end()
        this.sessionId = sessionId
        val own = CoroutineScope(scope.coroutineContext + SupervisorJob(scope.coroutineContext[Job]))
        held = own
        own.launch {
            var wasAway = false
            inFront.collect { front ->
                // Back on the screen, a paused recording asks at once: it may have gone on elsewhere.
                toldEnough = null
                if (!front || (wasAway && isDue())) say()
                wasAway = !front
            }
        }
        own.launch {
            while (true) {
                delay(everyMs)
                if (isDue()) say()
            }
        }
    }

    /** A person's pause, or the microphone went away. */
    fun paused() {
        if (isPaused) return
        isPaused = true
        held?.launch { say() }
    }

    fun resumed() {
        isPaused = false
        toldEnough = null
        held?.launch { say(resumed = true) }
    }

    /** Stop was pressed: from now on only audio that waits here is a reason. */
    fun stopping() {
        isPaused = false
    }

    /** Nothing more to hold: the recording is finalized, left, or another device's. */
    fun end() {
        held?.cancel()
        held = null
        sessionId = null
        isPaused = false
        toldEnough = null
    }

    private fun isDue(): Boolean {
        val sid = sessionId ?: return false
        return (isPaused || uploader.isQuiet(sid)) && (toldEnough == null || uploader.lastConfirmed(sid) != toldEnough)
    }

    private suspend fun say(resumed: Boolean = false) {
        val sid = sessionId ?: return
        val asleep = !inFront.value
        val answer = send(sid, resumed, asleep) ?: return
        if (answer.againInMs == null || (asleep && !inFront.value)) toldEnough = uploader.lastConfirmed(sid)
        answer.againInMs?.let { everyMs = it }
        uploader.answered(sid)
        uploader.heard(sid, answer.state, answer.message)
    }
}
