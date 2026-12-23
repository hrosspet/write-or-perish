package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.loore.core.model.CurrentUser
import org.loore.core.model.FirstQuestionText
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiError
import org.loore.core.state.AppState

/**
 * Home for a person who signed up without an invitation and has written
 * nothing yet (Peter, 2026-12-22; web `useFirstQuestion`, the iPhone's
 * `HomeView`): its heading is the first sentence of the question Loore
 * prepares for them ([CurrentUser.homeQuestion]), and Voice and Text, or the
 * Reflect card, open the thread that holds it. A failure is said on Home.
 */
class FirstQuestionModel(private val app: AppState) {
    /** [opening]: the thread is being opened, a second tap waits. */
    data class State(val opening: Boolean = false, val error: String? = null)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** Voice, Text or the Reflect card: the question's thread while it waits, else [route]. */
    suspend fun reflect(byVoice: Boolean, route: AppRoute) {
        if (app.user.value?.firstQuestionWaits != true) {
            app.open(route)
            return
        }
        if (_state.value.opening) return
        _state.value = State(opening = true)
        try {
            app.openFirstQuestion(byVoice)
            _state.value = State()
        } catch (e: ApiError) {
            _state.value = State(error = refusal(e))
        }
    }

    companion object {
        /** The server's sentence for a refusal (No AI, say), else the app's own. */
        fun refusal(error: ApiError): String = error.serverMessage?.takeIf { it.isNotEmpty() } ?: FirstQuestionText.OPEN_FAILED

        /** What the wait for the person's tweets left to say (A.202), until they have written something. */
        fun afterWait(user: CurrentUser?): String? = if (user?.firstQuestionWaits == true) PrefillText.afterWait(user) else null
    }
}
