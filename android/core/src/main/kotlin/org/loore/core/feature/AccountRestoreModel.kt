package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat
import java.time.Instant
import java.time.ZoneId

/** `GET /api/account/restore`: the account a sign-in reached in its deletion grace period. */
data class RestoreOffer(
    val username: String,
    val deleteOn: Instant?,
    val restorable: Boolean,
    /** The deletion replaced a "Delete all my content": a restore brings it back too (#268). */
    val writingComesBack: Boolean = false,
    val userId: Int? = null,
) {
    /** What the offer says about the account, for its recordings that wait on this phone (#777). */
    val deletedAccount: DeletedAccount? get() = userId?.let { DeletedAccount(it, deleteOn, restorable) }
}

/**
 * The restore question after a sign-in into a deleted account (port of
 * `AccountRestoreModel`, #269): restore it (a sign-in, as after any) or keep
 * it deleted.
 */
class AccountRestoreModel(private val app: AppState) {
    sealed interface Status {
        data object Loading : Status
        data class Offer(val offer: RestoreOffer) : Status
        /** No restore question in the session (expired, or never asked). */
        data object None : Status
        data object Declined : Status
    }

    data class State(val status: Status = Status.Loading, val busy: Boolean = false, val error: String? = null) {
        val heading: String
            get() = when (status) {
                Status.Loading -> "One moment"
                Status.Declined -> "Your account stays deleted"
                Status.None -> "Nothing to restore here"
                is Status.Offer -> if (status.offer.restorable) "Restore your account?" else "Your account is being deleted"
            }

        val message: String
            get() = when (status) {
                Status.Loading -> ""
                Status.Declined -> "You are signed out. Nothing else changes."
                Status.None -> "Sign in again to see your account's options."
                is Status.Offer -> {
                    val offer = status.offer
                    if (!offer.restorable) {
                        "The deletion of @${offer.username} has started and cannot be undone."
                    } else {
                        val message = "You deleted @${offer.username}. You can restore it until ${formatDate(offer.deleteOn)}; " +
                            "after that it is deleted forever, with everything in it. Restore it to keep using Loore, or keep it deleted."
                        if (offer.writingComesBack) "$message Restoring it also brings back the content you deleted." else message
                    }
                }
            }
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    suspend fun load() {
        _state.value = try {
            val offer = app.api.get(ApiPath.ACCOUNT_RESTORE) {
                RestoreOffer(
                    it.string("username", ""), it.instant("delete_on"), it.bool("restorable", true), it.bool("writing_comes_back", false),
                    it.int("user_id"),
                )
            }
            // Recordings of this account that wait on this phone stay only while it can be
            // restored; "Restore my account" signs in and sends them (#777).
            offer.deletedAccount?.let { app.recordingHooks?.accountDeleted(it) }
            State(Status.Offer(offer))
        } catch (e: ApiError) {
            // The web: any failure means there is nothing to restore here.
            State(Status.None)
        }
    }

    /** Restores the account; on success the app signs in as after any sign-in. */
    suspend fun restore() {
        if (_state.value.busy) return
        _state.value = _state.value.copy(busy = true, error = null)
        try {
            app.api.post(ApiPath.ACCOUNT_RESTORE) { it.int("user_id") }
            _state.value = _state.value.copy(busy = false)
            app.auth.captureCookies()
            app.signInCompleted()
        } catch (e: ApiError) {
            _state.value = if (e.code == "no_offer") {
                State(Status.None)
            } else {
                _state.value.copy(busy = false, error = e.serverMessage ?: RESTORE_FAILED)
            }
        }
    }

    /** Keeps the account deleted; a failed call changes nothing (the offer expires on its own). */
    suspend fun keepDeleted() {
        if (_state.value.busy) return
        _state.value = _state.value.copy(busy = true)
        try {
            app.api.post(ApiPath.ACCOUNT_RESTORE_DECLINE) { it }
        } catch (_: ApiError) {
        }
        _state.value = State(Status.Declined)
    }

    companion object {
        const val RESTORE_FAILED = "Could not restore the account. Please try again."

        /**
         * "November 5, 2026", in the phone's time zone: the web's
         * `formatDeletionDate` in an en-US browser, month first as every
         * date in words (Peter, 2026-12-14). It said "5 November 2026" from
         * the Beta walk of 2026-12-12 until then.
         */
        fun formatDate(instant: Instant?, zone: ZoneId = ZoneId.systemDefault()): String =
            instant?.let { LooreDateFormat.longDay(it, zone) } ?: ""

        /** The page after the person's own deletion was scheduled. */
        fun deletedMessage(deleteOn: Instant?): String {
            val date = formatDate(deleteOn)
            val whenText = if (date.isEmpty()) {
                "If you change your mind, you can still restore it by signing in within 30 days;"
            } else {
                "If you change your mind, you can still restore it by signing in until $date;"
            }
            return "You are signed out. $whenText after that it is deleted forever, with everything in it."
        }
    }
}
