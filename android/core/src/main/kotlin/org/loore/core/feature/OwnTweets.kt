package org.loore.core.feature

import org.loore.core.text.JsText

/**
 * "Your tweets from the Community Archive" (A.184; Peter, 2026-12-11: "we
 * need to explain the choice"): the web's words (`OwnTweetsCard.js`,
 * `ImportData.js`, `OwnTweetsChoiceDialog.js`) and the iPhone's
 * `OwnTweetsText`. Needs the server from `feat/own-tweets-from-community-archive`.
 *
 * Four sentences differ from the web's, because on Android the Community
 * Archive card is on the Import page (the web and the iPhone moved it to
 * References in #870): the card's pointer to it ([EXPLAINED_LINK]), the
 * Community Archive card's pointer back ([CA_HELP_LINK]), and the two
 * choices' second lines ([SAVE_AS_REFERENCES_SUB], [IMPORT_AS_ENTRIES_SUB]).
 */
object OwnTweets {
    const val TITLE = "Your tweets from the Community Archive"
    const val EXPLAINED_LEAD = "Bring in your own tweets as entries. Loore treats them as your writing: they shape your profile " +
        "and intentions, and the AI reads them like anything else you wrote. If you only want to search and quote them, " +
        "save them as references "

    /** Web: "on the References page" (its Community Archive card is there); on Android the card is below on this page. */
    const val EXPLAINED_LINK = "with the Community Archive card below"
    const val EXPLAINED_TAIL = " instead."

    fun source(handle: String) =
        "Loore reads the tweets of @$handle, your X account, from the open Community Archive. The archive has only what " +
            "was uploaded to it, so it may miss your newest tweets. Import Tweets below, with the archive file X lets you " +
            "download, brings in everything up to the day you downloaded it."

    const val BUTTON = "Fetch my tweets"
    const val READING = "Reading your tweets…"

    /** In the card's place when Loore knows no X account of the person's (Peter, 2026-12-11: "yes pls"). */
    const val HINT_LEAD = "Loore can bring in your tweets as entries once it knows your X account: "
    const val HINT_LINK = "connect X on your Account page"
    const val HINT_TAIL = "."

    const val FETCH_FAILED = "Could not fetch your tweets. Please try again."
    const val LOST = "Lost track of the fetch. Please try again."

    /** The Community Archive card's help (web `ExternalImport`), its last sentence pointing up this page on Android. */
    const val CA_HELP_LEAD = "Save someone's tweets from the open Community Archive, which holds the tweets of every account " +
        "that donated its archive. They are saved as references. To bring in your own tweets as your writing, use "

    /** Web: "the Import page" (link); on Android the card is at the top of this page. */
    const val CA_HELP_LINK = "“Your tweets from the Community Archive” above"
    const val CA_HELP_TAIL = "."

    /** The Community Archive card's question when the typed handle is the person's own. */
    const val CHOICE_TITLE = "These are your own tweets"
    const val CHOICE_TEXT = "As references, Loore can search and quote them, and they stay out of your profile. " +
        "As entries, on the Import page, they also shape your profile and intentions."
    const val SAVE_AS_REFERENCES = "Save as references"

    /** Web: "Loore saves them on this page." (References); on Android they are listed on References, not here. */
    const val SAVE_AS_REFERENCES_SUB = "Loore saves them as references."
    const val IMPORT_AS_ENTRIES = "Import as entries"

    /** Web: "Opens the Import page, where you confirm the import."; on Android that card is on this page. */
    const val IMPORT_AS_ENTRIES_SUB = "Goes to the card at the top of this page, where you confirm the import."

    /** What the Import screen shows above the file importers. */
    sealed interface Offer {
        data class Card(val handle: String) : Offer
        data object Hint : Offer
        data object Nothing : Offer
    }

    /** The card for a known X account, else (a signed-in account) the line pointing to Connect X. */
    fun offer(handle: String?, signedIn: Boolean): Offer = when {
        !signedIn -> Offer.Nothing
        !handle.isNullOrEmpty() -> Offer.Card(handle)
        else -> Offer.Hint
    }

    /** A handle as typed or stored, compared without one leading "@" and case (web `sameHandle`). */
    fun sameHandle(a: String?, b: String?): Boolean {
        fun clean(s: String?): String? {
            val t = JsText.trim(s ?: return null).removePrefix("@")
            return t.takeIf { it.isNotEmpty() }?.lowercase()
        }
        val x = clean(a) ?: return false
        val y = clean(b) ?: return false
        return x == y
    }
}
