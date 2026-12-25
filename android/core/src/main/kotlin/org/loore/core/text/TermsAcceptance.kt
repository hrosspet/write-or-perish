package org.loore.core.text

import org.loore.core.net.ApiError

/**
 * What "I Agree" can run into (#440; the iPhone's `TermsAcceptance`). The
 * server records only the version it considers current; a build that bundles
 * older Terms gets 409 `terms_version_mismatch` and is asked to update.
 */
object TermsAcceptance {
    const val MISMATCH_CODE = "terms_version_mismatch"

    fun isOutdated(error: Throwable): Boolean =
        error is ApiError && error.status == 409 && error.body?.error == MISMATCH_CODE

    /** An account on the waiting list (not [approved]) can't export, and has no button for it. */
    fun outdatedMessage(approved: Boolean): String = "These Terms are older than Loore's current ones, so they can't be " +
        "accepted here. Update Loore to read and accept the new Terms. Until then you can still " +
        (if (approved) "export your data, delete your account or sign out below." else "delete your account or sign out below.")
    const val FAILED_MESSAGE = "Error accepting terms. Please try again."

    /** Above the ways out below "I Agree" (Terms §13), in the web's words; an account on the waiting list can't export. */
    fun notReady(approved: Boolean): String =
        if (approved) "Not ready to agree? You can take your writing with you, delete your account, or sign out, without agreeing."
        else "Not ready to agree? You can delete your account or sign out, without agreeing."
}
