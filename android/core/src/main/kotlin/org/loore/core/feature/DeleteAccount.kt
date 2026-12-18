package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.net.URI
import java.time.Duration
import java.time.Instant

/** `user.account_deletion`, with the web's fallbacks (`info?.grace_days || 30`, …). */
data class AccountDeletionInfo(
    val graceDays: Int = 30,
    val usernameReserveDays: Int = 365,
    val confirmByEmail: Boolean = false,
    val linkExpiresIn: Int = 3600,
    /** Why the account can't delete itself (the last admin), shown instead of the button. */
    val refusal: String? = null,
    val xSignIn: Boolean = false,
    val xSignInRevocable: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject?): AccountDeletionInfo? = o?.let {
            AccountDeletionInfo(
                graceDays = it.int("grace_days") ?: 30,
                usernameReserveDays = it.int("username_reserve_days") ?: 365,
                confirmByEmail = it.bool("confirm_by_email", false),
                linkExpiresIn = it.int("link_expires_in") ?: 3600,
                refusal = it.obj("refusal")?.string("message"),
                xSignIn = it.bool("x_sign_in", false),
                xSignInRevocable = it.bool("x_sign_in_revocable", false),
            )
        }
    }
}

/** `user.data_deletion`: a waiting deletion of all the person's writing. */
data class DataDeletionStatus(
    /** null (never asked), "scheduled", "running", "done" or "failed". */
    val status: String? = null,
    val purgeAt: Instant? = null,
    val xConnected: Boolean = false,
    val restorable: Boolean? = null,
    val source: String? = null,
    /** The grace period in days (null from servers before it was sent). */
    val graceDays: Int? = null,
    /** When a finished deletion ended (status "done"). */
    val finishedAt: Instant? = null,
    /** Written or saved since a waiting deletion: "Delete all my content" is offered again, and adds it to that deletion. */
    val newWriting: Boolean = false,
    /** The finished deletion removed the X bookmarks connection. */
    val xConnectionRemoved: Boolean = false,
) {
    val scheduledWritingDeletion: Instant? get() = if (status == "scheduled") purgeAt else null
    val writingRestorable: Boolean get() = status == "scheduled" && (restorable ?: (source != "admin"))

    /** A deletion waiting out its grace period or running now (the web's `deletionPending`): every page but Account says so. */
    val isPending: Boolean get() = status == "scheduled" || status == "running"

    /**
     * A waiting deletion whose date (`purge_at`) has come: it is due, and the
     * server starts it. The app may have read the state before the date and
     * stayed in memory since (the iPhone's review of PR 904).
     */
    fun isDue(now: Instant): Boolean = status == "scheduled" && purgeAt != null && !purgeAt.isAfter(now)

    /** "Restore my content" is offered: the web's `writingRestorable`, and never once the deletion's date has come. */
    fun restorable(now: Instant): Boolean = writingRestorable && !isDue(now)

    /** The web's `grace_days || 30`. */
    val days: Int get() = graceDays?.takeIf { it > 0 } ?: 30

    companion object {
        fun from(o: JsonObject?): DataDeletionStatus? = o?.let {
            DataDeletionStatus(
                it.string("status"), it.instant("purge_at"), it.bool("x_connected", false), it.bool("restorable"), it.string("source"),
                graceDays = it.int("grace_days"), finishedAt = it.instant("finished_at"),
                newWriting = it.bool("new_writing", false), xConnectionRemoved = it.bool("x_connection_removed", false),
            )
        }
    }
}

/** The texts and the pasted link shared by the deletion pages (port of `AccountDeletion` in Swift). */
object AccountDeletionTexts {
    const val X_REMOVE_ACCESS_STEPS =
        "on X, open Settings and privacy, then Security and account access, Apps and sessions, Connected apps, choose Loore and revoke its permissions."

    const val CONFIRM_PATH = "/confirm-account-deletion"

    fun dateAfter(days: Int, from: Instant): Instant = from.plus(Duration.ofDays(days.toLong()))

    private val linkPattern = Regex("""https?://[^\s"'<>]+|/confirm-account-deletion[^\s"'<>]*""")
    private val tokenChars = Regex("^[A-Za-z0-9._-]+$")

    /** The token of a pasted deletion link (or a bare token); null for anything else. */
    fun token(fromPasted: String): String? {
        val trimmed = fromPasted.trim()
        if (trimmed.isEmpty()) return null
        val match = linkPattern.find(trimmed)
        if (match != null) {
            var candidate = match.value
            if (candidate.startsWith("/")) candidate = "https://loore.org$candidate"
            // A link copied out of prose can carry a trailing full stop or bracket.
            while (candidate.isNotEmpty() && candidate.last() in ".,;)]") candidate = candidate.dropLast(1)
            candidate = candidate.replace("&amp;", "&")
            val uri = runCatching { URI(candidate) }.getOrNull() ?: return null
            if (uri.path != CONFIRM_PATH) return null
            val value = uri.rawQuery?.split("&")?.firstNotNullOfOrNull { part ->
                val (k, v) = part.split("=", limit = 2).let { it[0] to it.getOrElse(1) { "" } }
                if (k == "token") runCatching { java.net.URLDecoder.decode(v, Charsets.UTF_8) }.getOrNull() else null
            }
            return value?.takeIf { it.isNotEmpty() }
        }
        // A bare token: itsdangerous's URL-safe characters, no spaces.
        return trimmed.takeIf { it.length >= 16 && tokenChars.matches(it) }
    }

    /**
     * The web's `deleteAccountXNote`: the bookmark connection, the "Sign in
     * with X" this session holds, or the steps only.
     */
    fun xNote(xConnected: Boolean, info: AccountDeletionInfo?): String? {
        if (xConnected) {
            return "Loore also forgets your X connection for bookmarks and removes its access on X. " +
                "If X still lists Loore afterwards, remove it yourself: " + X_REMOVE_ACCESS_STEPS
        }
        if (info == null || !info.xSignIn) return null
        if (info.xSignInRevocable) {
            return "Loore also removes the access to your X account that signing in with X gave it. " +
                "If X still lists Loore afterwards, remove it yourself: " + X_REMOVE_ACCESS_STEPS
        }
        return "You sign in with X, so X may list Loore as an app with access to your account. To remove it: " + X_REMOVE_ACCESS_STEPS
    }
}

/**
 * "Delete my account" on the Account page (port of `DeleteAccountModel`, the
 * web's `DeleteAccountDialog`): the person types their username; an account
 * without email is scheduled at once and signed out, one with email gets the
 * confirmation link. Calls are expected on one thread.
 */
class DeleteAccountModel(private val app: AppState, private val now: () -> Instant = Instant::now) {
    /** [closeDialog]: the request was accepted, the dialog closes (kept here so it closes after a rotation too). */
    data class State(
        val typed: String = "",
        val busy: Boolean = false,
        val error: String? = null,
        val linkSent: Boolean = false,
        val closeDialog: Boolean = false,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    private val user: CurrentUser? get() = app.user.value
    val info: AccountDeletionInfo? get() = AccountDeletionInfo.from(user?.accountDeletion)

    /** Offered only when the server has account deletion. */
    val isAvailable: Boolean get() = info != null
    val refusal: String? get() = info?.refusal
    val graceDays: Int get() = info?.graceDays ?: 30
    val confirmsByEmail: Boolean get() = info?.confirmByEmail == true
    val username: String get() = user?.username ?: ""
    val email: String get() = user?.email ?: ""
    val deletionDate: String get() = AccountRestoreModel.formatDate(AccountDeletionTexts.dateAfter(graceDays, now()))
    val matches: Boolean get() = username.isNotEmpty() && JsText.trim(_state.value.typed).lowercase() == username.lowercase()
    val canConfirm: Boolean get() = matches && !_state.value.busy

    /**
     * The sentence above "Delete my account…" (web `deleteAccountSectionText`),
     * by the dialog's rule: "at once" only without an email address (the Beta
     * walk of 2026-12-12 found it saying "at once" to every account).
     */
    val sectionText: String
        get() = if (confirmsByEmail) {
            "Deletes your account once you confirm from the link Loore emails you, and signs you out everywhere. " +
                "If you change your mind, you can still restore it by signing in for $graceDays days after you " +
                "confirm; after that it is deleted forever, with everything in it."
        } else {
            "Deletes your account at once and signs you out everywhere. If you change your mind, you can still " +
                "restore it by signing in within $graceDays days; after that it is deleted forever, with everything in it."
        }

    val linkSentText: String
        get() {
            val minutes = Math.round((info?.linkExpiresIn ?: 3600) / 60.0)
            return "Check your email: Loore sent a confirmation link to $email. Nothing changes until " +
                "you open it and confirm there. The link works for $minutes minutes."
        }

    /**
     * The dialog's paragraphs before the email note and the username field
     * (web `DeleteAccountDialog`). Per case (the Beta walk of 2026-12-12: it
     * said "deleted at once" and then "Nothing happens until you open it"): an
     * account without an email address is deleted at the press, one with an
     * address once it confirms from the emailed link.
     */
    val dialogParagraphs: List<String>
        get() {
            val date = deletionDate
            val lead = if (confirmsByEmail) {
                "Once you confirm from the link Loore emails you, your account is deleted and you are signed out " +
                    "everywhere. Nobody can see your public writing any more."
            } else {
                "Your account is deleted at once and you are signed out everywhere. Nobody can see your public writing any more."
            }
            val restore = if (confirmsByEmail) {
                "If you change your mind, you can still restore it by signing in for $graceDays days after you confirm."
            } else {
                "If you change your mind, you can still restore it by signing in until $date ($graceDays days)."
            }
            val paragraphs = mutableListOf(
                lead,
                "$restore After that it is deleted forever, " +
                    "with everything in it: your entries and recordings, the AI's replies, your profile, intentions and " +
                    "other documents, your todo list, drafts, shares, saved references, imports, poll answers, settings " +
                    "and sign-in. If other people replied to your entries, their replies stay and your entry shows as " +
                    "deleted. Loore keeps a record of what your AI use cost, without your name.",
                "Once it is deleted forever, nobody else can take your username for ${info?.usernameReserveDays ?: 365} days.",
            )
            val data = DataDeletionStatus.from(user?.dataDeletion)
            if (data?.scheduledWritingDeletion != null) {
                paragraphs += "This replaces your request to delete all your content: everything is deleted forever " +
                    "on $date instead. If you restore your account, your content comes back too."
            }
            AccountDeletionTexts.xNote(data?.xConnected == true, info)?.let { paragraphs += it }
            return paragraphs
        }

    val confirmTitle: String
        get() = when {
            _state.value.busy -> "One moment…"
            confirmsByEmail -> "Email me the confirmation link"
            else -> "Delete my account"
        }

    val confirmSubtitle: String
        get() = if (confirmsByEmail) {
            "Nothing changes until you confirm from the link."
        } else {
            "Signs you out now. If you change your mind, you can still restore it until $deletionDate."
        }

    fun setTyped(text: String) = _state.update { it.copy(typed = text) }

    /** The dialog opens empty (the web resets it on open). */
    fun dialogOpened() = _state.update { it.copy(typed = "", error = null, closeDialog = false) }

    /** The sheet has closed after an accepted request. */
    fun dialogClosed() = _state.update { it.copy(closeDialog = false) }

    /**
     * `POST /api/account/delete {confirm}`. True when the dialog should close.
     * Run in the session's scope: the answer applies even when the screen was
     * made again meanwhile; `busy` ends with every outcome.
     */
    suspend fun requestDeletion(): Boolean {
        if (!canConfirm) return false
        _state.update { it.copy(busy = true, error = null) }
        return try {
            val answer = app.api.post(ApiPath.ACCOUNT_DELETE, buildJsonObject { put("confirm", JsText.trim(_state.value.typed)) }) { it }
            _state.update { it.copy(busy = false, closeDialog = true) }
            if (answer.string("status") == "scheduled") {
                app.accountDeletionScheduled(answer.instant("delete_on"))
            } else {
                _state.update { it.copy(linkSent = true) }
            }
            true
        } catch (e: ApiError) {
            _state.update { it.copy(error = e.serverMessage ?: REQUEST_FAILED) }
            false
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(error = REQUEST_FAILED) }
            false
        } finally {
            _state.update { it.copy(busy = false) }
        }
    }

    companion object {
        const val REQUEST_FAILED = "Could not start the deletion. Please try again."

        /** The app's way to "open it and confirm there" (the email's button is "Review and confirm"). */
        const val PASTE_INSTRUCTION =
            "To confirm in the app, touch and hold Review and confirm in the email, copy the link, then paste it here."
    }
}

/**
 * The confirmation the mailed link leads to (port of
 * `ConfirmAccountDeletionModel`, the web's `ConfirmAccountDeletionPage`): it
 * asks again before it posts anything. The token only counts in the session
 * of the account it was sent for.
 */
class ConfirmAccountDeletionModel(private val app: AppState, token: String?, private val now: () -> Instant = Instant::now) {
    data class Failure(val text: String, val reason: String)
    data class State(val busy: Boolean = false, val failure: Failure? = null)

    val token: String? = token?.takeIf { it.isNotEmpty() }
    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    private val user: CurrentUser? get() = app.user.value
    val username: String get() = user?.username ?: ""

    val heading: String get() = if (token == null) "This link is incomplete" else "Delete @$username?"

    val message: String
        get() {
            if (token == null) return "Open the link from the email again, or ask for the deletion again on the Account page."
            val days = AccountDeletionInfo.from(user?.accountDeletion)?.graceDays ?: 30
            val date = AccountRestoreModel.formatDate(AccountDeletionTexts.dateAfter(days, now()))
            val message = "When you confirm, your account is deleted and you are signed out everywhere. If you change your " +
                "mind, you can still restore it by signing in until $date; after that it is deleted forever, with everything in it."
            if (DataDeletionStatus.from(user?.dataDeletion)?.writingRestorable != true) return message
            return "$message If you restore your account, the content you deleted comes back too."
        }

    /** The error line; for another account's link it says whose session this is. */
    val failureText: String?
        get() {
            val failure = _state.value.failure ?: return null
            return if (failure.reason == "other_account") "${failure.text} You are signed in as @$username." else failure.text
        }

    val offersSignOut: Boolean get() = _state.value.failure?.reason == "other_account"

    /** `POST /api/account/delete/confirm {token}`: scheduled and signed out. */
    suspend fun confirm() {
        val t = token ?: return
        if (_state.value.busy) return
        _state.value = State(busy = true)
        try {
            val answer = app.api.post(ApiPath.ACCOUNT_DELETE_CONFIRM, buildJsonObject { put("token", t) }) { it }
            _state.value = State()
            app.accountDeletionScheduled(answer.instant("delete_on"))
        } catch (e: ApiError) {
            _state.value = State(failure = Failure(e.serverMessage ?: CONFIRM_FAILED, e.reason ?: "failed"))
        }
    }

    companion object {
        const val CONFIRM_FAILED = "Could not confirm. Please try again."
    }
}
