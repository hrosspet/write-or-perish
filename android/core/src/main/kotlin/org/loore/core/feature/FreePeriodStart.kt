package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.loore.core.model.FreePeriodInfo
import org.loore.core.model.FreePeriodText
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.LooseUrl
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState

/**
 * The screen that starts the free period (first letters, #849; port of the
 * iPhone's `FreePeriodView` and `FreePeriodScreenModel`). Opening the app
 * shows the dialog at once; "Not now" leaves the plain screen: where the
 * first reflection continues (or that it is complete), "Open your letter"
 * (in the browser), the way back to the dialog, and what every account can
 * always do. The app names no price, whatever the server's `price` says.
 * A person who signed up without an invitation meets the same dialog right
 * after the terms, in words without a letter ([uninvited]); once the period
 * runs, the question Loore prepares for them ([FirstQuestionModel]).
 */
class FreePeriodStartModel(private val app: AppState) {
    data class State(
        val dialogShown: Boolean = true,
        val starting: Boolean = false,
        val error: String? = null,
        /** The server says the first reflection reached its limit before the start. */
        val reflectionComplete: Boolean = false,
        /** The letter's path from `GET /api/free-period`, when the user lacks it. */
        val serverLetterPath: String? = null,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    val days: Int get() = app.user.value?.freePeriod?.days ?: 14

    /**
     * Signed up without an invitation (Peter, 2026-12-11; PR 883): no letter
     * and no first reflection before the start, so the words without them.
     */
    val uninvited: Boolean get() = app.user.value?.freePeriod?.uninvited == true

    val title: String
        get() = when {
            uninvited -> FreePeriodText.SCREEN_MESSAGE_UNINVITED
            _state.value.reflectionComplete -> FreePeriodText.SCREEN_MESSAGE_COMPLETE
            else -> FreePeriodText.SCREEN_MESSAGE
        }
    val body: String
        get() = when {
            uninvited -> FreePeriodText.screenBodyUninvited(days)
            _state.value.reflectionComplete -> FreePeriodText.screenBodyComplete(days)
            else -> FreePeriodText.screenBody(days)
        }
    val note: String
        get() = when {
            uninvited -> FreePeriodText.NOT_NOW_NOTE_UNINVITED
            _state.value.reflectionComplete -> FreePeriodText.NOT_NOW_NOTE_COMPLETE
            else -> FreePeriodText.NOT_NOW_NOTE
        }

    /** The person's own letter on Loore's site; null without one. */
    val letterUrl: String?
        get() = letterUrl(app.user.value?.freePeriod?.letterPath ?: _state.value.serverLetterPath, app.environment)

    fun showDialog() = _state.update { it.copy(dialogShown = true) }

    /** "Not now", or a tap beside the dialog: the dialog closes, the screen stays. */
    fun notNow() = _state.update { it.copy(dialogShown = false) }

    /** Reads the first reflection's state; a failure keeps what was shown. */
    suspend fun load() {
        val info = try {
            app.api.get(ApiPath.FREE_PERIOD, read = FreePeriodInfo::from)
        } catch (e: ApiError) {
            return
        }
        _state.update { it.copy(reflectionComplete = info.reflectionComplete, serverLetterPath = info.letterPath) }
    }

    /** "Start the N days": started, the user read again opens the app and the dialog closes with it. */
    suspend fun start() {
        if (_state.value.starting) return
        _state.update { it.copy(starting = true, error = null) }
        try {
            app.startFreePeriod()
            if (app.user.value?.freePeriodNotStarted != true) _state.update { it.copy(dialogShown = false) }
        } catch (e: ApiError) {
            _state.update { it.copy(error = FreePeriodText.START_FAILED) }
        } finally {
            _state.update { it.copy(starting = false) }
        }
    }

    private inline fun MutableStateFlow<State>.update(f: (State) -> State) {
        value = f(value)
    }

    companion object {
        /**
         * Only a letter's path (`/invitation/<code>`) on this environment's
         * site: anything else the server might send opens nothing.
         */
        fun letterUrl(path: String?, environment: AppEnvironment): String? {
            val prefix = "/invitation/"
            if (path == null || !path.startsWith(prefix) || path.length <= prefix.length ||
                path.contains("//") || path.contains("\\")
            ) {
                return null
            }
            val url = environment.frontendUrl(path)
            if (LooseUrl.parse(url).host != LooseUrl.parse(environment.frontendUrl("/")).host) return null
            return url
        }
    }
}
