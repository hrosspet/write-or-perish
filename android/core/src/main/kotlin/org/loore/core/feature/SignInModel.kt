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
import org.loore.core.state.AppState

/**
 * The sign-in screen's state (port of `SignInView.swift`'s logic): steps
 * start → email → sent → paste, the send and verify calls and their texts,
 * and the invite question (#439).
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
}
