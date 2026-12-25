package org.loore.core.feature

import kotlinx.coroutines.launch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.audio.DictationController
import org.loore.core.audio.FakeDictationPlatform
import org.loore.core.audio.FakePermissions
import org.loore.core.audio.FakeStreams
import org.loore.core.audio.UploadOutcome
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.PrefKey
import org.loore.core.state.SendKeys
import org.loore.core.voice.FakeRecorder
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

private const val SENT = "Good morning."
private const val MORE = "Good morning. It snows."

/**
 * The answer to Send is for what was sent (#1014, `docs/DRAFTS.md`; port of the web's `changedAfterSend.test.js` and
 * `NodeForm.changedAfterSend.test.js`): what the person changed since stays, in the form and as a draft, to be sent on
 * its own.
 */
class ChangedAfterSendTest : DraftFormsTest() {
    /** The answer to its Send is on the way. */
    private suspend fun sent(place: Place): Pair<NodeFormModel, DraftServer.Answer> {
        val model = open(place)
        model.type(SENT)
        model.drafts.flush()
        assertEquals(listOf(SENT), server.texts(place.name))
        return model to send(model)
    }

    private fun saved(place: Place) =
        if (place.name.startsWith("edit")) server.edits.map { it.field("content") } else server.entries.map { it.content }

    private fun forgetAll() {
        listOf(server.drafts, server.entries, server.edits, server.waiting).forEach { it.clear() }
        server.text = "The entry."
        prefs.values.keys.filter { it.startsWith("loore_send_key") }.forEach(prefs::remove)
    }

    private suspend fun atEachPlace(case: suspend (Place) -> Unit) {
        for (place in places) {
            case(place)
            forgetAll()
            appEnds()
        }
    }

    /** [form] still has the changed text, which is a draft and can be sent. */
    private suspend fun staysToBeSent(place: Place, form: NodeFormModel) {
        assertEquals("$place", MORE, form.content)
        assertTrue("$place says so", form.saidSaved)
        assertNull(form.error)
        val isEdit = place.name.startsWith("edit")
        if (!isEdit) assertEquals(server.entries[0].id, form.state.value.savedMeanwhile?.entryId)
        becomes(listOf(MORE), place) { server.texts(place.name) }
        send(form).reaches(form)
        assertNull(form.error)
        assertEquals("$place", listOf(SENT, MORE), saved(place))
        if (!isEdit) assertNotEquals(server.entries[0].key, server.entries[1].key)
        assertEquals("$place", emptyList<String>(), server.texts(place.name))
        assertFalse(form.saidSaved)
        assertEquals(1, went[form]?.size)
    }

    @Test
    fun moreTypedInTheSameFormStaysToBeSentOnItsOwn() = test {
        atEachPlace { place ->
            val (form, answer) = sent(place)
            form.type(MORE)
            answer.reaches(form)
            assertNull("the page stays", went[form])
            assertEquals("and does what else it does for a saved entry", 1, stayed[form]?.size)
            staysToBeSent(place, form)
        }
    }

    @Test
    fun closedOpenedAgainAndChangedItStaysToo() = test {
        atEachPlace { place ->
            val (first, answer) = sent(place)
            first.close()
            val again = open(place)
            assertEquals("$place", SENT, again.content)
            again.type(MORE)
            answer.reaches(first)
            assertNull(went[first])
            staysToBeSent(place, again)
        }
    }

    @Test
    fun changedSavedAndClosedBeforeTheAnswerItIsThereAtTheNextOpening() = test {
        atEachPlace { place ->
            val (first, answer) = sent(place)
            first.close()
            val again = open(place)
            again.type(MORE)
            again.drafts.flush()
            again.close()
            answer.reaches(first)
            assertEquals("$place", listOf(MORE), server.texts(place.name))
            assertEquals(MORE, open(place).content)
        }
    }

    @Test
    fun theLastLettersTypedRightBeforeTheFormIsClosedAreSaved() = test {
        atEachPlace { place ->
            val (form, answer) = sent(place)
            form.type(MORE)
            form.close()
            becomes(listOf(MORE), place) { server.texts(place.name) }
            answer.reaches(form)
            aWhile()
            assertEquals("$place", listOf(MORE), server.texts(place.name))
        }
    }

    @Test
    fun closedAndOpenedAgainUnchangedNothingIsLeft() = test {
        atEachPlace { place ->
            val (first, answer) = sent(place)
            first.close()
            val again = open(place)
            answer.reaches(first)
            assertEquals("the page goes on", 1, went[first]?.size)
            becomes(emptyList(), place) { server.texts(place.name) }
            assertFalse(again.saidSaved)
            assertEquals("$place", if (place.name == "edit 7") SENT else "", again.content)
            assertFalse(again.hasDraft)
        }
    }

    @Test
    fun openedAgainAndEmptiedNothingIsLeft() = test {
        atEachPlace { place ->
            val (first, answer) = sent(place)
            first.close()
            val again = open(place)
            again.type("")
            answer.reaches(first)
            assertEquals(1, went[first]?.size)
            becomes(emptyList(), place) { server.texts(place.name) }
            assertFalse(again.saidSaved)
        }
    }

    @Test
    fun notSavedTheChangedTextStaysAndNothingIsSaidToBeSaved() = test {
        atEachPlace { place ->
            val (form, answer) = sent(place)
            form.type(MORE)
            answer.fails()
            assertTrue(eventually { !form.loading })
            assertEquals(MORE, form.content)
            assertFalse(form.saidSaved)
            assertNotNull(form.error)
            form.drafts.flush()
            assertEquals("$place", listOf(MORE), server.texts(place.name))
        }
    }

    @Test
    fun discardDraftThenTakesOnlyTheChangedText() = test {
        atEachPlace { place ->
            val (form, answer) = sent(place)
            form.type(MORE)
            answer.reaches(form)
            becomes(listOf(MORE), place) { server.texts(place.name) }
            form.discardDraft()
            becomes(emptyList(), place) { server.texts(place.name) }
            assertFalse(form.saidSaved)
            assertEquals("$place", if (place.name == "edit 7") SENT else "", form.content)
            assertEquals(listOf(SENT), saved(place))
        }
    }

    // What counts as another text

    @Test
    fun onlyASettingChangedAfterSendIsAnotherEntry() = test {
        val (first, answer) = sent(newEntry)
        first.close()
        val again = open(newEntry)
        again.chooseAIUsage(AIUsage.OFF)
        answer.reaches(first)
        assertNull(went[first])
        assertEquals(1, stayed[first]?.size)
        assertEquals(SENT, again.content)
        assertTrue(again.saidSaved)
        becomes(listOf(SENT to "none")) { server.drafts.map { it.content to it.aiUsage } }
        send(again).reaches(again)
        assertEquals(listOf(SENT to ("private" to "chat"), SENT to ("private" to "none")), server.entries.map { it.content to it.settings })
    }

    @Test
    fun theChangedTextKeepsWhatWasChosenForIt() = test {
        val form = open(newEntry)
        form.type(SENT)
        form.chooseAIUsage(AIUsage.OFF)
        val answer = send(form)
        form.type(MORE)
        answer.reaches(form)
        becomes(listOf(MORE)) { server.texts() }
        form.close()
        val again = open(newEntry)
        assertEquals(MORE to ("private" to "none"), again.content to again.shown)
        send(again).reaches(again)
        assertEquals(listOf("private" to "none", "private" to "none"), server.entries.map { it.settings })
    }

    @Test
    fun aSpaceOrAChoiceTakenBackIsTheSameTextAndGoes() = test {
        val changes = listOf<(NodeFormModel) -> Unit>(
            { it.type("$SENT ") },
            { it.chooseAIUsage(AIUsage.OFF); it.chooseAIUsage(AIUsage.CHAT) },
        )
        for (change in changes) for (closed in listOf(false, true)) {
            val (form, answer) = sent(newEntry)
            change(form)
            if (closed) form.close()
            answer.reaches(form)
            assertEquals(1, went[form]?.size)
            assertFalse(form.saidSaved)
            becomes(emptyList()) { server.texts() }
            if (!closed) assertEquals("", form.content)
            aWhile()
            assertEquals("nothing of it comes back", "", open(newEntry).content)
            forgetAll()
            appEnds()
        }
    }

    /** Only then does the server delete an earlier state of the text, which another form has left here. */
    @Test
    fun theDeletionAfterASendNamesTheEntry() = test {
        for (place in places) for (sends in listOf(true, false)) {
            val form = open(place)
            server.left("Good", place.name)
            form.type(SENT)
            form.drafts.flush()
            assertEquals("$place", listOf(SENT, "Good"), server.texts(place.name))
            if (sends) send(form).reaches(form) else form.discardDraft()
            val isNew = sends && !place.name.startsWith("edit")
            becomes(if (isNew) emptyList() else listOf("Good"), place) { server.texts(place.name) }
            val deletion = backend.seen.last { it.method == "DELETE" }.query.orEmpty()
            assertEquals("$place $deletion", if (isNew) "${server.entries.last().id}" else "", deletion.substringAfter("entry_id=", "").substringBefore("&"))
            form.close()
            forgetAll()
            appEnds()
        }
    }

    /** Without a number that one deletes every draft of the place. */
    @Test
    fun atAnOlderServerTheDeletionNamesTheDraftByItsNumber() = test {
        server.isOld = true
        for (place in places) for (sends in listOf(true, false)) {
            val form = open(place)
            form.type(SENT)
            form.drafts.flush()
            server.left("From elsewhere.", place.name)
            if (sends) send(form).reaches(form) else form.discardDraft()
            becomes(listOf("From elsewhere."), place) { server.texts(place.name) }
            aWhile()
            assertEquals("$place", listOf("From elsewhere."), server.texts(place.name))
            form.close()
            forgetAll()
            appEnds()
        }
    }

    /** It is an edit of its own, and is offered the next time. */
    @Test
    fun anotherEditOnThePresentTextStaysAfterTheSave() = test {
        server.left("The entry, another way.", "edit 7")
        server.left("The entry, changed.", "edit 7")
        val form = open(edit)
        assertEquals("The entry, changed." to "The entry, another way.", form.content to form.older)
        send(form).reaches(form)
        becomes(listOf("The entry, another way.")) { server.texts("edit 7") }
        aWhile()
        form.close()
        val next = open(edit)
        assertEquals("The entry, changed." to "The entry, another way.", next.content to next.older)
        assertEquals(listOf("The entry, another way."), server.texts("edit 7"))
    }

    @Test
    fun theOlderEditOnOfferGoesWithTheSave() = test {
        server.left("Another version of the entry.", "edit 7")
        server.text = "The entry, changed."
        val form = open(edit)
        assertEquals("The entry, changed." to "Another version of the entry.", form.content to form.older)
        form.type("The entry, changed again.")
        send(form).reaches(form)
        becomes(emptyList()) { server.texts("edit 7") }
        assertNull(form.older)
    }

    @Test
    fun anEditThatStaysGoesOnFromTheSettingsJustSaved() = test {
        val form = open(edit)
        form.choosePrivacy(PrivacyLevel.PUBLIC)
        form.type("The entry, longer.")
        val answer = send(form)
        form.type("The entry, longer still.")
        answer.reaches(form)
        becomes(listOf("The entry, longer still." to "The entry, longer."), "on what it is an edit now") {
            server.drafts.map { it.content to it.base }
        }
        form.chooseAIUsage(AIUsage.OFF)
        send(form).reaches(form)
        assertNull(form.error)
        assertEquals(
            listOf(listOf("The entry, longer.", "The entry.", "public", "chat"), listOf("The entry, longer still.", "The entry, longer.", "public", "none")),
            server.edits.map { body -> listOf("content", "base_content", "privacy_level", "ai_usage").map { body.field(it) } },
        )
    }

    /** The server doesn't store a change of the spaces around a text, and the next Save is of what it has. */
    @Test
    fun anEditThatStaysGoesOnFromTheTextTheServerHas() = test {
        val form = open(edit)
        form.choosePrivacy(PrivacyLevel.PUBLIC)
        form.type("The entry. ")
        val answer = send(form)
        form.type("The entry. And more.")
        answer.reaches(form)
        assertEquals("The entry.", form.base)
        send(form).reaches(form)
        assertNull(form.error)
        assertEquals(listOf("The entry.", "The entry."), server.edits.map { it.field("base_content") })
    }

    // Several forms at one place

    @Test
    fun twoFormsSideBySideEachStayWithTheirOwnText() = test {
        val left = open(newEntry)
        server.isOffline = true
        left.type("On the left.")
        // It opens without knowing of the other one's text.
        val right = open(newEntry)
        right.type("On the right.")
        server.isOffline = false
        left.drafts.flush()
        right.drafts.flush()
        assertEquals(listOf("On the left.", "On the right."), server.texts().sorted())
        send(left).reaches(left)
        // The right one has a text of its own since before that Send: it stays as it is, and the page of the left one goes on.
        assertEquals(1, went[left]?.size)
        assertFalse(left.saidSaved)
        assertEquals("On the right.", right.content)
        assertFalse(right.saidSaved)
        assertEquals(listOf("On the right."), server.texts())
    }

    /** What a recording has shows in both, and a choice made since in one of them counts in the other. */
    @Test
    fun theFormBehindHasTheSettingsOfTheRecordingToo() = test {
        val behind = open(textMode)
        behind.formDisappeared()
        server.left("Said aloud.", session = "s1", recorded = "private" to "none")
        val inFront = open(newEntry)
        for (form in listOf(inFront, behind)) {
            assertEquals("Said aloud." to "s1", form.content to form.streamingSessionId)
            assertEquals("private" to "none", form.shown)
        }
        inFront.chooseAIUsage(AIUsage.TRAIN)
        assertEquals("private" to "train", behind.shown)
        inFront.drafts.flush()
        assertEquals("private" to "train", behind.shown)
        assertEquals("private" to "train", open(newEntry).shown)
    }

    /** Text mode's form stays open behind Write New Entry with the same draft. */
    @Test
    fun whatIsChosenInOneFormCountsInTheOtherThatShowsTheSame() = test {
        val behind = open(textMode)
        behind.type(SENT)
        behind.drafts.flush()
        behind.formDisappeared()
        val inFront = open(newEntry)
        assertEquals(SENT, inFront.content)
        inFront.chooseAIUsage(AIUsage.OFF)
        assertEquals("before it is saved", "private" to "none", behind.shown)
        inFront.type(MORE)
        assertEquals(MORE, behind.content)
        inFront.close()
        becomes(listOf(MORE to "none")) { server.drafts.map { it.content to it.aiUsage } }
        send(behind).reaches(behind)
        assertEquals(listOf(MORE to ("private" to "none")), server.entries.map { it.content to it.settings })
        assertEquals(emptyList<String>(), server.texts())
    }

    /** The text was written in the other one and isn't saved yet: there is no connection, or it is on its way. */
    @Test
    fun whatIsChosenInOneFormCountsInTheOtherAlsoBeforeItsTextIsSaved() = test {
        for (isOnItsWay in listOf(false, true)) {
            val behind = open(textMode)
            val inFront = open(newEntry)
            val answer = CountDownLatch(1)
            if (isOnItsWay) {
                server.instead["POST /api/drafts/"] = { r -> server.now(r).also { answer.await(20, TimeUnit.SECONDS) } }
            } else {
                server.isOffline = true
            }
            behind.type(SENT)
            behind.drafts.saveSoon()
            if (isOnItsWay) assertTrue(eventually { server.texts() == listOf(SENT) }) else aWhile()
            assertEquals(SENT, inFront.content)
            inFront.chooseAIUsage(AIUsage.OFF)
            assertEquals("private" to "none", behind.shown)
            behind.choosePrivacy(PrivacyLevel.PUBLIC)
            assertEquals("public" to "none", inFront.shown)
            inFront.type(MORE)
            assertEquals(MORE, behind.content)
            answer.countDown()
            server.instead.clear()
            server.isOffline = false
            inFront.drafts.flush()
            becomes(listOf(MORE to ("public" to "none")), "one draft") { server.drafts.map { it.content to it.settings } }
            // Saved, they still show the same.
            behind.chooseAIUsage(AIUsage.TRAIN)
            assertEquals("public" to "train", inFront.shown)
            behind.chooseAIUsage(AIUsage.OFF)
            send(behind).reaches(behind)
            assertEquals(MORE to ("public" to "none"), server.entries.last().let { it.content to it.settings })
            assertEquals("", inFront.content)
            becomes(emptyList()) { server.texts() }
            server.entries.clear()
            behind.close()
            inFront.close()
        }
    }

    /** A form opens while the text is being sent; the server's answer to it, from before, comes in after the Send's. */
    @Test
    fun theSentTextDoesNotComeBackWithALateAnswer() = test {
        val first = open(newEntry)
        first.type(SENT)
        first.drafts.flush()
        val late = CountDownLatch(1)
        val asked = CountDownLatch(1)
        server.instead["GET /api/drafts/"] = { r ->
            server.now(r).also {
                asked.countDown()
                late.await(20, TimeUnit.SECONDS)
            }
        }
        val second = form(newEntry.config)
        val opens = session.launch { second.start() }
        assertTrue(eventually { asked.count == 0L })
        send(first).reaches(first)
        assertEquals(emptyList<String>(), server.texts())
        server.instead.remove("GET /api/drafts/")
        late.countDown()
        opens.join()
        assertEquals("" to "", first.content to second.content)
    }

    @Test
    fun aFormWithATextOfItsOwnFollowsNoOther() = test {
        val behind = open(textMode)
        behind.type(SENT)
        behind.drafts.flush()
        val inFront = open(newEntry)
        inFront.type(MORE)
        inFront.drafts.flush()
        assertEquals(MORE, behind.content)
        behind.type("Another thought.")
        assertEquals("an open form that shows the same goes along", "Another thought.", inFront.content)
        behind.discardDraft()
        // From here on each has its own: the one that opens doesn't get to know what isn't saved.
        server.isOffline = true
        behind.type("Behind.")
        val another = open(newEntry)
        assertEquals("", another.content)
        another.type("In front.")
        another.chooseAIUsage(AIUsage.OFF)
        behind.type("Still behind.")
        assertEquals("In front." to ("private" to "none"), another.content to another.shown)
        assertEquals("Still behind." to ("private" to "chat"), behind.content to behind.shown)
        assertEquals("Still behind.", inFront.content)
    }

    @Test
    fun discardedInOneFormItIsGoneInTheOther() = test {
        val behind = open(textMode)
        behind.type(SENT)
        behind.chooseAIUsage(AIUsage.OFF)
        behind.drafts.flush()
        val inFront = open(newEntry)
        inFront.discardDraft()
        assertEquals("", behind.content)
        assertEquals("private" to "chat", behind.shown)
        becomes(emptyList()) { server.texts() }
    }

    /** The one it was written in is sent: what is changed in the other one from then on is for an entry of its own. */
    @Test
    fun whatIsChangedInTheOtherFormWhileTheTextIsSentIsItsOwn() = test {
        server.instead["POST /api/drafts/"] = { server.noAnswer() }
        val behind = open(textMode)
        val inFront = open(newEntry)
        behind.type(SENT)
        assertEquals(SENT, inFront.content)
        val answer = send(behind)
        inFront.type(MORE)
        inFront.chooseAIUsage(AIUsage.OFF)
        assertEquals(SENT to ("private" to "chat"), behind.content to behind.shown)
        server.instead.clear()
        answer.reaches(behind)
        assertEquals(MORE to ("private" to "none"), inFront.content to inFront.shown)
        assertTrue(inFront.saidSaved)
        inFront.drafts.flush()
        becomes(listOf(MORE to "none")) { server.drafts.map { it.content to it.aiUsage } }
        assertEquals(listOf(SENT), server.entries.map { it.content })
        assertEquals("the form that sent has none", null, behind.drafts.text)
    }

    @Test
    fun discardedInOneFormBeforeItIsSavedItIsGoneInTheOther() = test {
        val behind = open(textMode)
        val inFront = open(newEntry)
        server.isOffline = true
        behind.type(SENT)
        assertEquals(SENT, inFront.content)
        inFront.discardDraft()
        assertEquals("" to "", inFront.content to behind.content)
        server.isOffline = false
        behind.drafts.flush()
        inFront.drafts.flush()
        behind.close()
        inFront.close()
        aWhile()
        assertEquals(emptyList<String>(), server.texts())
        assertEquals("", open(newEntry).content)
    }

    @Test
    fun theChangedTextSentBeforeTheFirstAnswerIsASecondEntry() = test {
        val (first, answer) = sent(newEntry)
        first.close()
        val again = open(newEntry)
        again.type(MORE)
        val second = send(again)
        answer.reaches(first)
        assertEquals("its own Send waits still", MORE, again.content)
        assertTrue(again.loading)
        assertEquals("the phone keeps its key", server.entries[1].key, SendKeys.copy(null, prefs))
        second.reaches(again)
        assertEquals(1, went[again]?.size)
        assertEquals(listOf(SENT, MORE), server.entries.map { it.content })
        becomes(null) { SendKeys.copy(null, prefs) }
        assertEquals(emptyList<String>(), server.texts())
    }

    @Test
    fun itsAnswerLostItIsSavedOnceWhenPressedAgain() = test {
        val (first, answer) = sent(newEntry)
        first.close()
        val again = open(newEntry)
        again.type(MORE)
        val second = send(again)
        answer.reaches(first)
        second.isLost()
        assertTrue(eventually { !again.loading })
        assertNotNull(again.error)
        send(again).reaches(again)
        assertEquals(1, went[again]?.size)
        assertEquals(listOf(SENT, MORE), server.entries.map { it.content })
    }

    // The deletion of what was sent

    @Test
    fun whenItTakesLongTheChangedTextIsThereAfterIt() = test {
        val (form, answer) = sent(newEntry)
        val through = CountDownLatch(1)
        server.instead["DELETE /api/drafts/"] = { r ->
            through.await(10, TimeUnit.SECONDS)
            server.now(r)
        }
        form.type(MORE)
        answer.arrives()
        assertTrue(eventually { !form.loading })
        assertEquals(MORE, form.content)
        through.countDown()
        becomes(listOf(MORE)) { server.texts() }
        aWhile()
        assertEquals(listOf(MORE), server.texts())
    }

    /** The answer to a save that was on its way when the text was sent: the draft it tells about is gone. */
    @Test
    fun aDraftThatIsGoneIsNotGoneOnWith() = test {
        val through = CountDownLatch(1)
        server.instead["POST /api/drafts/"] = { r ->
            server.now(r).also { through.await(10, TimeUnit.SECONDS) }
        }
        val form = open(newEntry)
        form.type(SENT)
        form.drafts.saveSoon()
        assertTrue(eventually { server.texts() == listOf(SENT) })
        val answer = send(form)
        answer.arrives()
        assertTrue(eventually { !form.loading })
        assertEquals("", form.content)
        through.countDown()
        becomes(emptyList()) { server.texts() }
        server.instead.clear()
        form.type("Something else.")
        form.drafts.flush()
        assertNull(backend.seen.last { it.call == "POST /api/drafts/" }.json!!.field("continues"))
        assertEquals(listOf("Something else."), server.texts())
    }

    @Test
    fun theNextFormAsksForADraftAfterIt() = test {
        val (form, answer) = sent(newEntry)
        val through = CountDownLatch(1)
        server.instead["DELETE /api/drafts/"] = { r ->
            through.await(10, TimeUnit.SECONDS)
            server.now(r)
        }
        answer.arrives()
        assertTrue(eventually { !form.loading })
        form.close()
        val next = form(newEntry.config)
        val opening = scope.launch { next.start() }
        aWhile()
        through.countDown()
        opening.join()
        assertEquals("", next.content)
        assertNull(next.older)
    }

    @Test
    fun sendAndDiscardDraftLeaveTheDraftThatLiesUnderTheOneShown() = test {
        for (place in listOf(newEntry, reply)) {
            server.left("An older one.", place.name)
            server.left("The newest.", place.name)
            val form = open(place)
            assertEquals("The newest." to "An older one.", form.content to form.older)
            send(form).reaches(form)
            becomes(listOf("An older one."), place) { server.texts(place.name) }
            form.close()

            server.left("Newer again.", place.name)
            val next = open(place)
            next.discardDraft()
            becomes(listOf("An older one."), place) { server.texts(place.name) }
            assertEquals("An older one.", next.older)
            // Discarded itself, it goes alone.
            next.type("Typed since.")
            next.drafts.flush()
            next.discardOlderDraft()
            becomes(listOf("Typed since."), place) { server.texts(place.name) }
            assertNull(next.older)
            next.close()
            forgetAll()
        }
    }

    // A dictation

    private val recorder = FakeRecorder(scope)

    private fun dictating(place: Place): NodeFormModel {
        server.instead["POST /api/drafts/streaming/init"] = { json(201, """{"session_id":"s1"}""") }
        server.instead["POST /api/drafts/streaming/s1/finalize"] = { json(200, "{}") }
        val streams = FakeStreams()
        return form(place.config, makeDictation = {
            DictationController(
                app, FakeDictationPlatform { recorder }, scope, streams.opener,
                DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0),
            )
        })
    }

    private suspend fun NodeFormModel.record() {
        dictationPressed(FakePermissions())
        assertTrue(eventually { dictation!!.state == DictationController.State.RECORDING })
    }

    private suspend fun NodeFormModel.stop(text: String) {
        server.instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"completed","content":"$text"}""") }
        server.left(text, session = "s1")
        dictationPressed(FakePermissions())
        assertTrue(eventually { content.endsWith(text) && !isRecording })
    }

    /** What was typed in the one isn't saved yet when the dictation of the other comes in: the text is still the recording's. */
    @Test
    fun aDictationAfterATextThatIsNotSavedKeepsItsRecording() = test {
        server.instead["POST /api/drafts/"] = { server.noAnswer() }
        val inFront = dictating(newEntry).also { it.start() }
        val behind = open(textMode)
        behind.type(SENT)
        assertEquals(SENT, inFront.content)
        inFront.record()
        server.instead.remove("POST /api/drafts/")
        inFront.stop("Said aloud.")
        val whole = inFront.content
        assertTrue(whole, whole.startsWith(SENT))
        assertEquals(whole to "s1", behind.content to behind.streamingSessionId)
        inFront.drafts.flush()
        becomes(listOf(whole to "s1")) { server.drafts.map { it.content to it.session } }
    }

    /** What was typed before a dictation stays with the form that dictates. */
    @Test
    fun discardedInOneFormItStaysInTheOneThatDictates() = test {
        server.instead["POST /api/drafts/"] = { server.noAnswer() }
        val behind = dictating(textMode).also { it.start() }
        val inFront = open(newEntry)
        behind.type(SENT)
        assertEquals(SENT, inFront.content)
        behind.record()
        inFront.discardDraft()
        assertEquals("" to SENT, inFront.content to behind.content)
        inFront.close()
        behind.close()
        server.instead.remove("POST /api/drafts/")
        assertEquals(SENT, open(newEntry).content)
    }

    /** While one of them dictates it follows nobody, and what was chosen in the other one then stays there. */
    @Test
    fun aFormThatMissedAChoiceDoesNotTakeItAway() = test {
        server.instead["POST /api/drafts/"] = { server.noAnswer() }
        val inFront = dictating(newEntry).also { it.start() }
        val behind = open(textMode)
        behind.type(SENT)
        assertEquals(SENT, inFront.content)
        inFront.record()
        behind.chooseAIUsage(AIUsage.OFF)
        recorder.outcome = UploadOutcome(produced = 0, stored = 0, failed = emptyList())
        inFront.dictationPressed(FakePermissions())
        assertTrue(eventually { !inFront.isRecording })
        inFront.choosePrivacy(PrivacyLevel.PUBLIC)
        assertEquals("public", inFront.shown.first)
        assertEquals("private" to "none", behind.shown)
        send(behind).reaches(behind)
        assertEquals("private" to "none", server.entries.single().settings)
    }

    @Test
    fun moreTypedAfterADictationWasSentIsATypedDraft() = test {
        for (closed in listOf(false, true)) {
            val form = dictating(newEntry)
            form.start()
            form.record()
            form.stop("Said aloud.")
            form.drafts.flush()
            assertEquals(listOf("s1"), server.drafts.map { it.session })
            val answer = send(form)
            assertTrue(calls.contains("POST /api/drafts/streaming/s1/save-as-node"))
            form.type("Said aloud. And typed.")
            if (closed) form.close()
            answer.reaches(form)
            becomes(listOf("Said aloud. And typed." to null)) { server.drafts.map { it.content to it.session } }
            if (!closed) {
                assertNull("its sound belongs to the entry", form.streamingSessionId)
                send(form).reaches(form)
                assertEquals("Said aloud. And typed.", server.entries[1].content)
                assertEquals("private" to "chat", server.entries[1].settings)
            }
            forgetAll()
            appEnds()
        }
    }

    @Test
    fun aDictationBegunInTheFormOpenedAgainIsLeftAloneByTheAnswer() = test {
        val (first, answer) = sent(newEntry)
        first.close()
        val again = dictating(newEntry)
        again.start()
        assertEquals(SENT, again.content)
        again.record()
        answer.reaches(first)
        assertNull("the page stays", went[first])
        assertTrue(again.isRecording)
        again.stop("Said aloud.")
        assertTrue(again.content, again.content.endsWith("Said aloud."))
        assertEquals("s1", again.streamingSessionId)
        again.close()
    }

    // A server from before

    /** It has one draft for the place, and deletes it whoever asks. */
    @Test
    fun atAnOlderServerTheChangedTextStaysToo() = test {
        server.isOld = true
        for (place in listOf(newEntry, reply)) {
            val (form, answer) = sent(place)
            form.type(MORE)
            form.drafts.flush()
            answer.reaches(form)
            assertEquals(MORE, form.content)
            assertTrue(form.saidSaved)
            becomes(listOf(MORE), place) { server.texts(place.name) }
            send(form).reaches(form)
            assertEquals(listOf(SENT, MORE), server.entries.map { it.content })
            becomes(emptyList(), place) { server.texts(place.name) }
            forgetAll()
            appEnds()
        }
    }

    @Test
    fun whatAFormIsCalledAndWhichChangeItSendsGoAlongWithEachSave() = test {
        prefs.setBool(PrefKey.AUTO_GENERATE, false)
        server.left("Yesterday.")
        val form = open(newEntry)
        form.type("Yesterday. Today.")
        form.drafts.flush()
        val save = body("POST /api/drafts/")!!
        assertTrue(save.field("continues")!!.contains("Yesterday."))
        assertEquals("5", save.field("user_id"))
        send(form).reaches(form)
        val deletion = backend.seen.last { it.method == "DELETE" }
        assertTrue("${deletion.query}", deletion.query!!.contains("form_key=${save.field("form_key")}"))
        assertTrue("${deletion.query}", deletion.query!!.contains("revision=${save.field("revision")}"))
        assertTrue("${deletion.query}", deletion.query!!.contains("shown="))
        assertTrue(calls.count { it.startsWith("GET /api/drafts/") } == 1)
    }
}
