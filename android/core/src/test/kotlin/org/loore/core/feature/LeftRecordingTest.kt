package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.LeftRecording
import org.loore.core.audio.RecordingOffer
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.ChosenSettings
import org.loore.core.model.Draft
import org.loore.core.model.PrivacyLevel
import org.loore.core.voice.FakeRecordingHooks
import org.loore.core.voice.InterruptedDraft
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

private const val PLACE = "GET /api/drafts/"
private const val SAVE = "POST /api/drafts/"
private const val CLAIM = "POST /api/drafts/streaming/s1/claim"
private const val RELEASE = "POST /api/drafts/streaming/s1/release"
private const val SETTINGS = "POST /api/drafts/streaming/s1/settings"
private const val ASK = "POST /api/drafts/streaming/s1/transcribe-remaining"
private const val LOOK = "GET /api/drafts/streaming/s1/status"
private const val DISCARD = "DELETE /api/drafts/streaming/s1/discard"
private const val SEND = "POST /api/drafts/streaming/s1/save-as-node"
private const val SEND_TYPED = "POST /api/textmode/start"
private const val HEADING = "# 2026-12-25 07:00:00 Voice note"

/**
 * A recording that waits in a writing form's place (#389, #752, A.247; port of
 * `LeftRecordingTests.swift`): the form asks first, as the web's does. Its text
 * goes after what is typed and replaces none of it, and the entry gets its audio.
 */
class LeftRecordingTest : StubbedAppTest() {
    private val hooks = FakeRecordingHooks()
    private val answers = ConcurrentHashMap<String, () -> MockResponse>()

    /** How far the form's clock is ahead: it gives up on a text after five minutes without anything new. */
    @Volatile
    private var ahead = 0L

    @Before
    fun standIn() {
        app.useForTesting(USER.copy(defaultPrivacyLevel = PrivacyLevel.PUBLIC, defaultAIUsage = AIUsage.CHAT))
        app.recordingHooks = hooks
        backend.stub { r -> answers[r.call]?.invoke() ?: json(404, """{"error":"unexpected ${r.call}"}""") }
        place(null)
        answer(SAVE, 200, """{"id":5,"content":"","version":"5-saved","updated_at":"2026-12-25T10:00:00Z"}""")
        for (call in listOf(CLAIM, RELEASE, SETTINGS, ASK, DISCARD, "DELETE /api/drafts/")) answer(call)
        answer(SEND, 201, """{"id":20}""")
        answer(SEND_TYPED, 202, """{"user_node_id":21}""")
    }

    private fun answer(call: String, status: Int = 200, body: String = "{}", afterMs: Long = 0) {
        answers[call] = { json(status, body).setHeadersDelay(afterMs, TimeUnit.MILLISECONDS) }
    }

    /** The draft of the form's place (null: none), and what waits beside it. */
    private fun place(draft: String?, beside: String? = null) = answer(
        PLACE, if (draft == null) 404 else 200,
        listOfNotNull(draft ?: """"error":"No draft found"""", beside).joinToString(",", "{", "}"),
    )

    private fun draft(content: String, vararg more: String): String =
        (listOf(""""id":5,"content":"$content","version":"5-$content","updated_at":"2026-12-25T09:00:00Z"""") + more).joinToString(",")

    private fun privacy(level: String) = """"privacy_level":"$level""""
    private fun usage(ai: String) = """"ai_usage":"$ai""""
    private val nothingChosen = """"privacy_level":null,"ai_usage":null"""

    /** What a recording has, which the server names beside each. */
    private fun recorded(level: String, ai: String) = """"recorded":{${privacy(level)},${usage(ai)}}"""
    private fun ended(id: String = "s1") = """"session_id":"$id""""
    private fun unfinished(id: String = "s1") = """"session_id":"$id","has_stored_chunks":true"""

    /** In the form's place, nobody ended it. */
    private fun leftBehind(textSoFar: String = "The first part.", vararg more: String) = place(draft(textSoFar, unfinished(), *more))

    /** Another device holds it; nothing else is in the form's place. */
    private fun heldElsewhere(more: String = "") = place(null, """"live_elsewhere":{"id":3,"session_id":"s1","chunk_count":4$more}""")

    /** The recording's text as the server has it: a paragraph for each piece. */
    private fun status(state: String, text: String, more: String = "") = answer(
        LOOK, 200, """{"session_id":"s1","streaming_status":"$state","content":"${text.replace("\n", "\\n")}","chunks":[]$more}""",
    )

    /** [running]: the app's, for forms that know of each other. */
    private fun form(
        config: NodeFormConfig = WriteNewEntry.config(craftMode = true),
        running: UnsavedDrafts = UnsavedDrafts(app.api, scope, intervalMs = 60_000),
        againMs: Long = 60_000,
    ) = NodeFormModel(
        config, app, scope, debounceMs = 60_000, intervalMs = againMs, unsavedDrafts = running,
        leftRecording = LeftRecording(app.api, hooks, lookAgainAfterMs = 20) { System.currentTimeMillis() + ahead },
    )

    /** [againMs]: when a choice for a recording that got no answer goes again. */
    private suspend fun open(againMs: Long = 60_000): NodeFormModel = form(againMs = againMs).also {
        it.start()
        it.formAppeared()
    }

    private fun NodeFormModel.type(text: String) = contentChanged(content, text)

    private suspend fun recover(model: NodeFormModel) {
        model.takeRecording()
        model.offerJob!!.join()
    }

    private suspend fun dismiss(model: NodeFormModel) {
        model.dismissRecording()
        model.offerJob!!.join()
    }

    /** What the two selectors show. */
    private val NodeFormModel.shown get() = "${privacy.raw} ${aiUsage.raw}"
    private val NodeFormModel.problem get() = state.value.offerProblem
    private val NodeFormModel.note get() = state.value.recordingNote

    private fun JsonObject.str(key: String): String? = this[key]?.jsonPrimitive?.contentOrNull

    /** The settings that the last request names as not chosen for the recording itself. */
    private fun onlyStricter(): List<String>? = body(SETTINGS)!!["only_stricter"]?.jsonArray?.map { it.jsonPrimitive.content }

    // The offer

    @Test
    fun theFormAsksBeforeARecordingsTextComesIn() = test {
        leftBehind("The first part.", privacy("private"))
        val model = open()
        assertEquals("what is text already isn't all of it", "", model.content)
        assertNull(model.streamingSessionId)
        assertEquals("public chat", model.shown)
        assertEquals(
            RecordingOffer("Unfinished Voice recording", "Recover turns the recording into text in this box.", "Recover", "Discard"),
            model.offer,
        )
        assertFalse(calls.contains(ASK))

        status("completed", "The first part. And the rest.")
        recover(model)
        assertEquals("The first part. And the rest.", model.content)
        assertEquals("s1", model.streamingSessionId)
        assertEquals("what was chosen for it", "private chat", model.shown)
        assertNull(model.offer)
        assertNull(model.problem)
        assertTrue(model.hasDraft)
    }

    @Test
    fun itsTextGoesAfterWhatIsTyped() = test {
        leftBehind("")
        status("finalizing", "One.")
        val model = open()
        model.type("Typed")
        assertNotNull("typing doesn't take the offer away", model.offer)
        model.takeRecording()
        // A letter on its way when the button was pressed.
        model.type("Typed.")
        assertTrue(eventually { model.content == "Typed.\n\nOne." })
        assertNull(model.offer)
        assertTrue(model.isRecoveringAudio)
        assertFalse(model.canSubmit)
        assertTrue(model.dictationDisabled)
        assertEquals(NodeFormModel.RECOVERING, model.audioDisabledReason)

        status("completed", "One.\n\nTwo.")
        model.offerJob!!.join()
        assertEquals("Typed.\n\nOne.\n\nTwo.", model.content)
        assertTrue(model.canSubmit)
        assertNull(model.audioDisabledReason)

        // Saved with both, and sent with its audio.
        model.drafts.flush()
        assertEquals(model.content, body(SAVE)?.str("content"))
        model.submit()
        assertEquals("Typed.\n\nOne.\n\nTwo.", body(SEND)?.str("content"))
        assertNull(model.error)
        assertTrue("the deletion names the entry", eventually { "entry_id=20" in backend.seen.lastOrNull { it.method == "DELETE" }?.query.orEmpty() })
    }

    @Test
    fun noWordsWereHeard() = test {
        leftBehind("", privacy("private"))
        status("completed", "")
        val model = open()
        model.type("Typed.")
        recover(model)
        assertEquals("Typed.", model.content)
        assertEquals("Loore didn't hear any words in this recording. Its audio is saved with what you write and send here.", model.problem)
        assertEquals("its settings go with its sound", "private chat", model.shown)
        model.drafts.flush()
        assertEquals("private" to "chat", body(SAVE)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        model.submit()
        assertTrue(calls.contains(SEND))
        assertNull(model.problem)
    }

    @Test
    fun withoutWordsItCanBeDiscardedAtOnce() = test {
        leftBehind("")
        status("completed", "")
        val model = open()
        recover(model)
        assertTrue(model.hasDraft)
        model.discardPressed()
        assertTrue(eventually { calls.contains("DELETE /api/drafts/") })
        assertNull(model.problem)
        assertFalse(model.hasDraft)
        assertNull("the next Send is of a typed text", model.streamingSessionId)
    }

    // Another device holds it

    @Test
    fun aRecordingHeldElsewhereIsContinuedHere() = test {
        heldElsewhere(""",${privacy("private")},${usage("none")}""")
        status("completed", "Spoken there.")
        val model = open()
        assertEquals(
            RecordingOffer(
                "You have a recording open in another tab or on another device.",
                "Continue it here, and it stops there. The recording is turned into text in this box.",
                "Continue here", "Leave it there",
            ),
            model.offer,
        )
        recover(model)
        assertEquals(
            listOf("claim", "release", "transcribe-remaining"),
            calls.filter { "/streaming/" in it && it != LOOK }.map { it.substringAfterLast("/") },
        )
        assertEquals(true, body(CLAIM)?.get("take_over")?.jsonPrimitive?.boolean)
        assertEquals("PHONE", body(CLAIM)?.str("device_key"))
        assertEquals("device_key=PHONE", backend.seen.last { it.call == RELEASE }.query)
        assertEquals("Spoken there.", model.content)
        assertEquals("private none", model.shown)
    }

    /** The other device may have changed them since; now it is a draft of this place. */
    @Test
    fun itsSettingsAreReadAgainOnceItIsHere() = test {
        heldElsewhere()
        status("completed", "Spoken there.")
        answer(ASK, afterMs = 200)
        val model = open()
        model.takeRecording()
        assertTrue(eventually { calls.contains(RELEASE) })
        leftBehind("The first part.", privacy("private"))
        model.offerJob!!.join()
        assertEquals("private chat", model.shown)
    }

    /**
     * The account's settings, or those of the entry above, were made stricter on another device, and this app still has
     * the ones from before: null says that the recording has the server's. It names what the recording has beside that.
     */
    @Test
    fun itsSettingsAreTheOnesItHasAndNotTheAppsOwn() = test {
        status("completed", "Spoken.", more = """,${recorded("private", "none")}""")
        val offered = draft("", unfinished(), nothingChosen, recorded("private", "none"))
        val ended = draft("Spoken.", ended(), nothingChosen, recorded("private", "none"))
        val older = """"older_draft":{"id":4,"content":"Spoken.","updated_at":"2026-12-24T09:00:00Z",${ended()},$nothingChosen,${recorded("private", "none")}}"""
        for (found in listOf(offered, ended, draft("", unfinished("s2"), recorded("public", "chat"), older))) {
            backend.seen.clear()
            place(found)
            val model = open()
            if (model.content.isEmpty()) recover(model)
            assertEquals("Spoken.", model.content)
            assertEquals("private none", model.shown)
            model.type("Spoken. And more.")
            model.drafts.flush()
            assertEquals("private" to "none", body(SAVE)!!.let { it.str("privacy_level") to it.str("ai_usage") })
            model.submit()
            assertEquals("private" to "none", body(SEND)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        }
    }

    /** Made stricter elsewhere since it was offered, and the second question for it gets no answer. */
    @Test
    fun itsSettingsAreReadWithItsText() = test {
        place(draft("", unfinished(), nothingChosen, recorded("public", "train")))
        status("completed", "Spoken.", more = """,${recorded("private", "none")}""")
        val model = open()
        answer(PLACE, 503)
        recover(model)
        assertEquals("Spoken.", model.content)
        assertEquals("private none", model.shown)
    }

    /** A choice made after "Recover" is newer than that answer. */
    @Test
    fun aChoiceSinceCountsForTheWholeAlsoBesideThem() = test {
        place(draft("", unfinished(), nothingChosen, recorded("private", "none")))
        status("finalizing", "Spo", more = """,${recorded("private", "none")}""")
        val model = open()
        model.takeRecording()
        assertTrue(eventually { model.content == "Spo" })
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        assertTrue(eventually { calls.contains(SETTINGS) })
        status("completed", "Spoken.", more = """,${recorded("public", "none")}""")
        model.offerJob!!.join()
        assertEquals("Spoken.", model.content)
        assertEquals("public none", model.shown)
    }

    /** The form's own None is on its way, then None is chosen for the recording itself: that has to go too. */
    @Test
    fun theSameChosenForTheRecordingItselfGoesToo() = test {
        place(draft("", unfinished(), nothingChosen, recorded("public", "train")))
        status("finalizing", "Spo", more = """,${recorded("public", "train")}""")
        val model = open()
        model.chooseAIUsage(AIUsage.OFF)
        answer(SETTINGS, afterMs = 200)
        model.takeRecording()
        assertTrue(eventually { calls.contains(SETTINGS) })
        assertEquals(listOf("ai_usage"), onlyStricter())
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { calls.count { it == SETTINGS } == 2 })
        assertEquals("none", body(SETTINGS)!!.str("ai_usage"))
        assertNull(onlyStricter())
        model.leave()
    }

    /** It has no answer yet, so what the server says is from before it. */
    @Test
    fun aChoiceSinceThatHasNotArrivedCountsToo() = test {
        place(draft("", unfinished(), nothingChosen, recorded("private", "none")))
        status("finalizing", "Spo", more = """,${recorded("private", "none")}""")
        answer(SETTINGS, 503)
        val model = open()
        model.takeRecording()
        assertTrue(eventually { model.content == "Spo" })
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        status("completed", "Spoken.", more = """,${recorded("private", "none")}""")
        model.offerJob!!.join()
        assertEquals("public none", model.shown)
    }

    /** Chat was chosen here and has arrived, then None on another device: neither the next choice nor the text brings Chat back. */
    @Test
    fun noneChosenElsewhereAfterAChoiceHereStays() = test {
        place(draft("", unfinished(), nothingChosen, recorded("public", "train")))
        status("finalizing", "Spo", more = """,${recorded("public", "train")}""")
        val model = open()
        model.takeRecording()
        assertTrue(eventually { model.content == "Spo" })
        fun told() = backend.seen.filter { it.call == SETTINGS }.map { "${it.json!!.str("privacy_level")} ${it.json!!.str("ai_usage")}" }
        model.chooseAIUsage(AIUsage.CHAT)
        assertTrue(eventually { told() == listOf("null chat") })
        delay(50)
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue("${told()}", eventually { told().size == 2 })
        assertEquals("each goes once, alone", listOf("null chat", "private null"), told())
        status("completed", "Spoken.", more = """,${recorded("private", "none")}""")
        model.offerJob!!.join()
        assertEquals("private none", model.shown)
        model.drafts.flush()
        assertEquals("private" to "none", body(SAVE)!!.let { it.str("privacy_level") to it.str("ai_usage") })
    }

    /**
     * The account's settings, or those of the entry above, became as strict as the recording's on another device. A
     * server from before then names none for it, and this app still has the ones from before.
     */
    @Test
    fun aSecondAnswerThatNamesNoneLeavesWhatTheOfferSaid() = test {
        status("completed", "Spoken.")
        answer("GET /api/nodes/7", body = """{"id":7,"content":"p","user":{"id":5,"username":"seowriter"},${privacy("public")},${usage("chat")}}""")
        for (config in listOf(WriteNewEntry.config(craftMode = true), NodeFormConfig(parentId = 7))) {
            leftBehind("", privacy("private"), usage("none"))
            val model = form(config)
            model.start()
            assertEquals("public chat", model.shown)
            leftBehind("", """"privacy_level":null""", """"ai_usage":null""")
            recover(model)
            assertEquals("Spoken.", model.content)
            assertEquals("private none", model.shown)
            model.drafts.flush()
            assertEquals("private" to "none", body(SAVE)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        }
    }

    @Test
    fun leaveItThereDeletesNothing() = test {
        heldElsewhere()
        val model = open()
        model.type("Typed.")
        model.dismissRecording()
        assertNull(model.offer)
        assertEquals("Typed.", model.content)
        delay(50)
        assertEquals("nothing more is asked", 1, calls.count { it == PLACE })
        assertFalse(calls.any { "/streaming/" in it || it.startsWith("DELETE") })
        assertNotNull("a form opened later offers it", open().offer)
    }

    // Discard

    @Test
    fun aDiscardThatIsRefusedSaysSoAndTheOfferStays() = test {
        leftBehind()
        val model = open()
        val refusals = listOf(
            Triple(409, """{"error":"${LeftRecording.GOES_ON}","code":"session_live"}""", LeftRecording.GOES_ON),
            Triple(503, """{"error":"Internal server error"}""", "The recording couldn't be discarded. Please try again."),
        )
        for ((code, body, words) in refusals) {
            answer(DISCARD, code, body)
            model.dismissRecording()
            assertTrue(model.state.value.isDiscardingRecording)
            model.offerJob!!.join()
            assertEquals(words, model.problem)
            assertNotNull(model.offer)
            assertFalse(model.state.value.isDiscardingRecording)
        }
        assertTrue("its audio here stays, too", hooks.log.none { it.startsWith("forget") })
        // Gone already: discarded or sent elsewhere.
        answer(DISCARD, 404)
        place(null)
        dismiss(model)
        assertNull(model.problem)
        assertNull(model.offer)
        assertTrue("forget s1" in hooks.log)
        assertEquals("device_key=PHONE", backend.seen.last { it.call == DISCARD }.query)
    }

    /** The recording hid it, and the next letter would have been saved over it. */
    @Test
    fun theTypedDraftARecordingHidIsShownAfterDiscard() = test {
        for (typed in listOf("", "Typed now.")) {
            leftBehind()
            val model = open()
            if (typed.isNotEmpty()) model.type(typed)
            place(draft("Typed yesterday.", privacy("private")))
            dismiss(model)
            assertNull(model.offer)
            assertEquals(typed.ifEmpty { "Typed yesterday." }, model.content)
            assertEquals(if (typed.isEmpty()) "private chat" else "public chat", model.shown)
            assertEquals("offered below what was typed since", if (typed.isEmpty()) null else "Typed yesterday.", model.olderDraft?.content)
            assertNull(model.streamingSessionId)
        }
    }

    @Test
    fun anotherOneIsOfferedNext() = test {
        leftBehind()
        val model = open()
        place(draft("", unfinished("s2"), """"note":"This part came late.""""))
        dismiss(model)
        assertEquals("This part came late. Recover turns the recording into text in this box.", model.offer?.note)
    }

    /** An entry has the audio of one recording. */
    @Test
    fun anotherOneWaitsUntilTheTextOfTheFirstIsSentOrDiscarded() = test {
        leftBehind("")
        status("completed", "Spoken.")
        val model = open()
        model.takeRecording()
        place(draft("Spoken.", ended(), """"interrupted":{"id":9,"session_id":"s2","note":"This part came late."}"""))
        model.offerJob!!.join()
        assertEquals("s1", model.streamingSessionId)
        assertNull(model.offer)
        model.discardDraft()
        assertEquals("This part came late. Recover turns the recording into text in this box.", model.offer?.note)
    }

    // A typed text and a recording in one place (#1027)

    /** Typed, then dictated, and the app was ended before Stop. */
    private fun typedAndLeftBehind(recordingIsNewer: Boolean) {
        if (recordingIsNewer) {
            val text = """{"id":4,"content":"Typed.","version":"4-Typed.","updated_at":"2026-12-24T09:00:00Z",${usage("none")}}"""
            leftBehind("Spok", privacy("private"), """"older_draft":$text""")
        } else {
            place(draft("Typed.", usage("none"), """"interrupted":{"id":8,"session_id":"s1","chunk_count":2,${privacy("private")}}"""))
        }
        status("completed", "Spoken.")
    }

    /** Whichever of the two is newer. */
    @Test
    fun theTextStandsInTheBoxAndTheRecordingIsOffered() = test {
        for (recordingIsNewer in listOf(true, false)) {
            backend.seen.clear()
            typedAndLeftBehind(recordingIsNewer)
            val model = open()
            assertEquals("Typed.", model.content)
            assertEquals("chosen for it", "public none", model.shown)
            assertEquals("Recover", model.offer?.goOn)

            recover(model)
            assertEquals("Typed.\n\nSpoken.", model.content)
            assertEquals("s1", model.streamingSessionId)
            assertEquals("the stricter of the two", "private none", model.shown)
            assertTrue(eventually { calls.contains(SETTINGS) })
            assertEquals("it is private already", null to "none", body(SETTINGS)!!.let { it.str("privacy_level") to it.str("ai_usage") })
            assertEquals("chosen for what was typed", listOf("ai_usage"), onlyStricter())
        }
    }

    @Test
    fun discardAtTheOfferLeavesTheTextInTheBox() = test {
        for (recordingIsNewer in listOf(true, false)) {
            typedAndLeftBehind(recordingIsNewer)
            val model = open()
            model.type("Typed. And more.")
            place(draft("Typed.", usage("none")))
            dismiss(model)
            assertNull(model.offer)
            assertEquals("Typed. And more.", model.content)
            assertEquals("public none", model.shown)
        }
        assertFalse(calls.contains("DELETE /api/drafts/"))
    }

    /** What lies under a recording comes with the same answer. */
    @Test
    fun theFormAsksOnceAndNamesItselfAndThisPhone() = test {
        for (find in listOf({ place(draft("Typed.")) }, { typedAndLeftBehind(false) }, { typedAndLeftBehind(true) })) {
            backend.seen.clear()
            find()
            val model = open()
            val asked = backend.seen.single { it.call == PLACE }.query.orEmpty()
            assertTrue(asked, "device_key=PHONE" in asked && "form_key=${model.drafts.writing.key}" in asked)
        }
    }

    /** Also where nothing is typed. A choice made with its words in view counts as any other. */
    @Test
    fun aChoiceMadeBeforeItsWordsCameDoesNotOpenThem() = test {
        for (isOver in listOf(true, false)) {
            backend.seen.clear()
            val its = arrayOf(privacy("private"), usage("none"))
            if (isOver) place(draft("Spoken.", ended(), *its)) else leftBehind("", *its)
            status("completed", "Spoken.")
            val model = form()
            model.choosePrivacy(PrivacyLevel.PUBLIC)
            model.chooseAIUsage(AIUsage.TRAIN)
            model.start()
            if (!isOver) recover(model)
            assertEquals("Spoken.", model.content)
            assertEquals("private none", model.shown)
            model.choosePrivacy(PrivacyLevel.PUBLIC)
            assertEquals("public none", model.shown)
            model.submit()
            assertEquals("public" to "none", body(SEND)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        }
    }

    // The text doesn't come

    /**
     * Its words stand in the person's own text, and in the draft of it, only with all of them and with its settings:
     * until then the box is closed.
     */
    @Test
    fun nothingOfItStaysWhenItsTextDoesNotCome() = test {
        val waysOut = mapOf<String, suspend (NodeFormModel) -> Unit>(
            "nothing new for five minutes" to {
                ahead += 2 * LeftRecording.NOTHING_NEW_FOR_MS
                it.offerJob!!.join()
            },
            "recorded on elsewhere" to {
                status("recording", "One. Two.", more = ""","live":true""")
                it.offerJob!!.join()
            },
            "the form is left" to { it.leave() },
        )
        for ((why, ends) in waysOut) for (typed in listOf("", "Typed.")) {
            leftBehind("", privacy("private"), usage("none"))
            status("finalizing", "One. Two.")
            val model = open()
            if (typed.isNotEmpty()) model.type(typed)
            model.takeRecording()
            val withItsWords = if (typed.isEmpty()) "One. Two." else "$typed\n\nOne. Two."
            assertTrue(eventually { model.content == withItsWords })
            backend.seen.clear()
            for (change in listOf(withItsWords.replace("One.", "One, corrected."), "$withItsWords\n\nBelow.", "")) {
                model.type(change)
                assertEquals(why, withItsWords, model.content)
            }
            ends(model)
            assertEquals(why, typed, model.content)
            assertEquals(why, "public chat", model.shown)
            model.type("$typed More.")
            model.drafts.flush()
            model.submit()
            assertTrue("$why: ${backend.seen}", backend.seen.none { "One" in it.body })
            assertEquals(why, "public" to "chat", body(SEND_TYPED)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        }
    }

    /** It has that when its text comes in the end, although something else was chosen for what is typed since. */
    @Test
    fun aStricterChoiceMadeAfterItDidNotComeHoldsWhenItComes() = test {
        for (serverSays in listOf(true, false)) {
            backend.seen.clear()
            leftBehind("")
            status("finalizing", "One.")
            val model = open()
            model.takeRecording()
            assertTrue(eventually { model.content == "One." })
            ahead += 2 * LeftRecording.NOTHING_NEW_FOR_MS
            model.offerJob!!.join()
            assertEquals(LeftRecording.NOT_READY, model.problem)
            model.chooseAIUsage(AIUsage.OFF)
            assertTrue(eventually { calls.contains(SETTINGS) })
            if (serverSays) leftBehind("", usage("none")) else answer(PLACE, 503)
            model.chooseAIUsage(AIUsage.TRAIN)
            assertEquals("public train", model.shown)
            status("completed", "One.")
            recover(model)
            assertEquals("One.", model.content)
            assertEquals("public none", model.shown)
            assertEquals("a more open one never reaches it", 1, calls.count { it == SETTINGS })
        }
    }

    /** Private already, although none was chosen for it by hand: a choice for what is typed since doesn't open it. */
    @Test
    fun aChoiceMadeAfterItDidNotComeIsMeasuredByWhatItHas() = test {
        place(draft("", unfinished(), nothingChosen, recorded("private", "chat")))
        val model = open()
        answer(ASK, 503)
        recover(model)
        assertNotNull(model.offer)
        model.choosePrivacy(PrivacyLevel.CIRCLES)
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { calls.contains(SETTINGS) })
        assertEquals(null to "none", body(SETTINGS)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        assertEquals(listOf("ai_usage"), onlyStricter())
        assertEquals("circles none", model.shown)
    }

    /** What was chosen in the form before is for something else: None chosen elsewhere since the offer stays. */
    @Test
    fun aStricterOneChosenElsewhereMeanwhileStays() = test {
        for (arrives in listOf(true, false)) {
            backend.seen.clear()
            place(draft("", unfinished(), nothingChosen, recorded("public", "train")))
            status("completed", "Spoken.", more = """,${recorded("public", "none")}""")
            answer(SETTINGS, if (arrives) 200 else 503)
            val model = open()
            model.chooseAIUsage(AIUsage.CHAT)
            answer(PLACE, 503)
            recover(model)
            assertEquals("Spoken.", model.content)
            assertEquals("public none", model.shown)
            assertTrue(eventually { calls.contains(SETTINGS) })
            assertEquals(null to "chat", body(SETTINGS)!!.let { it.str("privacy_level") to it.str("ai_usage") })
            assertEquals(listOf("ai_usage"), onlyStricter())
        }
    }

    /** Chosen after "Recover", it is for the recording itself, also where the one from before has not arrived yet. */
    @Test
    fun aChoiceSinceIsForTheRecordingItself() = test {
        place(draft("", unfinished(), nothingChosen, recorded("public", "train")))
        status("finalizing", "Spo", more = """,${recorded("public", "train")}""")
        answer(SETTINGS, 503)
        val model = open(againMs = 30)
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.chooseAIUsage(AIUsage.CHAT)
        model.takeRecording()
        assertTrue(eventually { calls.contains(SETTINGS) && model.content == "Spo" })
        assertEquals(listOf("privacy_level", "ai_usage"), onlyStricter())
        model.chooseAIUsage(AIUsage.TRAIN)
        assertTrue(eventually { body(SETTINGS)!!.str("ai_usage") == "train" })
        assertEquals("private", body(SETTINGS)!!.str("privacy_level"))
        assertEquals(listOf("privacy_level"), onlyStricter())
        status("completed", "Spoken.", more = """,${recorded("private", "train")}""")
        model.offerJob!!.join()
        assertEquals("private train", model.shown)
    }

    /** Also when the form had another dictation in between, and the second question gets no answer. */
    @Test
    fun itKeepsThatWhileSomethingElseIsDictated() = test {
        leftBehind("")
        status("completed", "Spoken.")
        val model = open()
        answer(ASK, 503)
        recover(model)
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { calls.contains(SETTINGS) })
        model.dictationStarted()
        model.dictationFinished("s9", "Other.")
        model.discardDraft()
        assertEquals("public chat", model.shown)
        assertNotNull(model.offer)
        answer(ASK)
        answer(PLACE, 503)
        recover(model)
        assertEquals("Spoken.", model.content)
        assertEquals("private chat", model.shown)
    }

    /** Its text is there when the next form opens, and what was chosen in the one before is still on its way to it. */
    @Test
    fun aChoiceThatHasNotArrivedYetIsInTheNextForm() = test {
        leftBehind("")
        status("finalizing", "One.")
        answer(SETTINGS, 503)
        val running = UnsavedDrafts(app.api, scope, intervalMs = 60_000)
        val first = form(running = running)
        first.start()
        first.takeRecording()
        assertTrue(eventually { first.content == "One." })
        first.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { calls.contains(SETTINGS) })
        first.leave()
        first.drafts.close()
        place(draft("One.", ended()))
        val next = form(running = running)
        next.start()
        assertEquals("One.", next.content)
        assertEquals("public none", next.shown)
        assertTrue("and is saved with the text", eventually { calls.contains(SAVE) })
        assertEquals("none", body(SAVE)!!.str("ai_usage"))
        next.submit()
        assertEquals("public" to "none", body(SEND)!!.let { it.str("privacy_level") to it.str("ai_usage") })
    }

    /** What was chosen for the recording comes with its text: the next typed text doesn't go out as public with it. */
    @Test
    fun itsSettingsStayWithARecordingWhoseTextDoesNotCome() = test {
        app.useForTesting(USER.copy(defaultPrivacyLevel = PrivacyLevel.PRIVATE, defaultAIUsage = AIUsage.CHAT))
        leftBehind("", privacy("public"), usage("train"))
        status("finalizing", "One.")
        val model = open()
        model.takeRecording()
        assertTrue(eventually { model.content == "One." })
        assertEquals("private chat", model.shown)
        place(null)
        status("recording", "One.", more = ""","live":true""")
        model.offerJob!!.join()
        assertEquals("", model.content)
        assertEquals("private chat", model.shown)
        model.type("Typed.")
        model.submit()
        assertEquals("private" to "chat", body(SEND_TYPED)!!.let { it.str("privacy_level") to it.str("ai_usage") })
        assertFalse(calls.contains(SETTINGS))
    }

    @Test
    fun theBoxIsAsBeforeAndTheRecordingIsOfferedAgain() = test {
        leftBehind()
        val model = open()
        model.type("Typed.")
        val refusals = listOf(
            Triple(503, "{}", "The recording couldn't be turned into text. Please try again."),
            Triple(402, """{"error":"monthly_spend_limit_reached","message":"No more this month."}""", "No more this month."),
        )
        for ((code, body, words) in refusals) {
            answer(ASK, code, body)
            recover(model)
            assertEquals(words, model.problem)
            assertEquals("Typed.", model.content)
            assertNotNull(model.offer)
            assertNull(model.streamingSessionId)
            // Other text goes out as it is, and the recording stays where it is.
            assertTrue(model.canSubmit)
        }
        answer(ASK)
        status("completed", "Spoken.")
        recover(model)
        assertEquals("Typed.\n\nSpoken.", model.content)
        assertNull(model.problem)
    }

    @Test
    fun aRecordingTheFormDoesNotGetIsNotOfferedAgain() = test {
        val refusals = listOf(
            Triple(409, "session_live", LeftRecording.GOES_ON), Triple(404, "session_not_found", LeftRecording.ENDED),
            Triple(400, "session_not_active", LeftRecording.ENDED), Triple(404, "", LeftRecording.ENDED),
            Triple(409, "recording_held", "Open Voice to continue or discard this recording."),
        )
        for ((code, why, words) in refusals) {
            leftBehind()
            val model = open()
            model.type("Typed.")
            answer(ASK, code, """{"error":"no","code":"$why"}""")
            place(null)
            recover(model)
            assertEquals(why, words, model.problem)
            assertEquals(why, "Typed.", model.content)
            assertNull(why, model.offer)
        }
    }

    /** Resumed on the device it came from, while this form waits for its text. */
    @Test
    fun somebodyGoesOnRecordingIt() = test {
        leftBehind("")
        status("finalizing", "One.")
        val model = open()
        model.type("Typed.")
        model.takeRecording()
        assertTrue(eventually { model.content == "Typed.\n\nOne." })
        place(null)
        status("recording", "One.", more = ""","live":true""")
        model.offerJob!!.join()
        assertEquals("Typed.", model.content)
        assertEquals(LeftRecording.GOES_ON, model.problem)
        assertNull(model.streamingSessionId)
    }

    /** Only an answer says that nothing is new. */
    @Test
    fun aFormGivesUpOnlyWhenTheServerHasNothingNewForFiveMinutes() = test {
        val recording = InterruptedDraft.from(LooreJson.parseObject("""{"id":3,"session_id":"s1"}"""))
        // Half a minute passes with each look.
        var time = 0L
        val left = LeftRecording(app.api, null, lookAgainAfterMs = 1) { time += 30_000; time }
        suspend fun text() = left.text(recording, accepted = {}, onText = {})
        val looks = { calls.count { it == LOOK } }

        status("finalizing", "One.")
        assertEquals(LeftRecording.Outcome.Stays("The text of this recording isn't ready yet. Please try again in a few minutes."), text())
        assertEquals(11, looks())

        // Something new each time, or no answer at all.
        val more = AtomicInteger()
        val endless = listOf(
            { json(200, """{"session_id":"s1","streaming_status":"finalizing","content":"One.","completed_chunks":${more.incrementAndGet()}}""") },
            { json(503, "{}") },
        )
        for (answer in endless) {
            backend.seen.clear()
            answers[LOOK] = answer
            val asking = launch { text() }
            assertTrue(eventually { looks() > 30 })
            assertTrue(asking.isActive)
            asking.cancel()
        }
    }

    /** It is offered again, there or, in a form kept for its next visit (Text mode's), when that comes. */
    @Test
    fun aFormThatIsLeftAsksNothingMore() = test {
        leftBehind("", privacy("private"))
        status("finalizing", "One.")
        val model = open()
        model.type("Typed.")
        model.takeRecording()
        assertTrue(eventually { model.content == "Typed.\n\nOne." })
        model.formDisappeared()
        model.leave()
        assertEquals("Typed.", model.content)
        assertFalse(model.isRecoveringAudio)
        delay(100)
        val asked = calls.size
        model.chooseAIUsage(AIUsage.TRAIN)
        delay(100)
        assertFalse("what is chosen now is not for the recording", calls.contains(SETTINGS))
        assertTrue("${calls.drop(asked)}", calls.drop(asked).all { it == SAVE })
        assertFalse(calls.contains(DISCARD))

        hooks.log.clear()
        model.formAppeared()
        assertTrue(eventually { model.offer != null })
        assertEquals(listOf("await releases"), hooks.log)
        assertEquals("Typed.", model.content)
    }

    // What this phone has of it

    @Test
    fun audioStillOnThisPhoneIsSentBeforeItsTextIsAsked() = test {
        leftBehind("")
        status("completed", "Spoken.")
        hooks.sends = false
        val model = open()
        recover(model)
        assertEquals(LeftRecording.TEXT_FAILED, model.problem)
        assertNotNull(model.offer)
        assertFalse(calls.contains(ASK))

        hooks.sends = true
        recover(model)
        assertEquals("Spoken.", model.content)
        assertEquals(listOf("send s1", "send s1"), hooks.log)
    }

    @Test
    fun aRecordingThisPhoneStillSendsIsNotOffered() = test {
        hooks.inHand += "s1"
        leftBehind()
        val model = open()
        assertNull(model.offer)
        assertEquals("", model.content)
    }

    // Its text is in the box already

    @Test
    fun theTextOfARecordingThatEndedIsSentWithItsAudio() = test {
        val note = "This part of a recording reached Loore after it had ended."
        val its = listOf(privacy("private"), ended(), """"note":"$note"""")
        val older = """"older_draft":{"id":4,"content":"Spoken.","version":"4-Spoken.","updated_at":"2026-12-24T09:00:00Z",${its.joinToString(",")}}"""
        // Alone, and under another one that nobody ended: that is offered once this one is sent or discarded.
        for (found in listOf(draft("Spoken.", *its.toTypedArray()), draft("", unfinished("s2"), older))) {
            place(found)
            val model = open()
            assertEquals("Spoken.", model.content)
            assertEquals(note, model.note)
            assertNull(model.offer)
            model.submit()
            assertEquals("Spoken.", body(SEND)?.str("content"))
            assertEquals("private", body(SEND)?.str("privacy_level"))
            assertNull(model.note)
            assertNull(model.streamingSessionId)
        }
    }

    /** Sent or discarded elsewhere; or an older server answers so for one that nobody ended. */
    @Test
    fun aTextWhoseRecordingIsGoneIsSentAsTypedNext() = test {
        val refusals = listOf(
            Triple(404, """{"error":"Streaming session not found"}""", true),
            Triple(400, """{"error":"Streaming session is not complete"}""", true),
            Triple(409, """{"error":"no","code":"quota"}""", false),
            Triple(503, "{}", false),
        )
        for ((code, body, goes) in refusals) {
            place(draft("Spoken.", ended()))
            answer(SEND, code, body)
            val model = open()
            model.submit()
            assertNotNull("$code", model.error)
            assertEquals("Spoken.", model.content)
            assertEquals("$code", if (goes) null else "s1", model.streamingSessionId)
            if (!goes) continue
            model.submit()
            assertNull("$code", model.error)
            assertEquals("Spoken.", body(SEND_TYPED)?.str("content"))
        }
    }

    /** What is written after "Discard draft" is a typed text, with nothing of the recording. */
    @Test
    fun afterDiscardDraftAnotherTextGoesAsTyped() = test {
        place(draft("Spoken.", ended(), """"note":"This part came late.""""))
        val model = open()
        model.discardDraft()
        assertNull(model.note)
        assertNull(model.streamingSessionId)
        assertTrue(eventually { calls.contains("DELETE /api/drafts/") })
        model.type("Typed.")
        model.submit()
        assertNull(model.error)
        assertEquals("Typed.", body(SEND_TYPED)?.str("content"))
        assertFalse(calls.contains(SEND))

        leftBehind("")
        status("completed", "")
        val other = open()
        recover(other)
        assertNotNull(other.problem)
        other.discardDraft()
        assertNull(other.problem)
        assertNull(other.streamingSessionId)
    }

    /** The first one's text went with it, also when the second ends without a text. */
    @Test
    fun discardDraftBesideASecondDictationLetsGoOfTheFirst() = test {
        val model = open()
        model.dictationStarted()
        model.dictationFinished("s1", "Said first.")
        model.dictationStarted()
        model.discardDraft()
        model.dictationFailed("The microphone stopped.", spendCapped = false)
        model.type("Typed.")
        model.submit()
        assertEquals("Typed.", body(SEND_TYPED)?.str("content"))
        assertFalse(calls.contains(SEND))
    }

    // While a dictation runs

    @Test
    fun whatIsTypedDuringADictationStays() = test {
        val model = open()
        model.type("Typed before.")
        model.dictationStarted()
        model.dictationTranscript("One.")
        assertEquals("Typed before.\n\nOne.", model.content)
        model.type("Typed before.\n\nOne, corrected.")
        model.dictationTranscript("One.\n\nTwo.")
        assertEquals("Typed before.\n\nOne, corrected.\n\nTwo.", model.content)
        model.dictationFinished("s1", "One.\n\nTwo.\n\nThree.")
        assertEquals("Typed before.\n\nOne, corrected.\n\nTwo.\n\nThree.", model.content)
        assertNull(model.note)
        model.drafts.flush()
        assertEquals(model.content, body(SAVE)?.str("content"))
    }

    /** The place is found by what stands next to it; the heading of the finished text stands above its first words. */
    @Test
    fun aCorrectionStaysWhileTheRestBecomesText() = test {
        val (first, second, third) = listOf("I walked to the rivr.", "Nobody else was there.", "Then I met an old friend.")
        val model = open()
        model.type("Typed before.")
        model.dictationStarted()
        model.dictationTranscript("$first\n\n$third")
        model.type(model.content.replace("rivr", "river"))
        model.dictationTranscript("$first\n\n$second\n\n$third")
        val corrected = first.replace("rivr", "river")
        assertEquals("Typed before.\n\n$corrected\n\n$second\n\n$third", model.content)
        model.dictationFinished("s1", "$HEADING\n\n$first\n\n$second\n\n$third\n\nAnd home.")
        assertEquals("Typed before.\n\n$HEADING\n\n$corrected\n\n$second\n\n$third\n\nAnd home.", model.content)
        assertNull(model.note)
    }

    /** Until the next dictation, Send or "Discard draft". */
    @Test
    fun wordsWhosePlaceIsGoneAreAtTheEndAndTheFormSaysSo() = test {
        val over = mapOf<String, suspend (NodeFormModel) -> Unit>(
            "the next dictation" to { it.dictationStarted() },
            "Discard draft" to { it.discardDraft() },
            "Send" to { it.submit() },
        )
        for ((what, ends) in over) {
            val model = open()
            model.dictationStarted()
            model.dictationTranscript("One.\n\nThree.")
            model.type("One. Three.")
            model.dictationTranscript("One.\n\nTwo.\n\nThree.")
            assertEquals("One. Three.\n\nTwo.", model.content)
            assertEquals(SpokenText.WORDS_AT_THE_END, model.note)
            model.dictationFinished("s1", "$HEADING\n\nOne.\n\nTwo.\n\nThree.")
            assertEquals("$HEADING\n\nOne. Three.\n\nTwo.", model.content)
            assertEquals(SpokenText.WORDS_AT_THE_END, model.note)
            ends(model)
            assertNull(what, model.note)
        }
    }

    /**
     * The draft of the place arrives after the dictation was begun, maybe after its first words. A server from before has
     * one draft for the place: there it goes before the dictated words.
     */
    @Test
    fun aDraftThatComesInDuringADictationTakesNoWordsAway() = test {
        for ((words, isOld) in listOf("" to false, "One." to false, "" to true, "One." to true)) {
            place(draft("Yesterday.").let { if (isOld) it.replace(""""version":"5-Yesterday.",""", "") else it })
            answers[PLACE] = answers[PLACE]!!.let { found -> { found().setHeadersDelay(200, TimeUnit.MILLISECONDS) } }
            val model = form()
            val opens = launch { model.start() }
            delay(50)
            model.dictationStarted()
            model.dictationTranscript(words)
            opens.join()
            model.dictationFinished("s1", "One.\n\nTwo.")
            assertEquals(if (isOld) "Yesterday.\n\nOne.\n\nTwo." else "One.\n\nTwo.", model.content)
            assertEquals(if (isOld) null else "Yesterday.", model.olderDraft?.content)
        }
    }

    @Test
    fun nothingIsOfferedWhileADictationRunsOrItsTextIsInTheBox() = test {
        leftBehind()
        val model = open()
        model.dictationStarted()
        assertNull(model.offer)
        model.dictationFailed("no", spendCapped = false)
        assertNotNull(model.offer)
        model.dictationStarted()
        model.dictationFinished("s2", "Spoken.")
        assertNull(model.offer)
        model.discardDraft()
        assertNotNull(model.offer)
    }

    // The answers

    @Test
    fun aDraftSaysWhichRecordingWaitsInItsPlace() {
        fun read(json: String) = Draft.from(LooreJson.parseObject(json))
        val waiting = read(
            """{"id":5,"content":"So far.","session_id":"s1","has_stored_chunks":true,"chunk_count":2,"privacy_level":"private"}""",
        )
        assertTrue(waiting.isUnfinishedRecording)
        assertEquals("s1", waiting.recordingOnOffer?.sessionId)
        assertEquals(ChosenSettings(privacy = PrivacyLevel.PRIVATE), waiting.recordingOnOffer?.settings)
        assertEquals(false, waiting.recordingOnOffer?.liveElsewhere)

        val ended = read("""{"id":5,"content":"All of it.","session_id":"s1"}""")
        assertFalse(ended.isUnfinishedRecording)
        assertNull(ended.recordingOnOffer)

        val typed = read("""{"id":5,"content":"Typed.","live_elsewhere":{"id":3,"session_id":"s2","chunk_count":4}}""")
        assertFalse(typed.isUnfinishedRecording)
        assertEquals("s2", typed.recordingOnOffer?.sessionId)
        assertEquals(true, typed.recordingOnOffer?.liveElsewhere)

        val both = read(
            """{"id":5,"content":"Typed.","interrupted":{"id":3,"session_id":"s1"},"live_elsewhere":{"id":4,"session_id":"s2"}}""",
        )
        assertFalse(both.isUnfinishedRecording)
        assertEquals("the one that nobody holds first", "s1", both.recordingOnOffer?.sessionId)
        assertEquals(false, both.recordingOnOffer?.liveElsewhere)
    }

    @Test
    fun aTypedDraftIsShownBesideARecordingHeldElsewhere() = test {
        place(draft("Typed."), beside = """"live_elsewhere":{"id":3,"session_id":"s1","chunk_count":4}""")
        val model = open()
        assertEquals("Typed.", model.content)
        assertNull(model.streamingSessionId)
        assertEquals("Continue here", model.offer?.goOn)
    }

    /** Voice's list goes on recording it; what the server says about it stands with it. */
    @Test
    fun voiceOffersARecordingInItsOwnWords() {
        fun offer(more: String) =
            RecordingOffer.of(InterruptedDraft.from(LooreJson.parseObject("""{"id":3,"session_id":"s1","label":"Voice"$more}""")))
        assertEquals(RecordingOffer("Unfinished Voice recording", null, "Continue recording", "Discard"), offer(""))
        val note = "This part of a recording reached Loore after it had ended."
        assertEquals(note, offer(""","recovered":true,"note":"$note"""").note)
        assertEquals(
            RecordingOffer(
                "You have a recording open in another tab or on another device.", "Continue it here, and it stops there.",
                "Continue here", "Leave it there",
            ),
            offer(""","live_elsewhere":true"""),
        )
    }
}
