package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState

/**
 * Confirms a new sign-in email (port of `ConfirmEmailModel`, the web's
 * `ConfirmEmailPage`): posts the token once per visit, then shows the
 * outcome. The app is always signed in here; the token only counts in the
 * session of the account that asked for it. Calls are expected on one thread.
 */
class ConfirmEmailModel(private val app: AppState, token: String?, private val scope: CoroutineScope) {
    sealed interface Status {
        data object Confirming : Status
        data class Confirmed(val email: String?) : Status
        data class Failed(val reason: String, val text: String) : Status
    }

    enum class Action { NONE, BACK, RETRY, SIGN_OUT }

    val token: String? = token?.takeIf { it.isNotEmpty() }
    private val _status = MutableStateFlow<Status>(Status.Confirming)
    val status: StateFlow<Status> = _status.asStateFlow()
    private var started = false

    /** The latest `POST`; tests join it. */
    var confirmJob: Job? = null
        private set

    val approved: Boolean get() = app.user.value?.approved == true
    val backLabel: String get() = if (approved) "Back to your account" else "Continue"

    /** Posts once per visit. */
    fun startOnce() {
        if (started || token == null || app.user.value == null) return
        started = true
        confirm()
    }

    fun confirm() {
        val t = token ?: return
        _status.value = Status.Confirming
        confirmJob = scope.launch {
            _status.value = try {
                val answer = app.forThisSignIn(
                    { app.api.post(ApiPath.EMAIL_CONFIRM, buildJsonObject { put("token", t) }) { it } }, app::applyEmailState,
                )
                Status.Confirmed(answer.string("email"))
            } catch (e: ApiError) {
                Status.Failed(e.reason ?: "failed", e.serverMessage ?: "Could not confirm the address. Please try again.")
            }
        }
    }

    val heading: String
        get() = if (token == null) {
            "This link is incomplete"
        } else {
            when (_status.value) {
                Status.Confirming -> "Confirming your email"
                is Status.Confirmed -> "Email confirmed"
                is Status.Failed -> "Not confirmed"
            }
        }

    val body: String
        get() {
            if (token == null) return "Open the link from the confirmation email again, or request a new one."
            return when (val s = _status.value) {
                Status.Confirming -> "One moment."
                is Status.Confirmed -> "${s.email ?: ""} is now your sign-in address."
                is Status.Failed ->
                    if (s.reason == "other_account") "${s.text} You are signed in as @${app.user.value?.username ?: ""}." else s.text
            }
        }

    val action: Action
        get() {
            if (token == null) return Action.BACK
            return when (val s = _status.value) {
                Status.Confirming -> Action.NONE
                is Status.Confirmed -> Action.BACK
                is Status.Failed -> when (s.reason) {
                    "failed" -> Action.RETRY
                    "other_account" -> Action.SIGN_OUT
                    else -> Action.BACK
                }
            }
        }
}
