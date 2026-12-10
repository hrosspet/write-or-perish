package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiError
import org.loore.core.state.AppState

/**
 * The Account page's basic rows (the parts of `AccountModel.swift` this build
 * has): username, the email and X lines, the subscription or plan, default
 * privacy, default AI usage and craft mode. Email changes, Connect X, the
 * model picker, Glean, the experimental switches and account deletion come
 * with the full Account page.
 */
class AccountModel(private val app: AppState) {
    enum class Kind { SUCCESS, ERROR }

    data class Message(val kind: Kind, val text: String)

    data class State(
        val username: String,
        val usernameSaving: Boolean = false,
        val usernameMessage: Message? = null,
        /** Fields saving right now: their selects are disabled. */
        val savingFields: Set<String> = emptySet(),
        val fieldError: Message? = null,
    )

    private val _state = MutableStateFlow(State(username = app.user.value?.username.orEmpty()))
    val state: StateFlow<State> = _state.asStateFlow()

    private val user: CurrentUser? get() = app.user.value

    fun setUsername(value: String) = _state.update { it.copy(username = value, usernameMessage = null) }

    val usernameUnchanged: Boolean get() = _state.value.username.trim() == user?.username.orEmpty()

    suspend fun saveUsername() {
        usernameError(_state.value.username)?.let { error ->
            _state.update { it.copy(usernameMessage = Message(Kind.ERROR, error)) }
            return
        }
        _state.update { it.copy(usernameSaving = true, usernameMessage = null) }
        val message = try {
            app.updateUser(buildJsonObject { put("username", _state.value.username.trim()) })
            Message(Kind.SUCCESS, "Username updated.")
        } catch (e: ApiError) {
            Message(Kind.ERROR, e.userMessage("Failed to update username."))
        }
        _state.update { it.copy(usernameSaving = false, usernameMessage = message) }
    }

    /** Saves one setting (`PUT /api/dashboard/user {field: value}`). */
    suspend fun saveField(field: String, value: JsonPrimitive) {
        _state.update { it.copy(savingFields = it.savingFields + field, fieldError = null) }
        val error = try {
            app.updateUser(buildJsonObject { put(field, value) })
            null
        } catch (e: ApiError) {
            Message(Kind.ERROR, e.userMessage("Failed to save."))
        }
        _state.update { it.copy(savingFields = it.savingFields - field, fieldError = error) }
    }

    val emailText: String get() = user?.email ?: "Add an email to sign in with"

    val emailHelper: String
        get() = if (user?.email != null) {
            "The new address becomes yours once you confirm it from the link we send to it."
        } else {
            "You currently sign in with X only."
        }

    /** "Confirmation link sent to …" / "… has expired." (null without a pending address). */
    val pendingNotice: String?
        get() {
            val pending = user?.pendingEmail ?: return null
            if (user?.pendingEmailExpired == true) return "The confirmation link sent to $pending has expired."
            return "Confirmation link sent to $pending. Open it to make it your sign-in address. Nothing after a few minutes? " +
                "Check the spelling; an address that already signs in to Loore can't be added here."
        }

    val xConnectedText: String?
        get() {
            if (user?.twitterLogin != true) return null
            return user?.twitterHandle?.let { "Connected as @$it" } ?: "Connected"
        }

    val xHelper: String
        get() = if (user?.twitterLogin == true) "Sign in with X opens this account." else "Lets you sign in with X as well. X will ask you to allow Loore."

    /** "Standard. Renews on …" with payments on; else the plan's name. Nothing about buying. */
    val planText: String
        get() {
            val u = user ?: return ""
            val subscription = u.subscription
            if (u.paymentsEnabled && subscription != null) return subscription.statusText(u.plan.raw)
            return if (u.plan.raw.isEmpty()) "Free" else u.plan.raw.replaceFirstChar { it.uppercaseChar() }
        }

    val planLabel: String get() = if (user?.paymentsEnabled == true && user?.subscription != null) "Subscription" else "Plan"

    companion object {
        const val CRAFT_HELPER = "Shows extra controls for people who want to steer the details: privacy and AI usage on each " +
            "entry, the auto-generate switch and model picker on threads, audio upload, prompt editing and " +
            "data export. Off is the simpler Loore. Menu items and controls added by craft mode carry the " +
            "sliders icon."

        private val usernamePattern = Regex("^[a-zA-Z0-9_]+$")

        fun usernameError(value: String): String? {
            val v = value.trim()
            if (v.isEmpty()) return "Username cannot be empty."
            if (v.length > 64) return "Username must be 64 characters or fewer."
            if (!usernamePattern.matches(v)) return "Only letters, numbers, and underscores allowed."
            return null
        }
    }
}
