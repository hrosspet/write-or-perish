package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.loore.core.model.CurrentUser
import org.loore.core.model.FirstQuestionText
import org.loore.core.net.ApiError
import org.loore.core.state.AppState

/**
 * The question Loore prepares for a person who signed up without an
 * invitation, once their free period runs (Peter, 2026-12-11; PR 883; port of
 * the iPhone's `FirstQuestionView`, the web's `/first-reflection` page). The
 * root screen shows it in place of the app while the server says the question
 * is pending, so the person lands on it after Start and comes back to it until
 * they answer or skip it. "Answer by voice" / "Answer in text" make the thread
 * through the web's route (the question as Loore's first message, no model
 * call) and open it on the app's own Voice or thread screen; "Not now" skips
 * it for good. The question's words are the server's; its audio is the one
 * file made for everyone, never a speech request.
 *
 * Before the question (A.202, PR 918): when Loore knows it has the person's
 * public tweets (the server's `prefill_offer`), the screen first asks whether
 * to fill the account with them ([prefillFirst]); while Loore is still looking,
 * "Looking for your public tweets…" for a few seconds ([looking]). After a Yes
 * the person stays on "Preparing your starting point…" until the material is
 * in (or the server's wait limit passed), so the question's thread is made
 * after the load. "Not now" goes straight on.
 */
class FirstQuestionModel(private val app: AppState) {
    enum class Busy { VOICE, TEXT, SKIP }

    data class State(val busy: Busy? = null, val error: String? = null)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** "Answer by voice" / "Answer in text": the thread opens on the app's own screen. */
    suspend fun answer(byVoice: Boolean) {
        if (_state.value.busy != null) return
        _state.value = State(busy = if (byVoice) Busy.VOICE else Busy.TEXT)
        try {
            app.answerFirstQuestion(byVoice)
            _state.value = State()
        } catch (e: ApiError) {
            _state.value = State(error = refusal(e))
        }
    }

    /** "Not now": the question is not shown again, and the app opens. */
    suspend fun skip() {
        if (_state.value.busy != null) return
        _state.value = State(busy = Busy.SKIP)
        try {
            app.skipFirstQuestion()
            _state.value = State()
        } catch (e: ApiError) {
            _state.value = State(error = FirstQuestionText.OPEN_FAILED)
        }
    }

    companion object {
        /** The server's sentence for a refusal (No AI, say), else the page's own. */
        fun refusal(error: ApiError): String = error.serverMessage?.takeIf { it.isNotEmpty() } ?: FirstQuestionText.OPEN_FAILED

        /** Asked, or waited for, before the question (A.202): the question about the tweets, or the wait after a Yes. */
        fun prefillFirst(user: CurrentUser?): Boolean =
            user != null && (user.startingPoint?.keepsWaiting == true || user.prefillOffer?.asks == true)

        /** Loore is still looking for the tweets ("Looking for your public tweets…"). */
        fun looking(user: CurrentUser?): Boolean = !prefillFirst(user) && user?.prefillOffer?.checking == true
    }
}
