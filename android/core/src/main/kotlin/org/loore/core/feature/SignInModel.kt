package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.loore.core.auth.AuthFailure
import org.loore.core.auth.InviteMismatch
import org.loore.core.auth.MagicLink
import org.loore.core.auth.WebLoginRouting
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState

/**
 * The sign-in screen's state (port of `SignInView.swift`'s logic): steps
 * start → email → sent → paste, the send and verify calls and their texts,
 * the invite question (#439), and Sign in with X's outcome (§3.5).
 */
class SignInModel(private val app: AppState, private val scope: CoroutineScope) {
    enum class Step { START, EMAIL, SENT, PASTE }

    data class State(
        val step: Step = Step.START,
        val email: String = "",
        val sending: Boolean = false,
        val emailError: String? = null,
        val pasted: String = "",
        val verifying: Boolean = false,
        val linkError: String? = null,
        /** A pasted link that came with an invite made for someone else. */
        val inviteMismatch: InviteMismatch? = null,
        /** The Sign in with X web view is open. */
        val xSignInOpen: Boolean = false,
        /** Why the last Sign in with X did not sign in (shown at the top of the card). */
        val xError: String? = null,
    ) {
        val canSend: Boolean get() = !sending && email.trim().isNotEmpty()
        val canVerify: Boolean get() = !verifying && pasted.trim().isNotEmpty()
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    fun setEmail(value: String) = _state.update { it.copy(email = value) }
    fun setPasted(value: String) = _state.update { it.copy(pasted = value) }
    fun show(step: Step) = _state.update { it.copy(step = step) }

    fun sendLink() {
        val address = _state.value.email.trim()
        if (_state.value.sending || address.isEmpty()) return
        _state.update { it.copy(sending = true, emailError = null) }
        scope.launch {
            try {
                app.auth.sendMagicLink(address)
                _state.update { it.copy(step = Step.SENT, sending = false) }
            } catch (e: AuthFailure) {
                _state.update { it.copy(emailError = e.message, sending = false) }
            }
        }
    }

    /** The Paste button: the clipboard's text, verified in the same tap. */
    fun pasteAndVerify(text: String?) {
        if (text.isNullOrEmpty()) return
        _state.update { it.copy(pasted = text) }
        verify()
    }

    fun verify() {
        val text = _state.value.pasted
        if (_state.value.verifying || text.trim().isEmpty()) return
        _state.update { it.copy(verifying = true, linkError = null) }
        scope.launch {
            try {
                val landing = app.auth.verifyMagicLink(text)
                app.signInCompleted(landing)
                _state.update { it.copy(verifying = false) }
            } catch (e: InviteMismatch) {
                _state.update { it.copy(inviteMismatch = e, verifying = false) }
            } catch (e: AuthFailure) {
                _state.update { it.copy(linkError = e.message, verifying = false) }
            }
        }
    }

    /** The backend the web views open. */
    val environment: AppEnvironment get() = app.environment

    /** "Sign in with X": the web view opens (`WebFlow.xSignIn`). */
    fun startXSignIn() = _state.update { it.copy(xSignInOpen = true, xError = null) }

    /** Cancel in the web view: nothing changes. */
    fun xSignInCancelled() = _state.update { it.copy(xSignInOpen = false) }

    /**
     * The web view reached its first frontend page [landing] (the iPhone's
     * `handleXLogin`): `/login?error=<code>` says why; otherwise the backend's
     * `session` and `remember_token` from [cookieHeader] become the app's
     * sign-in (none → "did not finish"), and `/account-restore` gives the
     * restore question. Any other page opens Home.
     */
    fun xSignInLanded(landing: String, cookieHeader: String?) {
        _state.update { it.copy(xSignInOpen = false) }
        WebLoginRouting.loginErrorCode(landing)?.let { code ->
            _state.update { it.copy(xError = MagicLink.message(code)) }
            return
        }
        try {
            app.auth.adoptWebLoginCookieHeader(cookieHeader, landing)
        } catch (e: AuthFailure) {
            _state.update { it.copy(xError = e.message) }
            return
        }
        scope.launch { app.signInCompleted(WebLoginRouting.appLanding(landing)) }
    }

    /** "Sign in differently": the held sign-in is forgotten. */
    fun signInDifferently() {
        _state.update { it.copy(inviteMismatch = null, pasted = "", step = Step.START) }
        scope.launch { app.auth.cancelInviteChoice() }
    }

    /** "Continue without the invitation". */
    fun continueWithoutInvite() {
        _state.update { it.copy(inviteMismatch = null, verifying = true) }
        scope.launch {
            try {
                val landing = app.auth.continueWithoutInvite()
                app.signInCompleted(landing)
                _state.update { it.copy(verifying = false) }
            } catch (e: AuthFailure) {
                _state.update { it.copy(linkError = e.message, verifying = false) }
            } catch (e: Exception) {
                _state.update { it.copy(linkError = MagicLink.GENERIC_FAILURE, verifying = false) }
            }
        }
    }

    companion object {
        /** The web login card's "Terms & privacy" (`LoginPage.js`): the public terms and privacy page. */
        const val TERMS_LABEL = "Terms & privacy"
        const val TERMS_PATH = "/terms"

        /**
         * The card's heading and sub-line, the web login card's (PR 910, the
         * first-visit stories, 2026-12-14): a newcomer arriving from a letter
         * is not coming back, and email signs in with a link, not a password.
         */
        const val HEADING = "Sign in to Loore"
        const val SUBLINE = "With X, or with a link sent to your email."

        /**
         * Under the X button (Peter, 2026-12-15): one line, which opens a
         * small card with the notes below, as the web's login card does with
         * the letter's note card (`LinkPreviews`).
         */
        const val HELP_LINE = "Trouble signing in?"

        /** The card's first note: the new-account note. */
        const val X_NEW_ACCOUNT_NOTE = "Sign in with X makes a new account unless your X is already connected to one. " +
            "To add X to an email account, sign in with email, then use Connect X under Account."

        /**
         * Then a line on the ways X's own sign-in page offers that do not
         * finish inside the app's web view (2026-12-14, as the iPhone's).
         */
        const val X_PROVIDERS_NOTE = "Signing in to X with Apple or Google does not work inside the app yet."

        /** The help card's notes, in order. */
        val HELP_NOTES = listOf(X_NEW_ACCOUNT_NOTE, X_PROVIDERS_NOTE)
    }
}
