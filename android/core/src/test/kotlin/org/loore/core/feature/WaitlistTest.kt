package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import org.loore.core.model.CurrentUser

/**
 * The waiting list's words (Peter, 2026-12-14; the web's PR 883): nothing about
 * an opening date, how long it takes, or a trial, and no "You're part of this now."
 */
class WaitlistTest {
    private fun user(email: String?, pending: String? = null) =
        CurrentUser(id = 5, approved = false, termsUpToDate = true, email = email, pendingEmail = pending)

    @Test
    fun withAnAddressLooreWillWrite() {
        assertEquals("You are on the waiting list", WaitlistText.TITLE)
        assertEquals(
            "Loore is open by invitation for now. We will write to you when a place opens.",
            WaitlistText.body(user("me@example.com")),
        )
    }

    /** No address (an X sign-in without one), an empty one, or one still pending: sign in again later. */
    @Test
    fun withoutAnAddressSignInAgainLater() {
        for (u in listOf(user(null), user(""), user("  "), user(null, pending = "me@example.com"), null)) {
            assertEquals(
                "Loore is open by invitation for now. Sign in again later to see whether a place has opened.",
                WaitlistText.body(u),
            )
        }
    }

    @Test
    fun noDateNoWaitNoTrial() {
        for (text in listOf(WaitlistText.TITLE, WaitlistText.body(user("me@example.com")), WaitlistText.body(user(null)))) {
            for (word in listOf("part of this now", "shouldn't be long", "trial", "Alpha", "December", "opens on")) {
                assertFalse("$text says $word", text.contains(word, ignoreCase = true))
            }
        }
    }
}
