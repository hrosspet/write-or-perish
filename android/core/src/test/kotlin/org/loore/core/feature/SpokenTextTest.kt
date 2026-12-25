package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Test

/** What a person writes in the box while a recording's text comes in stays; the recording's goes after it (`SpokenTextTests.swift`). */
class SpokenTextTest {
    @Test
    fun theRecordingsTextFollowsWhatStoodInTheBox() {
        val empty = SpokenText("")
        assertEquals("One.", empty.put("One.", ""))
        assertEquals("One. Two.", empty.put("One. Two.", "One."))

        val typed = SpokenText("Typed.")
        assertEquals("Typed.", typed.put("", "Typed."))
        assertEquals("Typed.\n\nOne.", typed.put("One.", "Typed."))
        assertEquals("Typed.\n\nOne. Two.", typed.put("One. Two.", "Typed.\n\nOne."))
    }

    /** Untouched, the box shows the newest text, whatever changed in it. */
    @Test
    fun anUntouchedBoxShowsTheTextAsItIsNow() {
        val text = SpokenText("")
        assertEquals("One three", text.put("One three", ""))
        assertEquals("One two three", text.put("One two three", "One three"))
        assertEquals("Another", text.put("Another", "One two three"))
    }

    @Test
    fun whatIsTypedMeanwhileStaysAndTheNextPieceComesAfterIt() {
        val text = SpokenText("")
        text.put("One.", "")
        assertEquals("One. Ask Jana.\n\nTwo.", text.put("One. Two.", "One. Ask Jana."))
        assertEquals("One. Ask Jana.\n\nTwo. Three.", text.put("One. Two. Three.", "One. Ask Jana.\n\nTwo."))
        // And once more.
        assertEquals(
            "One. Ask Jana.\n\nTwo. Three. Tomorrow.\n\nFour.",
            text.put("One. Two. Three. Four.", "One. Ask Jana.\n\nTwo. Three. Tomorrow. "),
        )
    }

    @Test
    fun typedBeforeTheFirstPiece() {
        val text = SpokenText("")
        assertEquals("Typed.\n\nOne.", text.put("One.", "Typed."))
        assertEquals("Typed.\n\nOne. Two.", text.put("One. Two.", "Typed.\n\nOne."))
    }

    /** A word corrected further up: the sentence goes on without a break. */
    @Test
    fun aCorrectedWordStays() {
        val text = SpokenText("")
        text.put("I met Yana at the old mill and", "")
        assertEquals(
            "I met Jana at the old mill and we talked",
            text.put("I met Yana at the old mill and we talked", "I met Jana at the old mill and"),
        )
        assertEquals(
            "I met Jana at the old mill and we talked.\nLater",
            text.put("I met Yana at the old mill and we talked.\nLater", "I met Jana at the old mill and we talked"),
        )
    }

    /** Emptied, by hand or with "Discard draft": only what comes from then on. */
    @Test
    fun anEmptiedBoxGetsOnlyWhatIsNew() {
        val text = SpokenText("Typed.")
        text.put("One.", "Typed.")
        assertEquals("Two.", text.put("One. Two.", ""))
    }

    /** "Discard draft" while it records: what was written goes, what was said so far stays. */
    @Test
    fun discardedIsOnlyWhatWasWritten() {
        val text = SpokenText("Typed.")
        text.put("One.", "Typed.")
        text.put("One. Two.", "Typed.\n\nOne. And typed.")
        assertEquals("One. Two.", text.discardWritten())
        assertEquals("One. Two. Three.", text.put("One. Two. Three.", "One. Two."))
        assertEquals("", SpokenText("Typed.").discardWritten())
    }

    /** The last answer has nothing new. */
    @Test
    fun nothingNewLeavesTheBoxAsItIs() {
        val text = SpokenText("")
        text.put("One.", "")
        assertEquals("One. Typed.  ", text.put("One.", "One. Typed.  "))
    }

    /** A piece from the middle that came late goes after a changed box, and nothing is there twice. */
    @Test
    fun aLatePieceComesAfterAChangedBox() {
        val text = SpokenText("")
        text.put("One. Three.", "")
        assertEquals("One. Three. Typed.\n\nTwo.", text.put("One. Two. Three.", "One. Three. Typed."))
        assertEquals("One. Three. Typed.\n\nTwo. Four.", text.put("One. Two. Three. Four.", "One. Three. Typed.\n\nTwo."))
    }

    /** Words in the place of a note that they were missing, or put differently: rather twice than lost. */
    @Test
    fun wordsInThePlaceOfOthersAreAdded() {
        val noted = SpokenText("")
        noted.put("One. [missing] Three.", "")
        assertEquals("One. [missing] Three. Typed.\n\nTwo.", noted.put("One. Two. Three.", "One. [missing] Three. Typed."))
        val changed = SpokenText("")
        changed.put("One. To. Three.", "")
        assertEquals("One. To. Three. Typed.\n\nTwo. Three. Four.", changed.put("One. Two. Three. Four.", "One. To. Three. Typed."))
    }

    /** The recording goes on elsewhere after all: the box is as the person last left it. */
    @Test
    fun theBoxWithoutTheRecording() {
        val text = SpokenText("Typed.")
        assertEquals("Typed.", text.without("Typed."))
        text.put("One.", "Typed.")
        assertEquals("Typed.", text.without("Typed.\n\nOne."))
        // Written on in it: nothing of that goes.
        assertEquals("Typed.\n\nOne. Ask Jana.", text.without("Typed.\n\nOne. Ask Jana."))
        text.put("One. Two.", "Typed.\n\nOne. Ask Jana.")
        assertEquals("Typed.\n\nOne. Ask Jana.", text.without("Typed.\n\nOne. Ask Jana.\n\nTwo."))
    }
}
