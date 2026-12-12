package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrefillConsent
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState

/**
 * "Start from what you've already written?" (port of `PrefillConsentCard`,
 * the web's): shown to X sign-ins who have not answered; two equal buttons,
 * nothing preselected. `PUT /api/dashboard/user {prefill_consent}`.
 */
class PrefillConsentModel(private val app: AppState) {
    data class State(val busy: PrefillConsent? = null, val answered: PrefillConsent? = null, val error: String? = null)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** The card asks (or says what the answer does) for this user. */
    fun shows(user: CurrentUser): Boolean = _state.value.answered != null || (user.twitterLogin && user.prefillConsent == null)

    suspend fun answer(value: PrefillConsent) {
        if (_state.value.busy != null) return
        _state.update { it.copy(busy = value, error = null) }
        try {
            app.updateUser(buildJsonObject { put("prefill_consent", value.raw) })
            _state.update { it.copy(busy = null, answered = value) }
        } catch (e: ApiError) {
            _state.update { it.copy(busy = null, error = "Couldn't save your answer. Please try again.") }
        }
    }

    companion object {
        fun body(username: String) =
            "With your okay, we'll bring in your public tweets as @$username, keep them private in your Loore, and write first drafts of your artifacts from them — like your profile and your intentions — so you don't begin from a blank page. Only your own public posts; nothing is published, and every draft is yours to edit or delete."

        /** What the card says once answered (the iPhone's `tweetSeedNoted`). */
        fun noted(user: CurrentUser, answer: PrefillConsent): String = when {
            answer == PrefillConsent.YES ->
                "Noted. We'll seed your Loore from your public tweets and have first drafts of your artifacts — like your profile and intentions — waiting when you come in."
            user.prefilledHandle != null ->
                "Noted. Loore brings in no more of your tweets and leaves the ones it brought in out whenever it reads through your writing. Your profile and intentions stay, and Loore keeps using them until you edit them. You can change this in Settings."
            else -> "Noted. You'll start from a blank page — you can always seed from your tweets later, from Settings."
        }
    }
}

/**
 * "Preparing your starting point…" (port of `StartingPointModel`, #698):
 * after a Yes the server looks for material Loore prepared for the person's
 * X account; while it looks or loads the card follows it every 3 s; when it
 * is ready and the person is let in, the app reloads who they are and opens
 * their profile.
 */
class StartingPointModel(private val app: AppState, initial: String) {
    private val _status = MutableStateFlow(initial)
    val status: StateFlow<String> = _status.asStateFlow()

    /** One check; true while there is more to wait for. */
    suspend fun checkOnce(): Boolean {
        val answer = try {
            app.api.get(ApiPath.STARTING_POINT, poll = true) { it }
        } catch (e: ApiError) {
            return true // a missed check is retried on the next tick
        }
        val next = answer.obj("starting_point")?.string("status") ?: "none"
        if (next == "ready" && answer.bool("approved", false)) {
            _status.value = "ready"
            // Who am I: the person is let in now, so the app leaves the waitlist; then their profile.
            app.loadUser()
            app.open(AppRoute.Profile)
            return false
        }
        _status.value = next
        return next == "checking" || next == "preparing"
    }

    suspend fun run() {
        while (true) {
            delay(POLL_MS)
            if (!checkOnce()) return
        }
    }

    companion object {
        const val POLL_MS = 3_000L

        fun title(status: String) = when (status) {
            "failed" -> "Your starting point isn't ready yet."
            "ready" -> "Your starting point is ready."
            else -> "Preparing your starting point…"
        }

        fun text(status: String) = when (status) {
            "failed" -> "Something went wrong while bringing it in. We've been alerted and will set it up for you."
            "ready" -> "Your public tweets and the profile drafted from them are in your Loore."
            else -> "Your public tweets and the profile drafted from them are on their way into your Loore. " +
                "This can take a few minutes; your profile opens here when it's ready."
        }
    }
}

/** The Welcome page's words that depend on the server (web `WelcomePage`, the iPhone's `WelcomeView`). */
object WelcomeText {
    /**
     * The greeting's sentence (web `welcomeIntro`): with the Beta's wording
     * (the user's `beta_wording`) it says Beta instead of alpha.
     */
    fun intro(betaWording: Boolean): String =
        if (betaWording) {
            "You're one of the first people here. Loore is in Beta — still changing. Your experience and your feedback shape what Loore becomes."
        } else {
            "You're one of the first people here. This is an alpha — things are raw, evolving, alive. Your experience and your feedback shape what Loore becomes."
        }
}
