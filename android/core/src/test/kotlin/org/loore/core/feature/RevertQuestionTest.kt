package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.Instant
import java.time.ZoneOffset

/** The words asked before "Revert to this version" (#893): the web's. */
class RevertQuestionTest {
    private val now = Instant.parse("2026-12-23T12:00:00Z")

    private fun question(version: VersionSummary, name: String) =
        RevertQuestion.of(version, name, "Todo History", now = now, zone = ZoneOffset.UTC)

    @Test
    fun theQuestionNamesTheVersionItsDateAndWhereTheCurrentTextStays() {
        val asked = question(VersionSummary(VersionId.Row(20), 2, Instant.parse("2026-12-03T09:00:00Z")), "todo list")
        assertEquals("Revert to v2 from Dec 3, 2026?", asked.title)
        assertEquals("It replaces your current todo list. The current text stays in the Todo History.", asked.message)
        assertEquals("Revert", RevertQuestion.CONFIRM)
        assertEquals("Cancel", RevertQuestion.CANCEL)
    }

    @Test
    fun looresDefaultTextHasNoDate() {
        assertEquals("Revert to Loore's default text?", question(VersionSummary(VersionId.FileDefault, 0), "prompt").title)
    }
}
