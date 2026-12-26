package org.loore.core.state

/** What this phone holds that Loore doesn't have yet: recorded audio (#763), text written in a form (A.246). */
enum class UnsentHere {
    AUDIO, TEXT, BOTH;

    internal val notThere: String
        get() = when (this) {
            AUDIO -> "Some audio you recorded hasn't reached Loore yet."
            TEXT -> "Some text you wrote hasn't reached Loore yet."
            BOTH -> "Some of your text and audio hasn't reached Loore yet."
        }

    internal val isSent: String
        get() = if (this == AUDIO) "it uploads when you're back online." else "it is saved when you're back online."
}

/**
 * The sign-out question (#763, A.246; port of the iPhone's `SignOutQuestion`):
 * a sign-out the person asks for deletes their recorded audio and their text
 * that have not reached Loore, so every sign-out button asks first when this
 * phone holds such ([AppState.signOutQuestion]). "Stay signed in" keeps it and
 * it is sent when the phone is back online.
 */
data class SignOutQuestion(
    val title: String,
    val message: String?,
    val confirm: String,
    val cancel: String,
) {
    companion object {
        fun signOut(unsent: UnsentHere) = SignOutQuestion(
            title = "Sign out of Loore?",
            message = "${unsent.notThere} Signing out deletes it from this phone. If you stay signed in, ${unsent.isSent}",
            confirm = "Sign out and delete it",
            cancel = "Stay signed in",
        )

        /**
         * Where the account could not be loaded ("can't reach Loore"): the
         * sign-out deletes what this phone holds of every account.
         */
        fun everyAccount(unsent: UnsentHere): SignOutQuestion {
            val (what, who, isSent) = when (unsent) {
                UnsentHere.AUDIO -> Triple("recorded audio that hasn't", "recorded on it", "your account's audio uploads")
                UnsentHere.TEXT -> Triple("text that hasn't", "wrote on it", "your account's text is saved")
                UnsentHere.BOTH -> Triple("text and recorded audio that haven't", "used it", "what is your account's is saved")
            }
            return SignOutQuestion(
                title = "Sign out of Loore?",
                message = "This phone holds $what reached Loore yet. Signing out deletes all of it from this phone, for every " +
                    "account that $who. If you stay signed in, $isSent once Loore can be reached.",
                confirm = "Sign out and delete it all",
                cancel = "Stay signed in",
            )
        }

        /** The More screen's and the waiting page's Logout, in their words. */
        fun logOut(unsent: UnsentHere) = SignOutQuestion(
            title = "Log out of Loore?",
            message = "${unsent.notThere} Logging out deletes it from this phone. If you stay logged in, ${unsent.isSent}",
            confirm = "Log out and delete it",
            cancel = "Stay logged in",
        )

        /**
         * The More screen's Logout while a recording runs (#768): [AppState.signOut] stops it, and for
         * a few seconds sends it and what waits of earlier ones.
         */
        fun whileRecording(unsent: UnsentHere) = SignOutQuestion(
            title = "Log out of Loore?",
            message = "You are recording. Logging out stops the recording and sends what you have said to Loore, where you " +
                "find it when you log in again. Anything that hasn't reached Loore after a few seconds is deleted from this " +
                "phone, also ${if (unsent == UnsentHere.AUDIO) "" else "text you wrote and what is left "}from earlier recordings.",
            confirm = "Stop and log out",
            cancel = "Stay logged in",
        )

        val SIGN_OUT = signOut(UnsentHere.AUDIO)
        val EVERY_ACCOUNT = everyAccount(UnsentHere.AUDIO)
        val LOG_OUT = logOut(UnsentHere.AUDIO)
        val WHILE_RECORDING = whileRecording(UnsentHere.AUDIO)

        /** Logout's plain question, when nothing unsent is on this phone. */
        val PLAIN_LOG_OUT = SignOutQuestion(title = "Log out of Loore?", message = null, confirm = "Logout", cancel = "Cancel")

        /** Every question there is: a screen keeps an open one by its place here. */
        val ALL: List<SignOutQuestion> =
            (UnsentHere.entries.flatMap { listOf(signOut(it), everyAccount(it), logOut(it), whileRecording(it)) } + PLAIN_LOG_OUT).distinct()
    }
}
