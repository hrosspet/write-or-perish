package org.loore.core.model

import org.loore.core.json.boolValue
import org.loore.core.json.intValue
import org.loore.core.json.stringValue
import org.loore.core.net.ServerErrorBody
import java.net.URI
import java.time.Instant

/**
 * A sign-in the server refused because its account is deleted (#777): the
 * 401 says which account and until when it can be restored.
 */
data class DeletedAccount(
    val account: Int,
    /** When the deletion happens, at the end of the 30 days (null: not known). */
    val deleteOn: Instant?,
    /** False once nothing brings the account back. */
    val restorable: Boolean,
) {
    /**
     * When this account's recordings that never reached the server leave the
     * phone (#777): on the deletion's date while it can be restored, at once
     * when nothing brings it back; null when the date is not known.
     */
    val audioRemovedAt: Instant? get() = if (restorable) deleteOn else Instant.EPOCH

    companion object {
        /** The 401's `code` for a sign-in whose account is deleted. */
        const val CODE = "account_deleted"

        /** From a 401's body: null for any other 401. */
        fun from(body: ServerErrorBody?): DeletedAccount? {
            if (body == null || body.code != CODE) return null
            val account = body.extra["user_id"]?.intValue ?: return null
            return DeletedAccount(
                account = account,
                deleteOn = body.extra["delete_on"]?.stringValue?.let(LooreDate::parse),
                restorable = body.extra["restorable"]?.boolValue ?: true,
            )
        }
    }
}

object AccountDeletion {
    /** Where a sign-in into a deleted account lands: the restore question, not a sign-in. */
    const val RESTORE_PATH = "/account-restore"

    /** True when a sign-in's landing (a path or a frontend URL) is the restore page. */
    fun isRestoreLanding(landing: String?): Boolean {
        if (landing == null) return false
        val path = runCatching { URI(landing).path }.getOrNull() ?: return false
        return path == RESTORE_PATH
    }
}
