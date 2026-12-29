package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.string
import org.loore.core.model.CurrentUser
import org.loore.core.model.GleanSourceChoice
import org.loore.core.model.GleanSources
import org.loore.core.model.PrefillConsent
import org.loore.core.model.VoiceChoice
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.net.LooseUrl
import org.loore.core.state.AppState
import org.loore.core.text.JsText

/**
 * The Account page's logic (port of `AccountModel.swift`): username, the
 * email verification flow, Connect X and Disconnect X, the subscription or
 * plan, and the settings rows that save on change.
 */
class AccountModel(private val app: AppState) {
    enum class Kind { SUCCESS, INFO, ERROR }

    data class Message(val kind: Kind, val text: String)

    /** `DELETE /api/dashboard/x`'s answer (#494): what became of X's access and of the bookmark sync. */
    data class DisconnectXAnswer(val xAccessRemoved: Boolean = false, val bookmarkSync: BookmarkSync? = null) {
        enum class BookmarkSync {
            /** Its tokens were revoked at X and the connection deleted. */
            ENDED,

            /** It stays, so X still lists Loore. */
            KEPT,
        }

        companion object {
            /** Tolerant: a server from before #494 sends neither field; an unknown value is none. */
            fun from(o: JsonObject) = DisconnectXAnswer(
                xAccessRemoved = o.bool("x_access_removed", false),
                bookmarkSync = when (o.string("bookmark_sync")) {
                    "ended" -> BookmarkSync.ENDED
                    "kept" -> BookmarkSync.KEPT
                    else -> null
                },
            )
        }
    }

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
        /** What Connect X or Disconnect X did, under the X row. */
        val xMessage: Message? = null,
        val xSaving: Boolean = false,
        /** The Connect X web view is open. */
        val connectingX: Boolean = false,
        /** Disconnect X's question for an account whose X bookmarks also sync to Loore. */
        val disconnectXAsked: Boolean = false,
        /** Sign out everywhere's question (web `SignOutEverywhereDialog`), its request, and the server's refusal. */
        val signOutEverywhereAsked: Boolean = false,
        val signOutEverywhereBusy: Boolean = false,
        val signOutEverywhereError: String? = null,
        /** Set when a Background tasks change did not save: a no that did not reach the server must not look given. */
        val backgroundTasksError: String? = null,
        /** "Loore's voice": the name of the voice in use; null while the server offers no choice, or has not said. */
        val voiceName: String? = null,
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

    /**
     * The row "Loore's voice" (`GET /api/voices`). A server that offers no
     * choice has no row; after any other failure what is shown stays.
     */
    suspend fun loadVoice() {
        val name = try {
            app.api.get(ApiPath.VOICES, read = VoiceChoice::from).inUse?.name
        } catch (e: ApiError) {
            if (!e.isNotFound) return
            null
        }
        _state.update { it.copy(voiceName = name) }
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

    // X (#311): Connect X in the web view, Disconnect X (#494, #815).

    /** An X-only account cannot disconnect (it would have no way to sign in). */
    val showsDisconnectX: Boolean get() = user?.twitterLogin == true && user?.email != null

    /** "Connect X": the web view opens (`WebFlow.xConnect`). */
    fun connectX() = _state.update { it.copy(connectingX = true) }

    /** The web view closes (Cancel, or its landing): Cancel changes nothing. */
    fun closeConnectX() = _state.update { it.copy(connectingX = false) }

    /**
     * The Connect X web view came back with [outcome] (`x_login=<outcome>`,
     * or "prepared"; unknown → no message); the user is read again.
     */
    suspend fun xLoginReturned(outcome: String?) {
        _state.update { it.copy(connectingX = false, xMessage = outcome?.let { o -> X_LOGIN_MESSAGES[o] }) }
        app.loadUser()
    }

    /**
     * "Disconnect X" (web `startDisconnectX`). Disconnecting revokes Loore's
     * access at X. The X bookmarks connection is separate, and Loore can't know
     * whether it should end too, so an account that has one is asked; any
     * other disconnects at once. Whether it has one is read again first
     * (`GET /api/account/data`): a connection made on Import or on the web
     * since the app loaded the user must not be kept without asking. If that
     * read fails, the user loaded with the app decides.
     */
    suspend fun startDisconnectX() {
        if (_state.value.xSaving) return
        _state.update { it.copy(xSaving = true, xMessage = null) }
        try {
            app.forThisSignIn({ app.api.get(ApiPath.ACCOUNT_DATA) { it } }, app::applyDataDeletion)
        } catch (_: ApiError) {
        }
        _state.update { it.copy(xSaving = false) }
        if (DataDeletionStatus.from(user?.dataDeletion)?.xConnected == true) {
            _state.update { it.copy(disconnectXAsked = true) }
        } else {
            disconnectX(endBookmarkSync = false)
        }
    }

    /** Cancel (or Back) on the question: nothing is disconnected. */
    fun dismissDisconnectX() = _state.update { it.copy(disconnectXAsked = false) }

    /**
     * `DELETE /api/dashboard/x`, with `{"end_bookmark_sync": true}` when the
     * person chose to stop the bookmark sync too; no body otherwise (the web's
     * request). The question closes either way; the X row says what happened.
     */
    suspend fun disconnectX(endBookmarkSync: Boolean) {
        _state.update { it.copy(xSaving = true, xMessage = null) }
        val request = if (endBookmarkSync) {
            ApiRequest.json("DELETE", ApiPath.DISCONNECT_X, buildJsonObject { put("end_bookmark_sync", true) })
        } else {
            ApiRequest("DELETE", ApiPath.DISCONNECT_X)
        }
        val message = try {
            val answer = app.forThisSignIn({ app.api.send(request, DisconnectXAnswer::from) }) {
                app.markXDisconnected(bookmarkSyncKept = it.bookmarkSync == DisconnectXAnswer.BookmarkSync.KEPT)
            }
            Message(Kind.SUCCESS, disconnectXMessage(answer))
        } catch (e: ApiError) {
            Message(Kind.ERROR, e.userMessage("Could not disconnect X."))
        }
        _state.update { it.copy(xSaving = false, disconnectXAsked = false, xMessage = message) }
    }

    /** "Standard. Renews on …" with payments on; else the plan's name. Nothing about buying. */
    val planText: String
        get() {
            val u = user ?: return ""
            val subscription = u.subscription
            // Before the payment provider is live (`payments_open` false): "Subscriptions are not open yet."
            if (u.paymentsEnabled && subscription != null) {
                return subscription.statusText(u.plan.raw, u.freePeriod, paymentsOpen = u.paymentsOpen)
            }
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
            app.forThisSignIn(call, app::applyEmailState)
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

    /**
     * [helperLink]: the words at the end of [helper] that open a page, as the
     * web's helper links them (External references: "References page", to
     * `/references#sources`).
     */
    enum class Switch(val field: String, val title: String, val helper: String?, val helperLink: String? = null) {
        EXTERNAL_REFERENCES("external_content_enabled", "External references",
            "Let Loore also search your saved external references (imported tweets, bookmarks and clipped web pages) " +
                "during conversations, and quote what it finds. Your own archive is always searchable; this switch " +
                "only adds references. When it is off, the Chrome clipper does not save pages, and Loore does not " +
                "index your saved references or read them for its nightly digest; they stay on your References " +
                "page. See how to save pages with the share sheet, or add bookmarks, on the References page.",
            // The last sentence is the iPhone's with its share sheet (the Beta walk of 2026-12-12): References
            // explains Android's share sheet in place of the clipper's install steps. Android's share saves
            // with the person's sign-in, so the iPhone's "Loore in the share sheet … do not save pages" is
            // not said here.
            helperLink = "References page"),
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
        // Glean waits for its source switches, as they wait for it (iPhone `gleanSaving`).
        if (setting == Switch.GLEAN && gleanSaving) return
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

    // What Glean reads (NEWS_GLEAN_V1; web AccountPage, iPhone AccountModel)

    /**
     * A switch per source the app knows, in the server's order; only where the
     * server sends `glean_source_choices` (the account has a choice of sources:
     * an admin, or everyone once News is open to all) and while Glean is on.
     */
    val gleanSourceChoices: List<GleanSourceChoice>?
        get() = allGleanSourceChoices?.filter { it.key in GleanSources.order }?.takeIf { it.isNotEmpty() }

    /**
     * Every source the server listed, those the app does not know included: a
     * save sends all the ticked ones, so it never switches off a source the app
     * cannot show, and the last-source lock counts them as the server does.
     */
    private val allGleanSourceChoices: List<GleanSourceChoice>?
        get() {
            val u = user ?: return null
            if (!u.gleanEnabled) return null
            return u.gleanSourceChoices?.filter { it.key.isNotEmpty() }?.takeIf { it.isNotEmpty() }
        }

    /**
     * The Glean row's helper: with the sources listed it names them, not the
     * tweets (an account may glean News only; the web's words).
     */
    val gleanHelper: String
        get() = if (gleanSourceChoices != null) GLEAN_SOURCES_HELPER else Switch.GLEAN.helper.orEmpty()

    /** Whether [choice]'s switch is locked on ([isLastSource] over every listed source). */
    fun isLastGleanSource(choice: GleanSourceChoice): Boolean = isLastSource(choice, allGleanSourceChoices.orEmpty())

    /** The Glean switch or a source switch is saving: every Glean switch waits. */
    val gleanSaving: Boolean
        get() = _state.value.savingFields.let { Switch.GLEAN.field in it || GLEAN_SOURCES_FIELD in it }

    /**
     * `PUT /api/dashboard/user {glean_sources: [...]}` with [key] switched [on];
     * the answer replaces the user, so every Glean control follows. A refusal
     * keeps the saved ticks and says why under the list.
     */
    suspend fun saveGleanSources(key: String, on: Boolean) {
        val choices = allGleanSourceChoices ?: return
        if (gleanSaving) return
        val ticked = tickedSources(choices, key, on)
        _state.update {
            it.copy(
                savingFields = it.savingFields + GLEAN_SOURCES_FIELD,
                switchErrors = it.switchErrors - GLEAN_SOURCES_FIELD - Switch.GLEAN.field,
            )
        }
        var error: String? = null
        try {
            app.updateUser(buildJsonObject { put(GLEAN_SOURCES_FIELD, JsonArray(ticked.map { JsonPrimitive(it) })) })
        } catch (e: ApiError) {
            error = e.userMessage(SAVE_FAILED)
        } finally {
            val failed = error
            _state.update {
                it.copy(
                    savingFields = it.savingFields - GLEAN_SOURCES_FIELD,
                    switchErrors = if (failed == null) it.switchErrors else it.switchErrors + (GLEAN_SOURCES_FIELD to failed),
                )
            }
        }
    }

    // Fill your account from your tweets (#662, A.202)

    /** Where the question applies: X sign-ins, an account Loore pre-filled, and an answer can always be changed. */
    val showsTweetSeed: Boolean
        get() {
            val u = user ?: return false
            return u.twitterLogin || u.prefilledHandle != null || u.prefillConsent != null
        }

    // Sign out everywhere (A.153, web AccountPage `#sign-out-everywhere`)

    fun askSignOutEverywhere() = _state.update { it.copy(signOutEverywhereAsked = true, signOutEverywhereError = null) }

    /** Cancel, or a tap outside: nothing is sent and nothing changes. */
    fun closeSignOutEverywhere() = _state.update { it.copy(signOutEverywhereAsked = false, signOutEverywhereError = null) }

    /**
     * `POST /auth/sign-out-everywhere` with `{}` as JSON, as the web sends it.
     * Only a 2xx answer signs this phone out ([AppState.signedOutEverywhere]):
     * the server answers JSON, never a redirect, so a redirect is a failure
     * too. A failure keeps the question open with the server's words, else the
     * web's line, and the account as it was; a 401 signs out as anywhere.
     */
    suspend fun signOutEverywhere() {
        if (_state.value.signOutEverywhereBusy) return
        _state.update { it.copy(signOutEverywhereBusy = true, signOutEverywhereError = null) }
        val error = try {
            val answer = app.api.execute(ApiRequest.json("POST", ApiPath.SIGN_OUT_EVERYWHERE, buildJsonObject { }))
            if (answer.status !in 200..299) SIGN_OUT_EVERYWHERE_FAILED else null
        } catch (e: ApiError) {
            e.userMessage(SIGN_OUT_EVERYWHERE_FAILED)
        } catch (e: kotlinx.coroutines.CancellationException) {
            // Every outcome ends "One moment…".
            _state.update { it.copy(signOutEverywhereBusy = false) }
            throw e
        } catch (e: Exception) {
            SIGN_OUT_EVERYWHERE_FAILED
        }
        if (error == null) {
            _state.update { it.copy(signOutEverywhereBusy = false, signOutEverywhereAsked = false) }
            app.signedOutEverywhere()
            return
        }
        _state.update { it.copy(signOutEverywhereBusy = false, signOutEverywhereError = error) }
    }

    // Background tasks (#599, web AccountPage `#background-tasks`)

    /** The select's value: "both", "one", or "" before an answer, when nothing is selected (no answer is not a no). */
    val backgroundTasksChoice: String
        get() = when (user?.profileBothProviders) {
            true -> "both"
            false -> "one"
            null -> ""
        }

    /** The web's two options. */
    val backgroundTasksOptions: List<Pair<String, String>>
        get() = listOf("both" to "Anthropic and OpenAI", "one" to "${ownProviderName(user)} only")

    /** `PUT /api/dashboard/user {profile_both_providers: true|false}`; a failure says so and keeps the saved answer. */
    suspend fun saveBackgroundTasks(both: Boolean) {
        if ("profile_both_providers" in _state.value.savingFields) return
        _state.update { it.copy(savingFields = it.savingFields + "profile_both_providers", backgroundTasksError = null) }
        val error = try {
            app.updateUser(buildJsonObject { put("profile_both_providers", both) })
            null
        } catch (e: kotlinx.coroutines.CancellationException) {
            // Every outcome gives the choices back.
            _state.update { it.copy(savingFields = it.savingFields - "profile_both_providers") }
            throw e
        } catch (e: Exception) {
            ANSWER_SAVE_FAILED
        }
        _state.update { it.copy(savingFields = it.savingFields - "profile_both_providers", backgroundTasksError = error) }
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

        /** The field of "What Glean reads". */
        const val GLEAN_SOURCES_FIELD = "glean_sources"

        /** The web's helper in the Glean panel, above "What Glean reads". */
        const val GLEAN_SOURCES_HELPER = "When you ask, Loore reads the sources below against what you said and shows " +
            "you the few items worth your time. With Glean off, Loore shows no Glean card or button."

        /** The web's words under the last source that is on (iPhone `lastGleanSourceHint`). */
        const val LAST_GLEAN_SOURCE_HINT = "At least one source stays on while Glean is on. To stop gleaning, turn Glean off."

        /** The sources that stay on when [key] is switched [on] or off (what is sent). */
        fun tickedSources(choices: List<GleanSourceChoice>, key: String, on: Boolean): List<String> =
            choices.filter { if (it.key == key) on else it.ticked }.map { it.key }

        /**
         * The last source Loore can offer that is on stays on while Glean is on:
         * Glean with nothing to glean is Glean off (the server's `parse_ticked`).
         */
        fun isLastSource(choice: GleanSourceChoice, choices: List<GleanSourceChoice>): Boolean =
            choice.ticked && choice.available && choices.count { it.ticked && it.available } == 1

        /**
         * Sign out everywhere's helper: the web's first sentence; the second
         * names the phone's Logout, in More, where the web's names the
         * browser's menu (the iPhone's words).
         */
        const val SIGN_OUT_EVERYWHERE_HELPER = "Signs you out on every browser and phone, this one too. " +
            "Logout in More signs out only this phone."

        /** The web's line when the server gives no words. */
        const val SIGN_OUT_EVERYWHERE_FAILED = "Could not sign out everywhere. Please try again."

        /** The question before it (web `SignOutEverywhereDialog`). */
        const val SIGN_OUT_EVERYWHERE_TITLE = "Sign out everywhere?"
        val SIGN_OUT_EVERYWHERE_PARAGRAPHS = listOf(
            "Every browser and phone signed in to this account is signed out, this one too. To use Loore there again, " +
                "sign in again.",
            "The Chrome clipper's token keeps working. You can revoke it on the References page.",
        )

        const val ANSWER_SAVE_FAILED = "Couldn't save your answer. Please try again."

        /** The web's `PROVIDER_NAMES`. */
        val PROVIDER_NAMES = mapOf("anthropic" to "Anthropic", "openai" to "OpenAI")

        /** The provider of the user's default model (web `ownProviderName`). */
        fun ownProviderName(user: CurrentUser?): String =
            user?.profileProvider?.let { PROVIDER_NAMES[it] } ?: "your default model's provider"

        /** What still goes to OpenAI for an account whose own provider is Anthropic, whatever it answers. */
        const val OPENAI_PATHS_NOTE =
            "Two things use OpenAI whichever you choose: turning recordings into text and reading text aloud. If you keep to Anthropic, Glean uses Anthropic's Haiku, and search by meaning is off, because search data is computed by OpenAI."

        /** The note under the helper: only when the account's own provider is Anthropic. */
        fun backgroundTasksNote(user: CurrentUser?): String? =
            if (ownProviderName(user) == PROVIDER_NAMES["anthropic"]) OPENAI_PATHS_NOTE else null

        /** The web's helper under Background tasks. */
        fun backgroundTasksHelper(user: CurrentUser?): String {
            val own = ownProviderName(user)
            return "Loore does some work in the background, such as building your profile from your writing. " +
                "In our tests, using both gave the best results. With both, your writing can be read by OpenAI's " +
                "and Anthropic's models. With $own only, all of it stays with $own" +
                (if (user?.profileBothProviders == null) ", as it does until you answer." else ".")
        }

        /** `?x_login=<outcome>` after Connect X (#311), and "prepared" (#714). */
        val X_LOGIN_MESSAGES: Map<String, Message> = mapOf(
            "linked" to Message(Kind.SUCCESS, "X connected. Sign in with X now opens this account."),
            "cancelled" to Message(Kind.INFO, "X was not connected."),
            "failed" to Message(Kind.ERROR, "Could not read your X account. Please try again."),
            // Started many times from this network (backend/oauth.py).
            "wait" to Message(Kind.ERROR, "Connect X was started many times from this network. Please wait a few minutes, then try again."),
            "other_x" to Message(Kind.ERROR, "This account is already connected to a different X account."),
            "taken" to Message(
                Kind.ERROR,
                "That X account already signs in to another Loore account, so it can't be connected here. If that account " +
                    "was made by accident, write to info@loore.org and we'll remove it so you can connect X here.",
            ),
            "taken_placeholder" to Message(
                Kind.ERROR,
                "An account was set up for that X account, but it can't be opened now. Write to info@loore.org.",
            ),
            // The web's question at /prepared-account (#714). Its answer needs the
            // X proof the web view's session held, which ended with it.
            "prepared" to Message(
                Kind.INFO,
                "Loore prepared an account for that X account. To open it, use Connect X in Settings on the Loore website.",
            ),
        )

        /**
         * The outcome of the Connect X web view from the frontend page it landed
         * on: `x_login=<outcome>` on the Account page, or "prepared" when the
         * server asked about a prepared account (#714).
         */
        fun xConnectOutcome(url: String): String? {
            val u = LooseUrl.parse(url)
            if (u.path == "/prepared-account") return "prepared"
            return u.queryItem("x_login")
        }

        /**
         * What Disconnect X did, in the web's words (`disconnectXMessage`): what
         * became of the bookmark sync, and whether X confirmed that Loore's
         * access is gone; otherwise the steps to remove Loore on X.
         */
        fun disconnectXMessage(answer: DisconnectXAnswer): String {
            val parts = mutableListOf("X disconnected. You sign in with email.")
            if (answer.bookmarkSync == DisconnectXAnswer.BookmarkSync.KEPT) {
                parts += "Your X bookmarks keep syncing, so X still lists Loore as an app with access to your account."
                return parts.joinToString(" ")
            }
            if (answer.bookmarkSync == DisconnectXAnswer.BookmarkSync.ENDED) {
                parts += "Bookmark sync has stopped; bookmarks already in Loore stay."
            }
            parts += if (answer.xAccessRemoved) {
                "Loore has removed its access on X."
            } else {
                "X may still list Loore as an app with access to your account. To remove it: ${AccountDeletionTexts.X_REMOVE_ACCESS_STEPS}"
            }
            return parts.joinToString(" ")
        }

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

        /** What each answer does and what stays (web `tweetSeedHelp`, A.202). */
        fun tweetSeedHelp(user: CurrentUser): String {
            val text = "With Yes, Loore fills your account with your public tweets as @${tweetSeedHandle(user)} " +
                "from the Community Archive, as private entries that no other user can read, and " +
                "drafts your profile from them. With No, it brings in no more of them and leaves the ones it " +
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
