package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrefillConsent
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.text.JsText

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
        val emailInput: String = "",
        val emailSaving: Boolean = false,
        val emailMessage: Message? = null,
        /** Why an on/off setting's last change did not save, by its field. */
        val switchErrors: Map<String, String> = emptyMap(),
        val tweetSeedError: String? = null,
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

    // Email (`AccountModel.swift`): one request at a time; each answer is the account's email state.

    fun setEmailInput(value: String) = _state.update { it.copy(emailInput = value, emailMessage = null) }

    val resendTitle: String get() = if (user?.pendingEmailExpired == true) "Send a new link" else "Resend"

    /** "Remove email" only when the account also signs in with X. */
    val showsRemoveEmail: Boolean get() = user?.email != null && user?.twitterLogin == true

    private suspend fun emailRequest(fallback: String, success: String? = null, call: suspend () -> JsonObject): Boolean {
        if (_state.value.emailSaving) return false
        _state.update { it.copy(emailSaving = true, emailMessage = null) }
        return try {
            app.applyEmailState(call())
            _state.update { it.copy(emailSaving = false, emailMessage = success?.let { s -> Message(Kind.SUCCESS, s) }) }
            true
        } catch (e: ApiError) {
            _state.update { it.copy(emailSaving = false, emailMessage = Message(Kind.ERROR, e.userMessage(fallback))) }
            false
        }
    }

    /** "Send confirmation link" / "Resend": `POST /api/dashboard/email {email}`. */
    suspend fun sendEmailLink(address: String, resend: Boolean = false) {
        val value = JsText.trim(address)
        if (value.isEmpty()) return
        val sent = emailRequest("Could not send the confirmation email.",
            if (resend) "New link sent. The earlier one no longer works." else null) {
            app.api.post(ApiPath.EMAIL, buildJsonObject { put("email", value) }) { it }
        }
        if (sent) _state.update { it.copy(emailInput = "") }
    }

    /** "Cancel": `DELETE /api/dashboard/email/pending`. */
    suspend fun cancelPendingEmail() {
        emailRequest("Could not cancel the pending change.") { app.api.delete(ApiPath.EMAIL_PENDING) { it } }
    }

    /** "Remove email" (only with X sign-in): `DELETE /api/dashboard/email`. */
    suspend fun removeEmail() {
        emailRequest("Could not remove the email.", "Email removed. You sign in with X.") { app.api.delete(ApiPath.EMAIL) { it } }
    }

    /** "Paste the link": `POST /api/dashboard/email/confirm {token}` with the pasted link's token. */
    suspend fun confirmPastedLink(text: String) {
        // The view's Confirm is disabled until the text holds a token (`ConfirmEmailLink`).
        val token = confirmToken(text) ?: return
        val confirmed = emailRequest("Could not confirm the address. Please try again.") {
            app.api.post(ApiPath.EMAIL_CONFIRM, buildJsonObject { put("token", token) }) { it }
        }
        if (confirmed) {
            _state.update { it.copy(emailMessage = Message(Kind.SUCCESS, "${user?.email ?: ""} is now your sign-in address.")) }
        }
    }

    // On/off settings: the same field and request as the web's selects.

    enum class Switch(val field: String, val title: String, val helper: String?) {
        EXTERNAL_REFERENCES("external_content_enabled", "External references",
            "Let Loore also search your saved external references (imported tweets, bookmarks and clipped web pages) " +
                "during conversations, and quote what it finds. Your own archive is always searchable; this switch " +
                "only adds references. Import bookmarks or set up the Chrome clipper on the Import page. Experimental."),
        PUBLIC_SHARING("public_sharing_enabled", "Public sharing",
            "The public side of Loore: publish shares to your public page and the Commons, and respond in " +
                "public threads. Experimental. Off takes your public pieces and replies off the open web and the " +
                "Commons. A note set to Public stays readable by signed-in members until you set it to Private."),
        GLEAN("glean_enabled", "Glean",
            "When you ask, Loore reads the day's tweets in the Community Archive against what you said and shows " +
                "you the few worth your time. With Glean off, Loore shows no Glean card or button."),
    }

    /** Who is offered each switch (the web's flags). */
    fun shows(setting: Switch): Boolean {
        val u = user ?: return false
        return when (setting) {
            Switch.EXTERNAL_REFERENCES -> u.externalContentAvailable
            Switch.PUBLIC_SHARING -> u.shareV1Available
            Switch.GLEAN -> u.gleanAvailable
        }
    }

    fun isOn(setting: Switch): Boolean = when (setting) {
        Switch.EXTERNAL_REFERENCES -> user?.externalContentEnabled == true
        Switch.PUBLIC_SHARING -> user?.publicSharingEnabled == true
        Switch.GLEAN -> user?.gleanEnabled == true
    }

    /**
     * `PUT /api/dashboard/user {field: on}`. The switch shows the saved value:
     * a refusal leaves it and says why under it.
     */
    suspend fun saveSwitch(setting: Switch, on: Boolean) {
        if (on == isOn(setting) || setting.field in _state.value.savingFields) return
        _state.update { it.copy(savingFields = it.savingFields + setting.field, switchErrors = it.switchErrors - setting.field) }
        val error = try {
            app.updateUser(buildJsonObject { put(setting.field, on) })
            null
        } catch (e: ApiError) {
            e.userMessage(SAVE_FAILED)
        }
        _state.update {
            it.copy(
                savingFields = it.savingFields - setting.field,
                switchErrors = if (error == null) it.switchErrors else it.switchErrors + (setting.field to error),
            )
        }
    }

    // Start from your tweets (#662)

    /** Where the question applies: X sign-ins, an account Loore pre-filled, and an answer can always be changed. */
    val showsTweetSeed: Boolean
        get() {
            val u = user ?: return false
            return u.twitterLogin || u.prefilledHandle != null || u.prefillConsent != null
        }

    /** `PUT /api/dashboard/user {prefill_consent: "yes" | "no"}`. */
    suspend fun saveTweetSeed(answer: PrefillConsent) {
        _state.update { it.copy(savingFields = it.savingFields + "prefill_consent", tweetSeedError = null) }
        val error = try {
            app.updateUser(buildJsonObject { put("prefill_consent", answer.raw) })
            null
        } catch (e: ApiError) {
            "Couldn't save your answer. Please try again."
        }
        _state.update { it.copy(savingFields = it.savingFields - "prefill_consent", tweetSeedError = error) }
    }

    companion object {
        const val SAVE_FAILED = "Couldn't save your choice. Please try again."

        /**
         * The default model picker's own suggestion is saved only when it
         * replaces a saved model (the iPhone's `old != nil || user.preferredModel != nil`);
         * an account with no saved model keeps following the server's default.
         */
        fun savesSuggestedModel(saved: String?, suggested: String): Boolean = saved != null && suggested != saved

        /** The token of a pasted `/confirm-email?token=…` link (full URL, a path, or the bare token). */
        fun confirmToken(text: String): String? {
            val trimmed = text.trim()
            if (trimmed.isEmpty()) return null
            if (trimmed.contains("confirm-email") || trimmed.contains("token=")) {
                val candidate = if (trimmed.startsWith("/")) "https://loore.org$trimmed" else trimmed
                // Not one link (a sentence around it): as `URLComponents`, nothing.
                if (candidate.any { it.isWhitespace() }) return null
                val query = candidate.substringAfter('?', "").substringBefore('#')
                val raw = query.split('&').firstOrNull { it.startsWith("token=") }?.removePrefix("token=") ?: return null
                // A stray `%` is not a link (review B5): no crash, nothing to confirm.
                return runCatching { java.net.URLDecoder.decode(raw, Charsets.UTF_8) }.getOrNull()?.takeIf { it.isNotEmpty() }
            }
            // A bare token: URL-safe characters only, no spaces.
            return trimmed.takeIf { it.length >= 16 && it.all { ch -> ch.isLetterOrDigit() || ch in "-_.~" } }
        }

        fun tweetSeedHandle(user: CurrentUser): String = user.prefilledHandle ?: user.twitterHandle ?: user.username

        /** What each answer does and what stays (web `tweetSeedHelp`). */
        fun tweetSeedHelp(user: CurrentUser): String {
            val text = "With Yes, Loore brings in your public tweets as @${tweetSeedHandle(user)}, " +
                "keeps them private in your Loore, and drafts your profile and intentions " +
                "from them. With No, it brings in no more of them and leaves the ones it " +
                "brought in out whenever it reads through your writing. What it already " +
                "made stays: those tweets, which you can delete, and your profile and " +
                "intentions, which Loore keeps using in replies and Glean until you edit them."
            return if (user.prefillConsent == null) "$text Until you answer, Loore may still bring them in." else text
        }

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
