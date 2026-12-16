package org.loore.core.feature

import org.loore.core.model.CurrentUser

/**
 * The waiting list's words (Peter, 2026-12-14; web `AlphaThankYouPage`'s
 * `WAITING_TITLE` and `waitingBody`, PR 883). Nothing about an opening date,
 * how long it takes, or a trial.
 */
object WaitlistText {
    const val TITLE = "You are on the waiting list"
    const val OPEN_BY_INVITATION = "Loore is open by invitation for now."
    const val WE_WILL_WRITE = "We will write to you when a place opens."

    /** No address to write to (an X sign-in without one; a pending address is not one yet). */
    const val SIGN_IN_AGAIN = "Sign in again later to see whether a place has opened."

    fun body(user: CurrentUser?): String = "$OPEN_BY_INVITATION ${if (hasEmail(user)) WE_WILL_WRITE else SIGN_IN_AGAIN}"

    /** The web's `hasEmail`: a confirmed address that is not empty. */
    fun hasEmail(user: CurrentUser?): Boolean = !user?.email.isNullOrBlank()
}
