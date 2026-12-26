package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.UnsentTexts
import java.io.File
import java.nio.file.Files

/**
 * What a new entry's text was written under stays with it on this phone, in every form that takes it, also after a
 * restart (A.254, `docs/DRAFTS.md`). Nothing is saved at the server for that.
 */
class HeldDefaultsTest : DraftFormsTest() {
    private val typed = "The river was high."
    private val strict = "private" to "none"
    private val open = "public" to "chat"
    private val place = FormPlace(null, null)
    private val folder = Files.createTempDirectory("unsent-texts").toFile()
    private val notes get() = File(File(folder, "5"), "written-under")

    @Before
    fun signIn() = starts(strict)

    private fun account(defaults: Pair<String, String>, id: Int = 5) = app.useForTesting(
        USER.copy(id = id, defaultPrivacyLevel = PrivacyLevel(defaults.first), defaultAIUsage = AIUsage(defaults.second)),
    )

    /** The app starts (again), with what is on the phone; the account has these defaults by now. */
    private fun starts(defaults: Pair<String, String>, id: Int = 5) {
        val phone = UnsentTexts(folder, CoroutineScope(SupervisorJob() + Dispatchers.IO.limitedParallelism(1)))
        appEnds()
        app.unsentTexts = phone
        account(defaults, id)
        phone.signedIn(id)
        unsaved = unsaved(onPhone = phone)
    }

    private suspend fun startsAgain(defaults: Pair<String, String>, id: Int = 5) {
        // What is to be written is on the phone.
        app.unsentTexts!!.of(id)
        starts(defaults, id)
    }

    private suspend fun changedElsewhere(defaults: Pair<String, String>) {
        account(defaults)
        repeat(5) { yield() }
    }

    private suspend fun save(model: NodeFormModel) {
        model.drafts.saveSoon()
        unsaved.arrived(place)
    }

    private suspend fun written(text: String = typed): NodeFormModel = open(newEntry).also {
        it.type(text)
        save(it)
        assertEquals(listOf(text), server.texts())
    }

    private fun held(model: NodeFormModel) = model.content to model.shown

    private fun server(offline: Boolean) {
        server.isOffline = offline
        app.online.value = !offline
    }

    private fun forgetAll() {
        server(offline = false)
        listOf(server.drafts, server.entries).forEach { it.clear() }
    }

    @Test
    fun aSecondFormHoldsItToo() = test {
        for (isSaved in listOf(false, true)) {
            starts(strict)
            val first = open(newEntry)
            first.type(typed)
            if (isSaved) save(first)
            changedElsewhere(open)
            assertEquals(typed to strict, held(first))
            val second = open(newEntry)
            assertEquals("saved: $isSaved", typed to strict, held(second))
            assertTrue("so that it can be changed", second.state.value.stricterThanPage)
            // A letter in the one is in the other too, under the same.
            second.type("$typed It")
            assertEquals("saved: $isSaved", listOf("$typed It" to strict, "$typed It" to strict), listOf(first, second).map(::held))
            second.discardDraft()
            assertEquals("nothing is in it any more", open, second.shown)
            unsaved.arrived(place)
            forgetAll()
        }
    }

    @Test
    fun closedAndOpenedAgainItStays() = test {
        for (isSaved in listOf(false, true)) {
            starts(strict)
            val first = open(newEntry)
            first.type(typed)
            if (isSaved) save(first)
            changedElsewhere(open)
            first.close()
            unsaved.arrived(place)
            val again = open(newEntry)
            assertEquals("saved: $isSaved", typed to strict, held(again))
            again.discardDraft()
            assertEquals(open, again.shown)
            unsaved.arrived(place)
            forgetAll()
        }
    }

    /** The defaults were changed while the app ran, or while it didn't. */
    @Test
    fun afterARestartItStays() = test {
        for (isSaved in listOf(false, true)) for (whileOpen in listOf(false, true)) {
            val what = "saved: $isSaved, changed while open: $whileOpen"
            starts(strict)
            val first = open(newEntry)
            server(offline = !isSaved)
            first.type(typed)
            save(first)
            if (whileOpen) changedElsewhere(open)
            startsAgain(open)
            val again = open(newEntry)
            assertEquals(what, typed to strict, held(again))
            assertTrue(what, again.state.value.stricterThanPage)
            server(offline = false)
            again.type("$typed It took the bridge.")
            save(again)
            val row = server.drafts.single()
            assertEquals("$what: the draft names no choice", null to null, row.privacy to row.aiUsage)
            startsAgain(open)
            val sent = open(newEntry)
            assertEquals(what, "$typed It took the bridge." to strict, held(sent))
            send(sent).reaches(sent)
            assertEquals(what, listOf(strict), server.entries.map { it.settings })
            forgetAll()
        }
    }

    /** The text can have been sent or gone on with on the device where the defaults were changed. */
    @Test
    fun theChangeAloneSavesNothing() = test {
        val model = written()
        server.drafts.clear()
        changedElsewhere(open)
        save(model)
        assertEquals(strict, model.shown)
        assertEquals("sent elsewhere, it doesn't come back", emptyList<String>(), server.texts())
    }

    @Test
    fun aStricterDefaultStillReachesIt() = test {
        starts(open)
        written()
        startsAgain("public" to "none")
        assertEquals(typed to ("public" to "none"), held(open(newEntry)))
        // It has been under None now.
        startsAgain(open)
        assertEquals(typed to ("public" to "none"), held(open(newEntry)))
    }

    /** What is chosen by hand counts in every form, also where it is more open. */
    @Test
    fun aChoiceReplacesIt() = test {
        val first = written()
        changedElsewhere(open)
        first.chooseAIUsage(AIUsage.CHAT)
        save(first)
        startsAgain(open)
        assertEquals(typed to ("private" to "chat"), held(open(newEntry)))
    }

    @Test
    fun changedOnAnotherDeviceItStaysUnlessSomethingWasChosenThere() = test {
        written()
        server.drafts.clear()
        server.left("The river was high there.")
        startsAgain(open)
        assertEquals("The river was high there." to strict, held(open(newEntry)))
        server.drafts.clear()
        server.left("The river was high there.", aiUsage = "train")
        startsAgain(open)
        assertEquals("The river was high there." to ("private" to "train"), held(open(newEntry)))
    }

    /** In a form beside the one that has it as it was. Another draft there says nothing about it. */
    @Test
    fun changedOnAnotherDeviceItStaysBesideAFormWithTheOldText() = test {
        for (isTheSame in listOf(true, false)) {
            starts(strict)
            val first = written()
            val row = server.drafts.single()
            server.drafts.clear()
            if (isTheSame) server.drafts += row.copy(content = "The river was high there.", form = "other") else server.left("From the train.")
            changedElsewhere(open)
            val second = open(newEntry)
            assertEquals(typed to strict, held(first))
            assertEquals(if (isTheSame) "The river was high there." to strict else "From the train." to open, held(second))
            forgetAll()
        }
    }

    /** What the server does counts, also when the phone doesn't hear of it. */
    private fun loseAnswers(vararg calls: String) = calls.forEach { call ->
        server.instead[call] = { if (call == save) server.now(it); server.noAnswer() }
    }
    private val save = "POST /api/drafts/"
    private val delete = "DELETE /api/drafts/"

    @Test
    fun aSaveWithoutAnAnswerIsKnownInTheNextForm() = test {
        loseAnswers(save)
        val first = written()
        changedElsewhere(open)
        val second = open(newEntry)
        assertEquals(listOf(typed to strict, typed to strict), listOf(first, second).map(::held))
    }

    /** Sent here as it was before that: the server keeps the other state. */
    @Test
    fun changedOnAnotherDeviceAndSentHereItStays() = test {
        val first = written()
        val row = server.drafts.single()
        server.drafts.clear()
        server.drafts += row.copy(content = "The river was high there.", form = "other")
        send(first).reaches(first)
        unsaved.arrived(place)
        startsAgain(open)
        assertEquals("The river was high there." to strict, held(open(newEntry)))
    }

    /** Discarded or sent, but the server didn't hear of it: the draft can come back. */
    @Test
    fun aDeletionWithoutAnAnswerForgetsNothing() = test {
        for (isSaveAnswered in listOf(true, false)) for (isSent in listOf(true, false)) {
            val what = "save answered: $isSaveAnswered, sent: $isSent"
            starts(strict)
            if (isSaveAnswered) loseAnswers(delete) else loseAnswers(save, delete)
            val first = written()
            if (isSent) send(first).reaches(first) else first.discardDraft()
            unsaved.arrived(place)
            startsAgain(open)
            server.instead.clear()
            val again = open(newEntry)
            assertEquals(what, typed to strict, held(again))
            again.discardDraft()
            unsaved.arrived(place)
            app.unsentTexts!!.of(5)
            assertFalse(what, notes.exists())
            forgetAll()
        }
    }

    /** Send is pressed before the first save, and is answered after it. */
    @Test
    fun savedForTheFirstTimeWhileItIsSentNothingOfItStays() = test {
        val first = open(newEntry)
        first.type(typed)
        val answer = send(first)
        save(first)
        app.unsentTexts!!.of(5)
        assertTrue(notes.exists())
        answer.reaches(first)
        unsaved.arrived(place)
        app.unsentTexts!!.of(5)
        assertEquals(emptyList<String>(), server.texts())
        assertFalse(notes.exists())
    }

    @Test
    fun sentOnAnotherDeviceItSaysNothingAboutANewText() = test {
        written()
        server.drafts.clear()
        startsAgain(open)
        val next = open(newEntry)
        assertEquals("" to open, held(next))
        next.type("The bridge is gone.")
        save(next)
        // Changed there, so that no version fits.
        server.drafts.clear()
        server.left("The bridge is gone!")
        startsAgain(open)
        assertEquals("The bridge is gone!" to open, held(open(newEntry)))
    }

    /** Sent or discarded here, the same words written anew are another text. */
    @Test
    fun itGoesWithItsText() = test {
        for (isSent in listOf(true, false)) {
            starts(strict)
            val first = written()
            app.unsentTexts!!.of(5)
            assertTrue(notes.exists())
            if (isSent) send(first).reaches(first) else first.discardDraft()
            unsaved.arrived(place)
            app.unsentTexts!!.of(5)
            assertFalse("sent: $isSent", notes.exists())
            startsAgain(open)
            val next = written()
            next.close()
            assertEquals("sent: $isSent", typed to open, held(open(newEntry)))
            forgetAll()
        }
    }

    @Test
    fun anotherAccountDoesNotGetIt() = test {
        written()
        startsAgain(open, id = 6)
        assertEquals(open, open(newEntry).shown)
        startsAgain(open)
        assertEquals(typed to strict, held(open(newEntry)))
        app.unsentTexts!!.signedOutByPerson(5)
        assertFalse("with the sign-out the person asked for it goes", notes.exists())
    }

    @Test
    fun aNoteThatCannotBeReadKeepsNoTextFromOpening() = test {
        for (kept in listOf("{", "", "null", """{"notes":7}""", """{"notes":[null,3,{"version":"x","ai_usage":"whatever"}]}""")) {
            starts(strict)
            written().close()
            app.unsentTexts!!.of(5)
            notes.writeText(kept)
            startsAgain(open)
            assertEquals(kept, typed to open, held(open(newEntry)))
            forgetAll()
        }
    }

    /** The words of a recording have its settings; what was typed under stricter ones doesn't become more open by them. */
    @Test
    fun theWordsOfARecordingDoNotOpenIt() = test {
        server.left(typed, session = "s1", recorded = open)
        val first = open(newEntry)
        assertEquals(typed to strict, held(first))
        startsAgain(open)
        assertEquals(typed to strict, held(open(newEntry)))
    }

    /** An emptied box still has its draft: Undo brings the text back, and so does opening it again. Discarded, it is gone. */
    @Test
    fun anEmptiedBoxKeepsIt() = test {
        for (whileEmpty in listOf(false, true)) {
            starts(strict)
            val first = written()
            if (whileEmpty) first.type("")
            changedElsewhere(open)
            if (!whileEmpty) first.type("")
            assertEquals("" to strict, held(first))
            first.type(typed)
            assertEquals(typed to strict, held(first))
            first.type("")
            first.close()
            unsaved.arrived(place)
            val again = open(newEntry)
            assertEquals(typed to strict, held(again))
            again.discardDraft()
            assertEquals("" to open, held(again))
            unsaved.arrived(place)
            forgetAll()
        }
    }

    @Test
    fun aReplyIsNotConcerned() = test {
        written()
        server.left(typed, place = "reply 7")
        startsAgain(open)
        val form = open(Place("reply 7", NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PUBLIC, replyAIUsage = AIUsage.CHAT)))
        assertEquals(typed to "chat", form.content to form.shown.second)
        assertEquals(typed to strict, held(open(newEntry)))
    }
}
