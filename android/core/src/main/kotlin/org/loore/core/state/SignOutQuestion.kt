package org.loore.core.state

/**
 * The sign-out question (#763; port of the iPhone's `SignOutQuestion`): a
 * sign-out the person asks for deletes their recorded audio that has not
 * reached Loore, so every sign-out button asks first when this phone holds
 * such audio ([AppState.signOutQuestion]). "Stay signed in" keeps it and it
 * uploads when the phone is back online.
 */
data class SignOutQuestion(
    val title: String,
    val message: String?,
    val confirm: String,
    val cancel: String,
) {
    companion object {
        val SIGN_OUT = SignOutQuestion(
            title = "Sign out of Loore?",
            message = "Some audio you recorded hasn't reached Loore yet. Signing out deletes it from this phone. " +
                "If you stay signed in, it uploads when you're back online.",
            confirm = "Sign out and delete it",
            cancel = "Stay signed in",
        )

        /**
         * Where the account could not be loaded ("can't reach Loore"): the
         * sign-out deletes the unsent audio of every account on this phone.
         */
        val EVERY_ACCOUNT = SignOutQuestion(
            title = "Sign out of Loore?",
            message = "This phone holds recorded audio that hasn't reached Loore yet. Signing out deletes all of it " +
                "from this phone, for every account that recorded on it. If you stay signed in, your account's audio " +
                "uploads once Loore can be reached.",
            confirm = "Sign out and delete it all",
            cancel = "Stay signed in",
        )

        /** The More screen's and the waiting page's Logout, in their words. */
        val LOG_OUT = SignOutQuestion(
            title = "Log out of Loore?",
            message = "Some audio you recorded hasn't reached Loore yet. Logging out deletes it from this phone. " +
                "If you stay logged in, it uploads when you're back online.",
            confirm = "Log out and delete it",
            cancel = "Stay logged in",
        )

        /**
         * The More screen's Logout while a recording runs (#768): [AppState.signOut] stops it, and for
         * a few seconds sends it and what waits of earlier ones.
         */
        val WHILE_RECORDING = SignOutQuestion(
            title = "Log out of Loore?",
            message = "You are recording. Logging out stops the recording and sends what you have said to Loore, where you " +
                "find it when you log in again. Anything that hasn't reached Loore after a few seconds is deleted from this " +
                "phone, also from earlier recordings.",
            confirm = "Stop and log out",
            cancel = "Stay logged in",
        )

        /** Logout's plain question, when nothing unsent is on this phone. */
        val PLAIN_LOG_OUT = SignOutQuestion(title = "Log out of Loore?", message = null, confirm = "Logout", cancel = "Cancel")
    }
}
