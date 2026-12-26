package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.AIUsage
import org.loore.core.model.ChosenSettings
import org.loore.core.model.DeletedAccount
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.UnsentHere
import org.loore.core.state.UnsentText
import org.loore.core.state.UnsentTexts
import java.io.File
import java.nio.file.Files
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

private const val SAVE = "POST /api/drafts/"

/**
 * A form that is closed, without a connection too, and an app that ends (#1029; port of the web's
 * `NodeForm.leaving.test.js`): what the server doesn't have yet stays until it has it, and the next form at the place
 * goes on with it.
 */
class LeavingFormsTest : DraftFormsTest() {
    private val saves get() = backend.seen.filter { it.call == SAVE }.map { it.json!! }

    private fun connection(there: Boolean) {
        server.isOffline = !there
        app.online.value = there
    }

    private fun forgetAll() {
        listOf(server.drafts, server.entries, server.edits, server.waiting, backend.seen).forEach { it.clear() }
        server.instead.clear()
        server.text = "The entry."
        connection(true)
    }

    private suspend fun atEachPlace(intervalMs: Long = 60_000, case: suspend (Place) -> Unit) {
        for (place in places) {
            unsaved = unsaved(intervalMs)
            case(place)
            appEnds()
            forgetAll()
        }
    }

    @Test
    fun closedRightAfterTheLastLetterItIsSaved() = test {
        atEachPlace { place ->
            val form = open(place)
            form.type("Today.")
            form.close()
            becomes(listOf("Today."), place) { server.texts(place.name) }
        }
    }

    @Test
    fun closedWithoutAConnectionTheNextFormHasTheTextAndWhatWasChosenForIt() = test {
        atEachPlace { place ->
            val form = open(place)
            connection(false)
            form.type("Today.")
            form.chooseAIUsage(AIUsage.OFF)
            form.close()
            val next = open(place)
            assertEquals("$place", "Today." to "none", next.content to next.shown.second)
            next.type("Today. More.")
            connection(true)
            becomes(listOf("Today. More." to "none"), place) { server.drafts.map { it.content to it.aiUsage } }
            assertEquals("Today. More.", next.content)
            assertNull(next.older)
        }
    }

    @Test
    fun closedAndNotOpenedAgainItIsSavedWhenTheConnectionIsBack() = test {
        atEachPlace { place ->
            val form = open(place)
            connection(false)
            form.type("Today.")
            form.close()
            aWhile()
            assertEquals(emptyList<String>(), server.texts(place.name))
            connection(true)
            becomes(listOf("Today."), place) { server.texts(place.name) }
            assertEquals("Today.", open(place).content)
        }
    }

    /** The save that began before that fails afterwards: the next one goes at once, not after the pause. */
    @Test
    fun theConnectionIsBackWhileASaveIsStillFailing() = test {
        for (closed in listOf(true, false)) {
            val fails = CountDownLatch(1)
            val form = open(newEntry)
            server.instead[SAVE] = {
                fails.await(10, TimeUnit.SECONDS)
                json(503, "{}")
            }
            app.online.value = false
            form.type("Today.")
            if (closed) form.close() else form.drafts.saveSoon()
            assertTrue(eventually { saves.size == 1 })
            app.online.value = true
            aWhile()
            server.instead.clear()
            fails.countDown()
            becomes(listOf("Today."), closed) { server.texts() }
            form.close()
            appEnds()
            forgetAll()
        }
    }

    @Test
    fun withoutAWordFromThePhoneItIsTriedAgainByItself() = test {
        atEachPlace(intervalMs = 20) { place ->
            val form = open(place)
            server.isOffline = true
            form.type("Today.")
            form.close()
            assertTrue(eventually { saves.size > 2 })
            server.isOffline = false
            becomes(listOf("Today."), place) { server.texts(place.name) }
            aWhile()
            val sofar = saves.size
            aWhile()
            assertEquals("no request more", sofar, saves.size)
        }
    }

    @Test
    fun underTheDraftItWentOnWithLiesAnotherOneThatIsOffered() = test {
        atEachPlace { place ->
            server.left("Long ago.", place.name)
            server.left("Yesterday.", place.name)
            val form = open(place)
            assertEquals("Yesterday." to "Long ago.", form.content to form.older)
            server.instead[SAVE] = { server.noAnswer() }
            form.type("Yesterday. Today.")
            form.close()
            val next = open(place)
            assertEquals("$place", "Yesterday. Today." to "Long ago.", next.content to next.older)
        }
    }

    @Test
    fun theDraftItWentOnWithIsNotOfferedBelowItOneFromElsewhereIs() = test {
        atEachPlace(intervalMs = 200) { place ->
            server.left("Yesterday.", place.name)
            val form = open(place)
            server.instead[SAVE] = { server.noAnswer() }
            form.type("Yesterday. Today.")
            form.close()
            val second = open(place)
            assertEquals("$place", "Yesterday. Today." to null, second.content to second.older)
            second.close()

            server.left("On the phone.", place.name)
            val third = open(place)
            assertEquals("$place", "Yesterday. Today." to "On the phone.", third.content to third.older)
            server.instead.clear()
            becomes(listOf("On the phone.", "Yesterday. Today."), place) { server.texts(place.name).sorted() }
        }
    }

    @Test
    fun takenOverAndDiscardedNothingOfItIsSavedLater() = test {
        atEachPlace(intervalMs = 20) { place ->
            val form = open(place)
            connection(false)
            form.type("Today.")
            form.close()
            val next = open(place)
            assertEquals("Today.", next.content)
            next.discardDraft()
            assertEquals(place.start, next.content)
            connection(true)
            aWhile()
            assertEquals("$place", emptyList<String>(), server.texts(place.name))
        }
    }

    @Test
    fun whatIsChosenInTheFormThatGoesOnWithItCounts() = test {
        val form = open(newEntry)
        connection(false)
        form.type("Today.")
        form.chooseAIUsage(AIUsage.OFF)
        form.close()
        val next = open(newEntry)
        next.chooseAIUsage(AIUsage.TRAIN)
        connection(true)
        becomes(listOf("Today." to "train")) { server.drafts.map { it.content to it.aiUsage } }
    }

    @Test
    fun ofTwoFormsAtOnePlaceTheOneClosedLastIsGoneOnWith() = test {
        val first = open(newEntry)
        connection(false)
        first.type("In the first form.")
        val second = open(newEntry)
        assertEquals("the first one is open and keeps its text", "", second.content)
        second.type("In the second form.")
        second.close()
        first.close()
        val next = open(newEntry)
        assertEquals("In the first form.", next.content)
        connection(true)
        becomes(listOf("In the first form.", "In the second form.")) { server.texts().sorted() }
        next.close()
        val last = open(newEntry)
        assertEquals(listOf("In the first form.", "In the second form."), listOf(last.content, last.older).map { "$it" }.sorted())
    }

    /** Text mode's form is open behind Write New Entry, which is closed without a connection. */
    @Test
    fun whatTheFormInFrontCouldNotSaveIsInTheOneBehindIt() = test {
        val behind = open(textMode)
        behind.type("Today.")
        behind.drafts.flush()
        val inFront = open(newEntry)
        connection(false)
        inFront.type("Today. More.")
        inFront.chooseAIUsage(AIUsage.OFF)
        inFront.close()
        assertEquals("Today. More." to "none", behind.content to behind.shown.second)
        assertTrue(behind.drafts.hasPendingChanges)
        connection(true)
        becomes(listOf("Today. More." to "none")) { server.drafts.map { it.content to it.aiUsage } }
        becomes(false) { behind.drafts.hasPendingChanges }
        val again = open(newEntry)
        assertEquals("Today. More." to null, again.content to again.older)
    }

    @Test
    fun aFormAtAnotherPlaceHasNothingToDoWithIt() = test {
        val form = open(reply)
        connection(false)
        form.type("Today.")
        form.close()
        val other = open(newEntry)
        assertEquals("", other.content)
        other.close()
        assertEquals("Today.", open(reply).content)
    }

    @Test
    fun theEntryWasChangedMeanwhileTheEditIsOfferedBelowTheNewText() = test {
        val form = open(edit)
        connection(false)
        form.type("The entry. And more.")
        form.close()
        server.text = "The entry, changed."
        connection(true)
        becomes(listOf("The entry. And more.")) { server.texts("edit 7") }
        val next = open(edit)
        assertEquals("The entry, changed." to "The entry. And more.", next.content to next.older)
        assertTrue("an older edit can be used", next.canUseOlderDraft)
        next.useOlderDraft()
        assertEquals("The entry. And more.", next.content)
    }

    @Test
    fun theTextOfARecordingStaysWithItsSound() = test {
        server.left("Said aloud.", session = "s1")
        val form = open(newEntry)
        assertEquals("s1", form.streamingSessionId)
        connection(false)
        form.type("Said aloud. And typed.")
        form.close()
        val next = open(newEntry)
        assertEquals("Said aloud. And typed." to "s1", next.content to next.streamingSessionId)
        connection(true)
        becomes(listOf("Said aloud. And typed." to "s1")) { server.drafts.map { it.content to it.session } }
        assertEquals("s1", saves.last().field("session_id"))
        send(next).reaches(next)
        assertTrue(calls.contains("POST /api/drafts/streaming/s1/save-as-node"))
        becomes(emptyList()) { server.texts() }
    }

    @Test
    fun refusedItIsNotTriedAgainByItselfAndTheNextFormHasIt() = test {
        unsaved = unsaved(20)
        val form = open(newEntry)
        server.instead[SAVE] = { json(410, "{}") }
        form.type("Today.")
        form.close()
        assertTrue(eventually { saves.isNotEmpty() })
        aWhile()
        assertEquals(1, saves.size)
        assertEquals("Today.", open(newEntry).content)
    }

    // Send, and the form closed while it waits

    private suspend fun sentAndClosed(): Pair<NodeFormModel, DraftServer.Answer> {
        val form = open(newEntry)
        form.type("Today.")
        server.instead[SAVE] = { server.noAnswer() }
        val answer = send(form)
        form.close()
        return form to answer
    }

    @Test
    fun theTextTakenOverIsLetGoWhenTheAnswerComes() = test {
        unsaved = unsaved(20)
        val (form, answer) = sentAndClosed()
        val next = open(newEntry)
        assertEquals("Today.", next.content)
        answer.reaches(form)
        assertEquals("", next.content)
        server.instead.clear()
        aWhile()
        assertEquals(emptyList<String>(), server.texts())
        assertEquals(1, server.entries.size)
    }

    @Test
    fun changedThereItStaysAsATextOfItsOwn() = test {
        val (form, answer) = sentAndClosed()
        val next = open(newEntry)
        next.type("Today. More.")
        server.instead.clear()
        answer.reaches(form)
        assertEquals("Today. More.", next.content)
        assertTrue(next.saidSaved)
        becomes(listOf("Today. More.")) { server.texts() }
    }

    @Test
    fun changedBeforeItWasClosedThatIsKeptWithWhatWasChosenForIt() = test {
        unsaved = unsaved(20)
        val form = open(newEntry)
        form.type("Today.")
        val answer = send(form)
        server.instead[SAVE] = { server.noAnswer() }
        form.type("Today. More.")
        form.chooseAIUsage(AIUsage.OFF)
        form.close()
        answer.reaches(form)
        server.instead.clear()
        becomes(listOf("Today. More." to "none")) { server.drafts.map { it.content to it.aiUsage } }
        assertEquals(listOf("Today." to ("private" to "chat")), server.entries.map { it.content to it.settings })
    }

    @Test
    fun notOpenedAgainNothingOfItIsSavedAfterTheAnswer() = test {
        unsaved = unsaved(20)
        val (form, answer) = sentAndClosed()
        answer.reaches(form)
        server.instead.clear()
        aWhile()
        assertEquals(emptyList<String>(), server.texts())
        assertEquals("", open(newEntry).content)
    }

    // The app ends

    private val folder = Files.createTempDirectory("unsent-texts").toFile()
    private var time = Instant.parse("2026-12-25T10:00:00Z")

    /** The phone's store, as a start of the app has it. */
    private fun appStarts(account: Int = 5): UnsentTexts =
        UnsentTexts(folder, CoroutineScope(SupervisorJob() + Dispatchers.IO.limitedParallelism(1))) { time }.also {
            appEnds()
            app.unsentTexts = it
            app.useForTesting(USER.copy(id = account))
            it.signedIn(account)
            unsaved = unsaved(onPhone = it)
        }

    private fun files() = folder.walkTopDown().filter { it.isFile && it.extension == "json" }.count()

    /** Written without a connection, with None chosen for it; then the app ends. */
    private suspend fun writtenAndEnded(place: Place, text: String = "Today.") {
        val phone = appStarts()
        val form = open(place)
        connection(false)
        form.type(text)
        form.chooseAIUsage(AIUsage.OFF)
        // Nothing of it is on its way to the server any more, and of several changes the last one is on the phone.
        unsaved.arrived(form.drafts.place)
        phone.of(5)
        assertEquals("$place", 1, files())
        appEnds()
    }

    @Test
    fun whatWasUnsavedWhenTheAppEndedIsThereAtTheNextStart() = test {
        for (place in places) {
            writtenAndEnded(place)
            appStarts()
            val again = open(place)
            assertEquals("$place", "Today." to "none", again.content to again.shown.second)
            again.type("Today. More.")
            connection(true)
            becomes(listOf("Today. More." to "none"), place) { server.drafts.map { it.content to it.aiUsage } }
            becomes(0, "$place: the server has it") { files() }
            again.close()
            forgetAll()
        }
    }

    // Two pages with different copies of the entry

    /** The reply under the entry, or its edit, from a page that has these settings of it. */
    private fun page(isEdit: Boolean, privacy: PrivacyLevel, aiUsage: AIUsage, simple: Boolean = false) = if (isEdit) {
        Place("edit 7", NodeFormConfig(edit = NodeFormConfig.Edit(7, server.text, privacy, aiUsage), hidePowerFeatures = simple), server.text)
    } else {
        Place("reply 7", NodeFormConfig(parentId = 7, parentPrivacy = privacy, replyAIUsage = aiUsage, parentOwned = true, hidePowerFeatures = simple))
    }

    private val none = "private" to "none"
    private fun JsonObject.settings() = field("privacy_level") to field("ai_usage")

    /** The entry has None; the second page has an older copy, and nothing was chosen by hand. */
    @Test
    fun whatIsWrittenUnderNoneStaysThereOnAnOlderPage() = test {
        for (isEdit in listOf(false, true)) for (case in listOf("closed", "the app ended", "both open")) {
            val what = "$case, edit $isEdit"
            appStarts()
            connection(false)
            server.instead["GET /api/nodes/7"] = {
                json(200, """{"id":7,"content":"${server.text}","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"none"}""")
            }
            val first = open(page(isEdit, PrivacyLevel.PRIVATE, AIUsage.OFF))
            first.type("Written.")
            if (case == "closed") first.close()
            if (case == "the app ended") {
                app.unsentTexts!!.of(5)
                appStarts()
            }
            val second = open(page(isEdit, PrivacyLevel.PUBLIC, AIUsage.CHAT))
            if (case == "both open") {
                server.isOffline = false
                first.drafts.flush()
            } else {
                assertEquals(what, "Written." to none, second.content to second.shown)
            }
            connection(true)
            becomes("Written." to none, what) { second.content to second.shown }
            send(second).reaches(second)
            assertEquals(what, listOf(none), if (isEdit) server.edits.map { it.settings() } else server.entries.map { it.settings })
            second.close()
            forgetAll()
        }
    }

    /** The page has None and the entry something more open by now: what is written here stays under None, until the page changes. */
    @Test
    fun anAnswerThatComesLateOpensNothing() = test {
        for (isEdit in listOf(false, true)) {
            connection(false)
            val form = open(page(isEdit, PrivacyLevel.PRIVATE, AIUsage.OFF))
            form.type("Written.")
            connection(true)
            val read = "GET /api/nodes/7"
            val before = backend.seen.count { it.call == read }
            assertTrue(eventually { backend.seen.count { it.call == read } > before })
            aWhile()
            assertEquals(none, form.shown)
            if (!isEdit) {
                form.replyAIUsageChanged(AIUsage.CHAT)
                assertEquals("private" to "chat", form.shown)
            }
            form.close()
            forgetAll()
        }
    }

    /** Chosen by hand in the first form it counts in the second, whatever the two pages have. */
    @Test
    fun whatWasChosenInTheFirstFormWinsOverThePages() = test {
        val pages = listOf(PrivacyLevel.PRIVATE to AIUsage.OFF, PrivacyLevel.PUBLIC to AIUsage.CHAT)
        for (isEdit in listOf(false, true)) for (one in pages) for (other in pages) for (isClosed in listOf(true, false)) {
            val what = "$one, then $other, edit $isEdit, closed $isClosed"
            connection(false)
            val first = open(page(isEdit, one.first, one.second))
            first.type("Written.")
            first.choosePrivacy(PrivacyLevel.CIRCLES)
            first.chooseAIUsage(AIUsage.TRAIN)
            if (isClosed) first.close()
            val second = open(page(isEdit, other.first, other.second))
            if (!isClosed) {
                server.isOffline = false
                first.drafts.flush()
                app.online.value = true
            }
            becomes("Written." to ("circles" to "train"), what) { second.content to second.shown }
            connection(true)
            send(second).reaches(second)
            val sent = if (isEdit) server.edits.map { it.settings() } else server.entries.map { it.settings }
            assertEquals(what, listOf("circles" to "train"), sent)
            if (!isClosed) first.close()
            second.close()
            forgetAll()
        }
    }

    /** Without craft mode a form has no selectors: they show while its text is held stricter than the page has it. */
    @Test
    fun withoutCraftModeWhatIsStricterThanThePageIsSeenAndCanBeChanged() = test {
        val now = PrivacyLevel.PUBLIC to AIUsage.CHAT
        for (isEdit in listOf(false, true)) for (first in listOf(now, PrivacyLevel.PRIVATE to AIUsage.CHAT, PrivacyLevel.PUBLIC to AIUsage.OFF)) {
            for (isChosen in listOf(true, false)) {
                val what = "written on $first, edit $isEdit, chosen $isChosen"
                connection(false)
                val before = open(page(isEdit, first.first, first.second, simple = true))
                before.type("Written.")
                assertFalse(what, before.showsSelectors)
                before.close()
                val form = open(page(isEdit, now.first, now.second, simple = true))
                assertEquals(what, "Written." to (first.first.raw to first.second.raw), form.content to form.shown)
                assertEquals(what, first != now, form.showsSelectors)
                if (first != now && isChosen) {
                    form.choosePrivacy(PrivacyLevel.CIRCLES)
                    form.chooseAIUsage(AIUsage.TRAIN)
                    assertTrue("$what: it stays while the text is there", form.showsSelectors)
                    connection(true)
                    send(form).reaches(form)
                    assertEquals(what, listOf("circles" to "train"), if (isEdit) server.edits.map { it.settings() } else server.entries.map { it.settings })
                } else {
                    connection(true)
                    form.discardDraft()
                }
                // The form of a saved edit is closed by its page.
                if (!isEdit || !isChosen) becomes(false, "$what: gone with the text") { form.showsSelectors }
                form.close()
                forgetAll()
            }
        }
    }

    /** The other way round: written on the older page, it goes on under what the present one has. */
    @Test
    fun whatIsWrittenOnAMoreOpenPageStartsUnderThePresentOnes() = test {
        for (isEdit in listOf(false, true)) for (isClosed in listOf(true, false)) {
            connection(false)
            val first = open(page(isEdit, PrivacyLevel.PUBLIC, AIUsage.CHAT))
            first.type("Written.")
            if (isClosed) first.close()
            val second = open(page(isEdit, PrivacyLevel.PRIVATE, AIUsage.OFF))
            if (!isClosed) {
                server.isOffline = false
                first.drafts.flush()
                app.online.value = true
            }
            becomes("Written." to none, "edit $isEdit, closed $isClosed") { second.content to second.shown }
            second.type("Written. More.")
            assertEquals(none, second.shown)
            if (!isClosed) first.close()
            second.close()
            forgetAll()
        }
    }

    /** Going on there can still be under what the person chooses, and stays so after Save. */
    @Test
    fun chosenByHandItCanBeMoreOpenAgain() = test {
        for (isEdit in listOf(false, true)) {
            connection(false)
            val first = open(page(isEdit, PrivacyLevel.PRIVATE, AIUsage.OFF))
            first.type("Written.")
            first.close()
            val second = open(page(isEdit, PrivacyLevel.PUBLIC, AIUsage.CHAT))
            assertEquals(none, second.shown)
            second.chooseAIUsage(AIUsage.CHAT)
            connection(true)
            val answer = send(second)
            if (isEdit) second.type("Written. More.")
            answer.reaches(second)
            assertEquals(listOf("private" to "chat"), if (isEdit) server.edits.map { it.settings() } else server.entries.map { it.settings })
            if (isEdit) assertEquals("Written. More." to ("private" to "chat"), second.content to second.shown)
            second.close()
            forgetAll()
        }
    }

    @Test
    fun discardedItLeavesThePageItsOwnSettings() = test {
        for (isEdit in listOf(false, true)) {
            connection(false)
            val first = open(page(isEdit, PrivacyLevel.PRIVATE, AIUsage.OFF))
            first.type("Written.")
            first.close()
            val second = open(page(isEdit, PrivacyLevel.PUBLIC, AIUsage.CHAT))
            assertEquals(none, second.shown)
            second.discardDraft()
            assertEquals("public" to "chat", second.shown)
            second.close()
            forgetAll()
        }
    }

    @Test
    fun withoutAFormItIsSavedOnceTheAccountIsSignedIn() = test {
        for (place in places) {
            writtenAndEnded(place)
            connection(true)
            appStarts()
            unsaved.restore(5)
            becomes(listOf("Today." to "none"), place) { server.drafts.filter { it.place == place.name }.map { it.content to it.aiUsage } }
            assertEquals("whose it is", "5", server.drafts.single().account)
            becomes(0, place) { files() }
            forgetAll()
        }
    }

    @Test
    fun sentOrDiscardedItLeavesThePhone() = test {
        for (send in listOf(true, false)) {
            writtenAndEnded(newEntry)
            val phone = appStarts()
            val again = open(newEntry)
            connection(true)
            server.instead[SAVE] = { server.noAnswer() }
            if (send) send(again).reaches(again) else again.discardDraft()
            // What was still to be written is written, and the text removed after it.
            phone.of(5)
            assertEquals("sent: $send", 0, files())
            server.instead.clear()
            appStarts()
            assertEquals("", open(newEntry).content)
            assertEquals(emptyList<String>(), server.texts())
            forgetAll()
        }
    }

    @Test
    fun anotherAccountGetsNothingOfItAndSendsNothing() = test {
        writtenAndEnded(newEntry)
        connection(true)
        app.unsentTexts!!.signedOutBySystem(null)
        backend.seen.clear()
        val phone = appStarts(account = 7)
        unsaved.restore(7)
        assertEquals("", open(newEntry).content)
        assertTrue(saves.isEmpty())
        assertFalse(phone.holds(7))
        assertTrue(phone.holds(5))
        phone.signedOutByPerson(7)
        assertTrue("its own sign-out takes only its own", phone.holds(5))

        appStarts()
        assertEquals("Today.", open(newEntry).content)
    }

    @Test
    fun withTheirOwnSignOutItGoesFromThePhone() = test {
        writtenAndEnded(newEntry)
        val phone = appStarts()
        assertEquals(UnsentHere.TEXT, app.unsentHere)
        phone.signedOutByPerson(5)
        assertEquals(0, files())
        assertNull(app.unsentHere)
        // A form that is still open for a moment puts nothing back.
        phone.keep(text(5))
        assertEquals(emptyList<Any>(), phone.of(5))
    }

    /** The account couldn't be loaded, and the question said so. */
    @Test
    fun withoutAnAccountEveryAccountsTextsGo() = test {
        writtenAndEnded(newEntry)
        val phone = appStarts(7)
        phone.keep(text(7))
        phone.of(7)
        assertEquals(2, files())
        phone.signedOutByPerson(null)
        assertEquals(0, files())
        assertFalse(phone.holds(null))
    }

    private fun text(account: Int) =
        UnsentText(account, null, null, "k$account", 1, "Text.", ChosenSettings(), null, null, null, null, null, time)

    @Test
    fun aDeletedAccountsTextsStayForAsLongAsItCanBeRestored() = test {
        writtenAndEnded(newEntry)
        val phone = appStarts()
        val end = time.plusSeconds(3_600)
        phone.signedOutBySystem(DeletedAccount(5, end, restorable = true))
        val removed = DeletedAccount(5, end, restorable = true).audioRemovedAt!!
        phone.removeEnded()
        assertTrue(phone.holds(5))
        time = removed.minusSeconds(1)
        phone.removeEnded()
        assertTrue(phone.holds(5))

        // Restored: it is an account like any other.
        phone.signedIn(5)
        time = removed.plusSeconds(1)
        phone.signedOutBySystem(null)
        phone.removeEnded()
        assertTrue(phone.holds(5))

        phone.signedOutBySystem(DeletedAccount(5, end, restorable = true))
        assertFalse(phone.holds(5))
    }

    @Test
    fun aFileThatIsNoTextIsLeftAside() = test {
        val phone = appStarts()
        File(folder, "5").mkdirs()
        File(folder, "5/broken.json").writeText("{\"account\":5,")
        assertEquals(emptyList<Any>(), phone.of(5))
        assertEquals("", open(newEntry).content)
    }

    @Test
    fun everythingAboutATextComesBackFromThePhone() = test {
        val phone = appStarts()
        val whole = UnsentText(
            5, 7, null, "key", 4, "One\n\"Two\" – ü", ChosenSettings(aiUsage = AIUsage.TRAIN), "The entry.", "s1",
            "12-abc", 12, Instant.ofEpochMilli(1_800_000_000_123), Instant.ofEpochMilli(1_800_000_000_456),
            ChosenSettings(PrivacyLevel.PRIVATE, AIUsage.OFF),
        )
        phone.keep(whole)
        assertEquals(listOf(whole), phone.of(5))
    }
}
