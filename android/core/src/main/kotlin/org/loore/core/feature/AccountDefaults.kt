package org.loore.core.feature

import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel

/**
 * The account's Default privacy and Default AI usage, which a new entry starts
 * with. They can change on another device, so the app reads them again when it
 * comes back to the front and when a new entry's form opens (A.254;
 * `AppState.refreshAccountDefaults`; web `utils/accountDefaults.js`).
 */
data class AccountDefaults(val privacy: PrivacyLevel, val aiUsage: AIUsage) {
    /**
     * What an open form shows of the settings nobody has picked in it, now that
     * these are the account's: these. A form that holds something ([isHeld]:
     * text, a recording) had [shown] with it, and takes of these only what is
     * stricter; it never becomes more open by itself.
     */
    fun followedBy(shown: AccountDefaults, isHeld: Boolean): AccountDefaults = if (!isHeld) this else AccountDefaults(
        if (privacy.openness < shown.privacy.openness) privacy else shown.privacy,
        if (aiUsage.openness < shown.aiUsage.openness) aiUsage else shown.aiUsage,
    )

    companion object {
        /** Openings of a new entry's form or of Voice read the account at most once in this time; a return to the app always does. */
        const val READ_EVERY_MS = 30_000L

        /** Whether it may be read at [now], having been read at [last]; a clock set back doesn't hold it up. */
        fun isDue(last: Long?, now: Long): Boolean = last == null || now < last || now - last >= READ_EVERY_MS
    }
}
