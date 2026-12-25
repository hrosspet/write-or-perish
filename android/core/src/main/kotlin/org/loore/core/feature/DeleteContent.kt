package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.time.Instant

// "Delete all my content" (#268), with the web's wording and behaviour (port
// of the iPhone's `DeleteContent.swift`, PR 904 after its review): the Account
// page's section and dialog (web `DeleteWritingSection`, `DeleteWritingDialog`)
// and the status bar every other page shows while a deletion waits or runs
// (`DataDeletionBanner`). The content is hidden at once and deleted forever
// after the grace period; until then "Restore my content" brings it back. The
// account, username and settings stay.

/** The requests both places send (web `utils/dataDeletion.js`). */
object ContentDeletion {
    /**
     * `POST /api/account/data/restore` (web `restoreWriting`): the server shows
     * again exactly what the request hid. Then the user is read again and the
     * screens that keep a list read it again. A refused restore (the deletion
     * started, or nothing waits any more) reads the state again, so the section
     * and the status bar show what the server has; the error is rethrown for
     * its words ([failureText]).
     */
    suspend fun restore(app: AppState) {
        try {
            app.forThisSignIn({ app.api.post(ApiPath.ACCOUNT_DATA_RESTORE) { it } }, app::applyDataDeletion)
        } catch (e: ApiError) {
            if (e !is ApiError.Unauthorized) app.refreshDataDeletion()
            throw e
        }
        app.reloadUser()
        app.contentChanged()
    }

    const val RESTORE_FAILED = "Could not restore your content. Please try again."

    /** The server's words for a restore with no deletion waiting (`not_scheduled`). */
    const val NOTHING_TO_RESTORE = "There is nothing to restore."

    /** A failed restore's line: the server's words, else "nothing to restore" for its code, else the web's line. */
    fun failureText(error: Throwable): String {
        val failure = error as? ApiError ?: return RESTORE_FAILED
        failure.serverMessage?.let { return it }
        return if (failure.code == "not_scheduled") NOTHING_TO_RESTORE else RESTORE_FAILED
    }
}

/** The Account page's section and dialog. */
class DeleteContentModel(private val app: AppState, private val now: () -> Instant = { Instant.now() }) {
    data class State(
        /** The username typed into the dialog. */
        val typed: String = "",
        /** The deletion request is under way ("Deleting…"). */
        val busy: Boolean = false,
        /** Why the request failed, shown in the dialog. */
        val error: String? = null,
        /** "Restore my content" is under way ("Restoring…"). */
        val restoring: Boolean = false,
        /** The line under the section (web `deletionMsg`). */
        val message: AccountModel.Message? = null,
        /**
         * The request was accepted: the dialog closes. Kept here, not in the
         * sheet, so it closes even when the screen was made again (a rotation)
         * while the request ran in the session's scope.
         */
        val closeDialog: Boolean = false,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    val deletion: DataDeletionStatus? get() = DataDeletionStatus.from(app.user.value?.dataDeletion)

    /** Offered when the server sends the state (every server since #268). */
    val isAvailable: Boolean get() = deletion != null
    val username: String get() = app.user.value?.username.orEmpty()

    /** The grace period (the web's `grace_days || 30`). */
    val days: Int get() = deletion?.days ?: 30

    /** What the section shows (web `DeleteWritingSection`, by `status`). */
    sealed interface Section {
        /** Hidden, restorable until [until]; [newWriting]: written or saved since, so it is offered again. */
        data class Restorable(val until: Instant?, val newWriting: Boolean) : Section
        /** Waits, and cannot be restored. */
        data class Scheduled(val on: Instant?) : Section
        data object Running : Section
        data object Failed : Section
        /** Nothing waits (never asked, or a deletion that ended): the description and "Delete all my content…". */
        data object Available : Section
        /** A status the app does not know: the title only, as on the web. */
        data object Other : Section
    }

    /**
     * Once a waiting deletion's date has come it is due: the section says it is
     * being deleted and offers no restore, until the server's state, read again
     * when Account opens, says more.
     */
    val section: Section
        get() {
            val d = deletion ?: return Section.Available
            return when (d.status) {
                "scheduled" -> when {
                    d.isDue(now()) -> Section.Running
                    d.writingRestorable -> Section.Restorable(d.purgeAt, d.newWriting)
                    else -> Section.Scheduled(d.purgeAt)
                }
                "running" -> Section.Running
                "failed" -> Section.Failed
                null, "done" -> Section.Available
                else -> Section.Other
            }
        }

    /** Written or saved since the content was deleted (Peter, 2026-10-15). */
    val deleteAgainText: String
        get() = "Since your content was deleted, you have written or saved more. It stays, unless you delete all your " +
            "content again. Then everything is deleted forever on one date, $days days after you ask again, " +
            "and you can restore all of it until then."

    /** After a deletion that ended: when, and what became of X. */
    val doneText: String?
        get() {
            val d = deletion ?: return null
            if (d.status != "done") return null
            var text = "Your content was deleted forever on ${formatDate(d.finishedAt)}."
            if (d.xConnectionRemoved) {
                text += " Loore no longer keeps your X connection and asked X to remove its access. If X still lists " +
                    "Loore, remove it yourself: " + AccountDeletionTexts.X_REMOVE_ACCESS_STEPS
            }
            return text
        }

    val descriptionText: String
        get() = "Deletes everything you have written or recorded in Loore, and what Loore made from it: the AI's replies, " +
            "your profile, intentions and other documents, saved references and imports. Your account, username " +
            "and settings stay. You can restore your content safely within $days days. After that it is " +
            "deleted forever."

    // Dialog

    /** The date of a deletion that waits now (the web's `waitingUntil`): asking again deletes on one new date. */
    val waitingUntil: Instant? get() = deletion?.takeIf { it.restorable(now()) }?.purgeAt
    val again: Boolean get() = waitingUntil != null

    /** The day the content is deleted forever if the user confirms now. */
    val deletionDate: String get() = formatDate(AccountDeletionTexts.dateAfter(days, now()))

    /** The dialog's paragraphs before the username field (web `DeleteWritingDialog`). */
    val dialogParagraphs: List<String>
        get() {
            val date = deletionDate
            val paragraphs = mutableListOf(
                (if (again) "Loore will also delete all the content added to your account since your content was deleted: "
                else "Loore will delete all the content in your account: ") +
                    "your entries and recordings, the AI's replies to you, your profile, intentions, memory and other " +
                    "documents, your todo list, drafts, shares, saved references and imports.",
                "Your account stays. You can still sign in, and your username and settings are kept. If other people " +
                    "replied to your entries, their replies stay and your entry shows as deleted. Loore keeps a record " +
                    "of what your AI use cost, without your name.",
            )
            if (again) {
                val oldDate = formatDate(waitingUntil)
                val instead = if (oldDate.isNotEmpty() && oldDate != date) ", instead of $oldDate" else ""
                paragraphs += "It disappears at once, for you and for everyone else. The deletion of your earlier " +
                    "content moves to the same date: everything is then deleted forever on $date$instead. Until " +
                    "then you can restore all of it safely, on the Account page. What you write from now on stays."
            } else {
                paragraphs += "It disappears at once, for you and for everyone else. If you change your mind, you " +
                    "can restore your content safely within $days days, until $date, on the Account page. After " +
                    "that it is deleted forever. What you write from now on stays."
            }
            if (deletion?.xConnected == true) {
                paragraphs += "Loore also forgets your X connection for bookmarks and removes its access on X, at " +
                    "once. A restore brings back your saved bookmarks, not the connection: you can connect X again on " +
                    "the References page. If X still lists Loore afterwards, remove it yourself: " +
                    AccountDeletionTexts.X_REMOVE_ACCESS_STEPS
            }
            return paragraphs
        }

    val confirmTitle: String get() = if (_state.value.busy) "Deleting…" else "Delete all my content"

    val confirmSubtitle: String
        get() = if (again) "You can restore all of it until $deletionDate." else "You can restore it until $deletionDate."

    /**
     * The typed username matches the account's (the web's
     * `typed.trim().toLowerCase() === username.toLowerCase()`; as on the
     * iPhone, an empty username never matches).
     */
    val matches: Boolean get() = matches(_state.value.typed, username)
    val canConfirm: Boolean get() = matches && !_state.value.busy

    fun setTyped(value: String) = _state.update { it.copy(typed = value) }

    /** The dialog opens empty, and the section's last line goes (web `onOpen`). */
    fun dialogOpened() = _state.update { it.copy(typed = "", error = null, message = null, closeDialog = false) }

    /** The sheet has closed after an accepted request. */
    fun dialogClosed() = _state.update { it.copy(closeDialog = false) }

    /** `GET /api/account/data` when Account opens: whether something was written since may be stale. */
    suspend fun refresh() = app.refreshDataDeletion()

    /**
     * `DELETE /api/account/data {"confirm": "<username>"}`, one request. Nothing
     * is sent until the username matches. On success the section shows the
     * server's state, the user is read again and the screens' lists follow. A
     * failure shows the server's words, else the web's line ("nothing was
     * deleted"), in the dialog, and changes nothing; when the earlier deletion
     * has started meanwhile, the user is read again so the section says so.
     * Returns true when the dialog should close.
     */
    suspend fun requestDeletion(): Boolean {
        if (!canConfirm) return false
        val wasAgain = again
        val typed = JsText.trim(_state.value.typed)
        _state.update { it.copy(busy = true, error = null) }
        try {
            val request = ApiRequest.json("DELETE", ApiPath.ACCOUNT_DATA, buildJsonObject { put("confirm", typed) })
            val status = try {
                app.forThisSignIn({ app.api.send(request) { it } }, app::applyDataDeletion)
            } catch (e: ApiError.Decoding) {
                // Accepted (a 2xx) with an answer the app cannot read: the content is hidden; read the state.
                null
            }
            // The server's answer is applied whenever it arrives (the request runs in the session's scope).
            if (status == null) app.refreshDataDeletion()
            val purgeAt = DataDeletionStatus.from(app.user.value?.dataDeletion)?.purgeAt
            val message = if (wasAgain && purgeAt != null) {
                AccountModel.Message(
                    AccountModel.Kind.SUCCESS,
                    "What you wrote since is deleted too. You can restore all of it until ${formatDate(purgeAt)}.",
                )
            } else {
                null
            }
            _state.update { it.copy(message = message, closeDialog = true) }
            app.contentChanged()
            app.reloadUserLater()
            return true
        } catch (e: ApiError) {
            if (e.code == "already_running") app.reloadUserLater()
            _state.update { it.copy(error = e.serverMessage ?: DELETE_FAILED) }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(error = DELETE_FAILED) }
        } finally {
            // Every outcome, a cancelled request included: the sheet never stays on "Deleting…".
            _state.update { it.copy(busy = false) }
        }
        return false
    }

    /** "Restore my content" (web `restoreDeletedWriting`); a refused restore has read the state again. */
    suspend fun restore() {
        if (_state.value.restoring) return
        _state.update { it.copy(restoring = true, message = null) }
        try {
            ContentDeletion.restore(app)
            _state.update { it.copy(message = AccountModel.Message(AccountModel.Kind.SUCCESS, RESTORED_TEXT)) }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(message = AccountModel.Message(AccountModel.Kind.ERROR, ContentDeletion.failureText(e))) }
        } finally {
            _state.update { it.copy(restoring = false) }
        }
    }

    companion object {
        const val DELETED_LEAD = "Your content is deleted."
        const val RUNNING_TEXT = "Your content is being deleted forever now. This can take a few minutes."
        const val FAILED_TEXT = "Deleting your content did not finish. We have been told and will complete it."

        /** The web's line when the server gives no words: nothing was deleted. */
        const val DELETE_FAILED = "Could not delete your content. Please try again."
        const val RESTORED_TEXT = "Your content is restored."

        fun restorableText(until: Instant?) =
            "You can restore it safely until ${formatDate(until)}. After that it is deleted forever. " +
                "What you write from now on stays."

        fun scheduledText(on: Instant?) = "Your content will be deleted forever on ${formatDate(on)}."

        fun matches(typed: String, username: String): Boolean =
            username.isNotEmpty() && JsText.trim(typed).lowercase() == username.lowercase()

        /** "November 5, 2026" (the deletion pages' dates). */
        fun formatDate(instant: Instant?): String = AccountRestoreModel.formatDate(instant)
    }
}

/**
 * While a deletion waits or runs, every page but Account says so at its top
 * (web `DataDeletionBanner`): an uppercase label, the sentence, and "Restore
 * my content" while it can be restored. Not on Account, whose section says
 * the same with the same button.
 */
object DataDeletionNotice {
    /** Whether a page shows it ([onAccount]: the Account page). */
    fun shows(deletion: DataDeletionStatus?, onAccount: Boolean): Boolean = deletion?.isPending == true && !onAccount

    /** Running, or waiting past its date (due: the server starts it): no restore offered. */
    fun isDeleting(deletion: DataDeletionStatus, now: Instant): Boolean = deletion.status == "running" || deletion.isDue(now)

    /** When the bar shows a deletion that is due or running, the state is read again: it may have finished. */
    fun readsAgain(deletion: DataDeletionStatus, now: Instant): Boolean = isDeleting(deletion, now)

    fun offersRestore(deletion: DataDeletionStatus, now: Instant): Boolean = deletion.restorable(now)

    fun label(deletion: DataDeletionStatus, now: Instant = Instant.now()): String =
        if (isDeleting(deletion, now)) "DELETING YOUR CONTENT" else "CONTENT DELETED"

    fun text(deletion: DataDeletionStatus, now: Instant = Instant.now()): String {
        if (isDeleting(deletion, now)) return "Your content is being deleted forever now."
        val date = DeleteContentModel.formatDate(deletion.purgeAt)
        if (deletion.writingRestorable) return "You can restore your content safely until $date. After that it is deleted forever."
        return "Your content will be deleted forever on $date."
    }
}
