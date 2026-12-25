package org.loore.core.feature

/**
 * Write New Entry, opened by the Log's plus for everyone (Peter,
 * 2026-12-11; it was a craft-mode row in More before).
 *
 * With craft mode on the form is the one More opened: the privacy and AI
 * usage selectors and the Agentic Reply and Auto-generate toggles. With
 * craft mode off it shows none of the four (the two selectors only for a
 * draft that brings a setting: A.245) and sends what they would show:
 * the same [NodeFormModel] fills them in either way (the account's default
 * privacy and AI usage, never the last entry's: Peter, 2026-12-14; the
 * stored Agentic Reply and Auto-generate choices, else on), and its send
 * reads that state, not whether the controls are on screen.
 */
object WriteNewEntry {
    const val TITLE = "Write New Entry"

    /** The Log's plus (its content description). */
    const val ACTION_LABEL = "Write new entry"

    fun config(craftMode: Boolean) = NodeFormConfig(
        parentId = null,
        allowAgenticPrompt = true,
        hidePowerFeatures = !craftMode,
    )

    /** One kept form per variant: a form made for one craft-mode setting is never reused for the other. */
    fun formKey(craftMode: Boolean) = if (craftMode) "write-new-entry" else "write-new-entry/simple"
}
