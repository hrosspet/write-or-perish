package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.yield
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.audio.DictationController
import org.loore.core.audio.FakeDictationPlatform
import org.loore.core.audio.FakePermissions
import org.loore.core.audio.FakeStreams
import org.loore.core.audio.LeftRecording
import org.loore.core.audio.RecordingDevice
import org.loore.core.audio.UploadOutcome
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.voice.FakeRecorder
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * The privacy and AI usage the person chose by hand belong to the draft
 * (A.245): they are saved with it and stand in the form again when it is
 * opened again. What was not chosen is the form's own start: the account's
 * defaults, the thread's or the entry's settings, as they are then. The form
 * with a small stand-in for the server, which keeps one draft per place and
 * answers as `/api/drafts/` does.
 */
class DraftSettingsTest : StubbedAppTest() {
    private class Row(
        val id: Int, var content: String, var privacy: String? = null, var aiUsage: String? = null, var savedAt: Int = 0,
    ) {
        val updatedAt: String get() = "2026-12-24T10:00:%02dZ".format(savedAt)
    }

    /** The drafts by place: `parent_id=7`, `node_id=9`, "" for a new entry. */
    private val rows = ConcurrentHashMap<String, Row>()
    private val ids = AtomicInteger(4)

    /** Each save of a draft is a second later than the one before. */
    private val seconds = AtomicInteger(0)

    /** No request gets an answer, as without a connection. */
    @Volatile
    private var offline = false

    /** What closed forms could not save, as the app keeps it for the session. */
    private var unsaved = UnsavedDrafts(scope, intervalMs = 60_000)

    /** The entry replied to (7) and the entry edited (9), as the server has them now. */
    private var parent = """{"id":7,"content":"p",$MINE,"privacy_level":"public","ai_usage":"train"}"""
    private var entry = """{"id":9,"content":"An entry.",$MINE,"privacy_level":"public","ai_usage":"chat"}"""

    /** Answers in place of the stand-in's own for one request ("METHOD /path"). */
    private val instead = ConcurrentHashMap<String, (Seen) -> MockResponse>()

    private fun Seen.place(): String =
        (query ?: "").split("&").firstOrNull { it.startsWith("node_id=") || it.startsWith("parent_id=") } ?: ""

    private fun JsonObject.str(key: String): String? = this[key]?.jsonPrimitive?.contentOrNull

    private fun JsonObject.place(): String =
        listOf("node_id", "parent_id").firstNotNullOfOrNull { key -> str(key)?.let { "$key=$it" } } ?: ""

    private fun noAnswer() = MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST)

    private fun store(sent: JsonObject): Row {
        val row = rows.getOrPut(sent.place()) { Row(ids.incrementAndGet(), "") }
        row.content = sent.str("content") ?: ""
        if ("privacy_level" in sent) row.privacy = sent.str("privacy_level")
        if ("ai_usage" in sent) row.aiUsage = sent.str("ai_usage")
        row.savedAt = seconds.incrementAndGet()
        return row
    }

    private fun answer(r: Seen): MockResponse {
        if (offline) return noAnswer()
        instead[r.call]?.let { return it(r) }
        return when (r.call) {
            "GET /api/drafts/" ->
                rows[r.place()]?.let { json(200, draft(it)) } ?: json(404, """{"error":"No draft found"}""")
            "POST /api/drafts/" -> {
                val row = store(r.json!!)
                json(200, """{"id":${row.id},"content":"","updated_at":"${row.updatedAt}"}""")
            }
            "DELETE /api/drafts/" -> {
                rows.remove(r.place())
                json(200, """{"message":"Draft deleted"}""")
            }
            "GET /api/nodes/7" -> json(200, parent)
            "GET /api/nodes/9" -> json(200, entry)
            "PUT /api/nodes/9" -> json(200, """{"node":{"id":9,"content":"saved"},"descendants_updated":0}""")
            "POST /api/nodes/" -> json(201, """{"id":20}""")
            "POST /api/textmode/start" -> json(202, """{"conversation_id":1,"user_node_id":2,"llm_node_id":3}""")
            else -> json(404, """{"error":"unexpected ${r.call}"}""")
        }
    }

    /** `GET /api/drafts/`: both settings, null where nothing was chosen; [more]: further fields, as JSON. */
    private fun draft(row: Row, more: String = ""): String = buildJsonObject {
        put("id", row.id)
        put("content", row.content)
        put("created_at", "2026-12-24T09:00:00Z")
        put("updated_at", row.updatedAt)
        put("privacy_level", row.privacy)
        put("ai_usage", row.aiUsage)
    }.toString().dropLast(1) + (if (more.isEmpty()) "" else ",$more") + "}"

    @Before
    fun standIn() {
        backend.stub(::answer)
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
    }

    private fun defaults(privacy: PrivacyLevel, aiUsage: AIUsage, craftMode: Boolean = true) =
        app.useForTesting(USER.copy(defaultPrivacyLevel = privacy, defaultAIUsage = aiUsage, craftMode = craftMode))

    private val newEntry = WriteNewEntry.config(craftMode = true)
    private val reply = NodeFormConfig(parentId = 7)
    private val edit = NodeFormConfig(edit = NodeFormConfig.Edit(9, "An entry.", PrivacyLevel.PUBLIC, AIUsage.CHAT))

    /** Long pauses: what a test sees saved was saved because of what it did, not because time passed. */
    private fun form(
        config: NodeFormConfig,
        leftRecording: LeftRecording = LeftRecording(app.api, null, lookAgainAfterMs = 20),
    ) = NodeFormModel(
        config, app, scope, debounceMs = 60_000, intervalMs = 60_000, leftRecording = leftRecording, unsavedDrafts = unsaved,
    )

    private suspend fun open(config: NodeFormConfig): NodeFormModel = form(config).also {
        it.start()
        it.formAppeared()
    }

    /** As the app closes a form; nothing it saves on the way out is left to do afterwards. */
    private suspend fun leave(model: NodeFormModel) {
        model.formDisappeared()
        yield() // its own save starts first
        model.drafts.suspend()
        model.drafts.close(sending = model.loading)
    }

    private fun NodeFormModel.type(text: String) = contentChanged(content, text)

    /** What the two selectors show. */
    private val NodeFormModel.shown get() = privacy to aiUsage

    private val saves: List<JsonObject> get() = backend.seen.filter { it.call == "POST /api/drafts/" }.map { it.json!! }

    private fun JsonObject.settings() = str("privacy_level") to str("ai_usage")

    private fun sent(call: String): Pair<String?, String?> = body(call)!!.settings()

    // Opened again

    @Test
    fun aNewEntryOpenedAgainKeepsThePrivacyAndAIUsageChosenForIt() = test {
        for (config in listOf(newEntry, TextMode.config(craftMode = true, glean = false, app))) {
            val first = open(config)
            assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, first.shown)
            first.type("A first line.")
            first.choosePrivacy(PrivacyLevel.PRIVATE)
            first.chooseAIUsage(AIUsage.OFF)
            leave(first)

            val again = open(config)
            assertEquals("A first line.", again.content)
            assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, again.shown)
            again.submit()
            assertEquals("A first line.", body("POST /api/nodes/")?.str("content"))
            assertEquals("private" to "none", sent("POST /api/nodes/"))
            leave(again)
            backend.seen.clear()
        }
    }

    @Test
    fun aChoiceMoreOpenThanTheDefaultsComesBackToo() = test {
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val first = open(newEntry)
        first.type("For everyone.")
        first.choosePrivacy(PrivacyLevel.PUBLIC)
        first.chooseAIUsage(AIUsage.TRAIN)
        leave(first)
        val again = open(newEntry)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.TRAIN, again.shown)
        again.submit()
        assertEquals("public" to "train", sent("POST /api/textmode/start"))
    }

    @Test
    fun aReplyOpenedAgainKeepsThem() = test {
        val first = open(reply)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.TRAIN, first.shown)
        first.type("A reply.")
        first.choosePrivacy(PrivacyLevel.PRIVATE)
        first.chooseAIUsage(AIUsage.OFF)
        leave(first)
        val again = open(reply)
        assertEquals("A reply.", again.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, again.shown)
        again.submit()
        assertEquals("private" to "none", sent("POST /api/nodes/"))
        assertEquals("7", body("POST /api/nodes/")?.str("parent_id"))
    }

    @Test
    fun anEditOpenedAgainKeepsThem() = test {
        val first = open(edit)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, first.shown)
        first.type("An entry, changed.")
        first.choosePrivacy(PrivacyLevel.PRIVATE)
        first.chooseAIUsage(AIUsage.OFF)
        leave(first)
        val again = open(edit)
        assertEquals("An entry, changed.", again.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, again.shown)
        again.submit()
        assertEquals("private" to "none", sent("PUT /api/nodes/9"))
    }

    // Saved at once

    @Test
    fun aChoiceAfterTheLastLetterIsSavedAtOnce() = test {
        val model = open(newEntry)
        model.type("A first line.")
        model.drafts.flush()
        assertEquals(1, saves.size)
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue("without a letter, a pause or leaving", eventually { rows[""]?.privacy == "private" })
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { rows[""]?.aiUsage == "none" })
        assertEquals(listOf("A first line."), saves.map { it.str("content") }.distinct())
        assertTrue(eventually { !model.drafts.hasPendingChanges })
        assertTrue(model.hasDraft)
    }

    @Test
    fun aChoiceDuringASaveOnItsWayIsSavedAfterIt() = test {
        val model = open(newEntry)
        instead["POST /api/drafts/"] = { json(200, """{"id":5,"content":""}""").setHeadersDelay(200, TimeUnit.MILLISECONDS) }
        model.type("A first line.")
        val save = launch { model.drafts.flush() }
        assertTrue(eventually { saves.size == 1 })
        instead.clear()
        model.chooseAIUsage(AIUsage.OFF)
        save.join()
        assertTrue(eventually { rows[""]?.aiUsage == "none" })
        assertEquals("A first line.", rows[""]?.content)
        assertTrue(eventually { !model.drafts.hasPendingChanges })
    }

    /** The first attempt failed: the choice waits with the text and goes out when the app leaves the screen. */
    @Test
    fun aChoiceNotSavedYetGoesOutWhenTheAppLeavesTheScreen() = test {
        val model = open(newEntry)
        model.type("A first line.")
        model.drafts.flush()
        instead["POST /api/drafts/"] = { json(500, """{"error":"down"}""") }
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { saves.size == 2 && !model.drafts.state.value.isSaving })
        assertTrue(model.drafts.hasPendingChanges)
        instead.clear()
        model.drafts.flushInBackground(scope)
        assertTrue(eventually { rows[""]?.privacy == "private" })
        assertTrue(eventually { !model.drafts.hasPendingChanges })
    }

    @Test
    fun aChoiceWithoutTextWaitsForTheFirstText() = test {
        val model = open(newEntry)
        model.chooseAIUsage(AIUsage.OFF)
        model.type("   ")
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        leave(model)
        assertTrue("no text, no draft: $saves", saves.isEmpty())
        assertFalse(model.hasDraft)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, open(newEntry).shown)

        model.type("A first line.")
        model.drafts.flush()
        assertEquals("private" to "none", saves.single().settings())
    }

    /** The form was emptied, the draft still has its text and comes back with it: the choice goes with that. */
    @Test
    fun aChoiceOverAnEmptiedFormIsSavedWithTheDraftsText() = test {
        val model = open(newEntry)
        model.type("A first line.")
        model.drafts.flush()
        model.type("")
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        leave(model)
        val again = open(newEntry)
        assertEquals("A first line.", again.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.CHAT, again.shown)
        again.type("")
        again.chooseAIUsage(AIUsage.OFF)
        leave(again)
        assertEquals("A first line.", rows[""]?.content)
        assertEquals("private" to "none", rows[""]!!.let { it.privacy to it.aiUsage })
    }

    /** An edit has a draft once its text was changed. */
    @Test
    fun aChoiceAloneMakesNoDraftOfAnEntry() = test {
        val model = open(edit)
        model.chooseAIUsage(AIUsage.OFF)
        leave(model)
        assertTrue("$saves", saves.isEmpty())
        assertFalse(model.hasDraft)
        model.type("An entry, changed.")
        model.drafts.flush()
        assertEquals(null to "none", saves.single().settings())
    }

    // Without a connection

    /** Written and saved; then, without a connection, more words, Private and None. */
    private suspend fun writtenOffline(config: NodeFormConfig): NodeFormModel {
        offline = false
        val model = open(config)
        model.type("Written.")
        model.drafts.flush()
        offline = true
        model.type("Written. And more.")
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.chooseAIUsage(AIUsage.OFF)
        return model
    }

    private fun assertAllSaved() = rows.values.single().let {
        assertEquals("Written. And more.", it.content)
        assertEquals("private" to "none", it.privacy to it.aiUsage)
    }

    /** The connection is back when the form is opened again, or it is still away. */
    @Test
    fun whatCouldNotBeSavedIsThereWhenTheFormIsOpenedAgain() = test {
        val textMode = TextMode.config(craftMode = true, glean = false, app)
        for (config in listOf(newEntry, textMode, reply, edit)) for (back in listOf(true, false)) {
            leave(writtenOffline(config))
            assertEquals("Written.", rows.values.single().content)
            offline = !back
            val again = open(config)
            assertEquals("Written. And more.", again.content)
            assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, again.shown)
            assertTrue(again.hasDraft)
            offline = false
            again.drafts.flush()
            assertAllSaved()
            leave(again)
            rows.clear()
        }
    }

    /** A form that is gone, and one that only left the screen (Text mode's): tried again by itself, until it is saved. */
    @Test
    fun whatCouldNotBeSavedIsSavedOnceTheConnectionIsBack() = test {
        unsaved = UnsavedDrafts(scope, intervalMs = 20)
        for (gone in listOf(true, false)) {
            val model = writtenOffline(newEntry)
            if (gone) leave(model) else model.drafts.suspend()
            val tries = backend.seen.size
            assertTrue(eventually { backend.seen.size > tries + 2 })
            assertEquals("Written.", rows[""]?.content)
            offline = false
            assertTrue(eventually { !model.drafts.hasPendingChanges })
            assertAllSaved()
            val sofar = backend.seen.size
            delay(100)
            assertEquals("no request more", sofar, backend.seen.size)
            model.drafts.close()
            rows.clear()
        }
    }

    /** Refused (the entry replied to is gone, say): not tried again, and there for the next form. */
    @Test
    fun whatTheServerRefusesIsNotTriedAgain() = test {
        unsaved = UnsavedDrafts(scope, intervalMs = 20)
        for (call in listOf("GET /api/drafts/", "POST /api/drafts/")) {
            leave(writtenOffline(reply))
            val refused = AtomicInteger(0)
            instead[call] = {
                refused.incrementAndGet()
                json(410, "{}")
            }
            offline = false
            assertTrue(eventually { refused.get() > 0 })
            delay(100)
            assertEquals(call, 1, refused.get())
            instead.clear()
            val again = open(reply)
            assertEquals("Written. And more.", again.content)
            assertAllSaved()
            leave(again)
            rows.clear()
        }
    }

    /** The account allows no AI any more: the choice is saved as it was made, and the form shows what stands. */
    @Test
    fun theServerSaysWhatStandsOfWhatWasLeft() = test {
        val first = open(newEntry)
        first.type("Written.")
        first.drafts.flush()
        offline = true
        first.chooseAIUsage(AIUsage.TRAIN)
        leave(first)
        offline = false
        defaults(PrivacyLevel.PUBLIC, AIUsage.OFF)
        instead["GET /api/drafts/"] = {
            json(200, draft(rows[""]!!.let { Row(it.id, it.content, it.privacy, it.aiUsage?.let { "none" }, it.savedAt) }))
        }
        assertEquals(AIUsage.OFF, open(newEntry).aiUsage)
        assertEquals("train", rows[""]?.aiUsage)
    }

    @Test
    fun aSaveStillOnItsWayLandsBeforeTheFormOpenedAgainReadsTheDraft() = test {
        val first = open(newEntry)
        first.type("A first line.")
        first.drafts.flush()
        instead["POST /api/drafts/"] = { r ->
            Thread.sleep(300)
            instead.clear()
            answer(r)
        }
        first.choosePrivacy(PrivacyLevel.PRIVATE)
        // In the order in which the app closes a form.
        first.drafts.close()
        first.formDisappeared()
        assertEquals(PrivacyLevel.PRIVATE, open(newEntry).privacy)
    }

    /** The request reached the server, its answer was lost with the connection: the draft there is this form's. */
    @Test
    fun aSaveWhoseAnswerWasLostIsNotTakenForAnotherDevices() = test {
        val first = open(newEntry)
        first.type("Written.")
        first.drafts.flush()
        instead["POST /api/drafts/"] = { r ->
            store(r.json!!)
            offline = true
            noAnswer()
        }
        first.type("Written. And")
        first.drafts.flush()
        assertEquals("Written. And", rows[""]?.content)
        first.type("Written. And more.")
        first.choosePrivacy(PrivacyLevel.PRIVATE)
        first.chooseAIUsage(AIUsage.OFF)
        leave(first)
        instead.clear()
        offline = false
        val again = open(newEntry)
        assertEquals("Written. And more.", again.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, again.shown)
        again.drafts.flush()
        assertAllSaved()
    }

    /** The draft was written on, or sent, on another device meanwhile: that stands, as if the form had not been there. */
    @Test
    fun whatHappenedElsewhereMeanwhileStands() = test {
        for (sentThere in listOf(false, true)) {
            leave(writtenOffline(newEntry))
            if (sentThere) rows.clear() else rows[""] = Row(6, "Written on the web.", null, "train", seconds.incrementAndGet())
            offline = false
            unsaved.saveAll()
            assertEquals(if (sentThere) null else "Written on the web.", rows[""]?.content)
            val again = open(newEntry)
            assertEquals(if (sentThere) "" else "Written on the web.", again.content)
            assertEquals(PrivacyLevel.PUBLIC to (if (sentThere) AIUsage.CHAT else AIUsage.TRAIN), again.shown)
            leave(again)
            rows.clear()
        }
    }

    /** The entry was changed meanwhile: an edit of its earlier text is offered as before, not laid over the newer one. */
    @Test
    fun anEditOfAnEarlierTextIsNotLaidOverANewerOne() = test {
        leave(writtenOffline(edit))
        entry = entry.replace("An entry.", "An entry, newer.")
        offline = false
        instead["GET /api/drafts/"] = { json(200, draft(rows["node_id=9"]!!, """"older_than_entry":true""")) }
        val again = open(edit)
        assertEquals("An entry, newer.", again.content)
        assertEquals("Written.", again.olderDraft?.content)
        leave(again)

        // Never saved at all: the entry as it is now, too.
        instead.clear()
        rows.clear()
        entry = entry.replace("An entry, newer.", "An entry.")
        val first = open(edit)
        offline = true
        first.type("An entry, changed.")
        leave(first)
        entry = entry.replace("An entry.", "An entry, newer.")
        offline = false
        assertEquals("An entry, newer.", open(edit).content)
    }

    @Test
    fun onceSentOrDiscardedItDoesNotComeBack() = test {
        for (send in listOf(true, false)) {
            leave(writtenOffline(newEntry))
            offline = false
            val again = open(newEntry)
            if (send) again.submit() else again.discardDraft()
            leave(again)
            assertTrue(eventually { rows.isEmpty() })
            unsaved.saveAll()
            assertTrue(rows.isEmpty())
            assertEquals("", open(newEntry).content)
        }
        assertEquals("private" to "none", sent("POST /api/nodes/"))
    }

    /** Closed while its entry is on the way: the next form does not start with the same words. */
    @Test
    fun aFormClosedWhileItsEntryIsBeingSentLeavesNothingToTheNext() = test {
        val first = open(newEntry)
        instead["POST /api/textmode/start"] = { r -> answerSlowly(r) }
        instead["POST /api/drafts/"] = { noAnswer() }
        first.type("A first line.")
        val sending = launch { first.submit() }
        assertTrue(eventually { calls.contains("POST /api/textmode/start") })
        leave(first)
        val next = open(newEntry)
        assertEquals("", next.content)
        sending.join()
        instead.clear()
        unsaved.saveAll()
        assertTrue(rows.isEmpty())
    }

    private fun answerSlowly(r: Seen): MockResponse {
        instead.remove(r.call)
        return answer(r).setHeadersDelay(400, TimeUnit.MILLISECONDS)
    }

    // Only what was chosen by hand

    @Test
    fun whatWasNotChosenIsLeftOutAndFollowsTheAccount() = test {
        val first = open(newEntry)
        first.type("A first line.")
        leave(first)
        assertFalse("${saves.single()}", "privacy_level" in saves.single() || "ai_usage" in saves.single())

        defaults(PrivacyLevel.PRIVATE, AIUsage.TRAIN)
        val second = open(newEntry)
        assertEquals("A first line.", second.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.TRAIN, second.shown)
        second.chooseAIUsage(AIUsage.OFF)
        leave(second)
        assertFalse("privacy_level" in saves.last())
        assertEquals("none", saves.last().str("ai_usage"))

        // The one chosen stays, the other one follows, also while the form is open.
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        val third = open(newEntry)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.OFF, third.shown)
        defaults(PrivacyLevel.PRIVATE, AIUsage.TRAIN)
        assertTrue(eventually { third.privacy == PrivacyLevel.PRIVATE })
        assertEquals(AIUsage.OFF, third.aiUsage)
        leave(third)
    }

    /**
     * None chosen, the account set to None, the app started anew, the account back at Chat: Text mode's form,
     * which stays between visits, keeps the None that came with the draft.
     */
    @Test
    fun aNoneThatCameWithTheDraftStaysWhenTheAccountAllowsAIAgain() = test {
        val textMode = TextMode.config(craftMode = true, glean = false, app)
        val first = open(textMode)
        first.type("A first line.")
        first.chooseAIUsage(AIUsage.OFF)
        leave(first)

        defaults(PrivacyLevel.PUBLIC, AIUsage.OFF)
        val kept = open(textMode)
        assertEquals("A first line.", kept.content)
        assertEquals(AIUsage.OFF, kept.aiUsage)
        kept.formDisappeared()
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        kept.formAppeared()
        assertEquals("nothing was chosen for the privacy", PrivacyLevel.PRIVATE to AIUsage.OFF, kept.shown)
        kept.submit()
        assertEquals("private" to "none", sent("POST /api/nodes/"))
        leave(kept)
    }

    @Test
    fun whatTheServerLeavesOutIsTheThreadsOrTheEntrys() = test {
        rows["parent_id=7"] = Row(5, "A reply.")
        rows["node_id=9"] = Row(6, "An entry, changed.", aiUsage = "none")
        entry = entry.replace("public", "private")
        val replying = open(reply)
        assertEquals("A reply.", replying.content)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.TRAIN, replying.shown)
        val editing = open(edit)
        assertEquals("An entry, changed.", editing.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, editing.shown)
    }

    /** They go along with every save, so a draft deleted elsewhere meanwhile is made again with them. */
    @Test
    fun whatCameWithTheDraftIsSavedWithItAgain() = test {
        rows[""] = Row(5, "A first line.", "private", "none")
        val model = open(newEntry)
        rows.clear()
        model.type("A first line. And a second.")
        model.drafts.flush()
        assertEquals("private" to "none", saves.single().settings())
        val again = open(newEntry)
        assertEquals("A first line. And a second.", again.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, again.shown)
    }

    // A choice in the open form

    /** It was made for an empty box: of two choices the stricter one counts. */
    @Test
    fun aMoreOpenChoiceMadeBeforeTheDraftArrivesDoesNotOpenIt() = test {
        rows[""] = Row(5, "A first line.", "private", null)
        val model = form(newEntry)
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.chooseAIUsage(AIUsage.TRAIN)
        model.start()
        assertEquals("A first line.", model.content)
        assertEquals("nothing was chosen for the other one", PrivacyLevel.PRIVATE to AIUsage.TRAIN, model.shown)
        assertTrue(eventually { rows[""]?.aiUsage == "train" })
        assertEquals("private", rows[""]?.privacy)
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        assertEquals("with the text in view it counts", PrivacyLevel.PUBLIC to AIUsage.TRAIN, model.shown)
    }

    @Test
    fun aChoiceMadeBeforeTheDraftArrivesStays() = test {
        rows[""] = Row(5, "A first line.", "private", "train")
        instead["GET /api/drafts/"] = { json(200, draft(rows[""]!!)).setHeadersDelay(300, TimeUnit.MILLISECONDS) }
        val model = form(newEntry)
        val start = launch { model.start() }
        assertTrue(eventually { calls.contains("GET /api/drafts/") })
        model.chooseAIUsage(AIUsage.OFF)
        start.join()
        assertEquals("A first line.", model.content)
        assertEquals("the other one comes with the draft", PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        assertTrue("and is saved with its text", eventually { rows[""]?.aiUsage == "none" })
        assertEquals("A first line.", rows[""]?.content)
    }

    @Test
    fun aChoiceAfterTheDraftArrivedReplacesTheDrafts() = test {
        rows[""] = Row(5, "A first line.", "private", "none")
        val model = open(newEntry)
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.chooseAIUsage(AIUsage.TRAIN)
        leave(model)
        assertEquals("public" to "train", rows[""]!!.let { it.privacy to it.aiUsage })
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.TRAIN, open(newEntry).shown)
    }

    // Discarded or sent

    @Test
    fun discardingTheDraftForgetsTheChoice() = test {
        val starts = listOf(
            newEntry to (PrivacyLevel.PUBLIC to AIUsage.CHAT),
            reply to (PrivacyLevel.PUBLIC to AIUsage.TRAIN),
            edit to (PrivacyLevel.PUBLIC to AIUsage.CHAT),
        )
        for ((config, start) in starts) {
            val model = open(config)
            model.type("Written.")
            model.choosePrivacy(PrivacyLevel.PRIVATE)
            model.chooseAIUsage(AIUsage.OFF)
            assertTrue(eventually { rows.isNotEmpty() && !model.drafts.hasPendingChanges })
            model.discardDraft()
            assertEquals(start, model.shown)
            assertTrue(eventually { rows.isEmpty() })
            backend.seen.clear()
            model.type("Written again.")
            leave(model)
            assertEquals(null to null, saves.single().settings())
            assertEquals(start, open(config).shown)
            rows.clear()
        }
        // The account's defaults reach the form again.
        val model = open(newEntry)
        model.type("Written.")
        model.chooseAIUsage(AIUsage.OFF)
        model.discardDraft()
        defaults(PrivacyLevel.PRIVATE, AIUsage.TRAIN)
        assertTrue(eventually { model.shown == PrivacyLevel.PRIVATE to AIUsage.TRAIN })
        assertTrue(eventually { rows.isEmpty() })
        model.chooseAIUsage(AIUsage.OFF)
        leave(model)
        assertTrue("a choice brings the text back", rows.isEmpty())
    }

    @Test
    fun theNextEntryStartsAfresh() = test {
        val model = open(newEntry)
        model.type("A first line.")
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.chooseAIUsage(AIUsage.OFF)
        model.submit()
        assertEquals("private" to "none", sent("POST /api/nodes/"))
        assertTrue(rows.isEmpty())
        // While the form closes.
        model.chooseAIUsage(AIUsage.TRAIN)
        leave(model)
        assertTrue("nothing is saved after the send", rows.isEmpty())
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, open(newEntry).shown)
    }

    // An older edit

    @Test
    fun anOlderEditBringsItsSettingsOnceItIsUsed() = test {
        val older = Row(3, "My older edit.", "private", "none")
        instead["GET /api/drafts/"] = { json(200, draft(older, """"older_than_entry":true""")) }
        val model = open(edit)
        assertEquals("An entry.", model.content)
        assertEquals("offered, not taken", PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        model.useOlderDraft()
        assertEquals("My older edit.", model.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        assertTrue(eventually { saves.isNotEmpty() })
        assertEquals("private" to "none", saves.single().settings())
        model.submit()
        assertEquals("private" to "none", sent("PUT /api/nodes/9"))
    }

    @Test
    fun anOlderEditBesideWhatWasTypedSinceKeepsItsOwn() = test {
        val older = """"older_draft":{"id":3,"content":"My older edit.","privacy_level":"private","ai_usage":"none"}"""
        instead["GET /api/drafts/"] = { json(200, draft(Row(4, "Typed since.", aiUsage = "train"), older)) }
        val model = open(edit)
        assertEquals("Typed since.", model.content)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.TRAIN, model.shown)
        model.discardDraft()
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        assertTrue(model.canUseOlderDraft)
        model.useOlderDraft()
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
    }

    @Test
    fun aChoiceInTheFormStaysWhenTheOlderEditIsUsed() = test {
        val older = Row(3, "My older edit.", "private", "train")
        instead["GET /api/drafts/"] = { json(200, draft(older, """"older_than_entry":true""")) }
        val model = open(edit)
        model.chooseAIUsage(AIUsage.OFF)
        model.useOlderDraft()
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
    }

    /** The entry was changed elsewhere: the Save is refused, and the draft keeps the text with its settings. */
    @Test
    fun aRefusedEditIsKeptWithItsSettings() = test {
        instead["PUT /api/nodes/9"] = { json(409, """{"error":"changed","code":"content_changed"}""") }
        val model = open(edit)
        model.chooseAIUsage(AIUsage.OFF)
        model.content = "An entry, changed."
        model.submit()
        assertTrue(model.state.value.newerVersion)
        assertEquals("An entry, changed.", rows["node_id=9"]?.content)
        assertEquals("none", rows["node_id=9"]?.aiUsage)
    }

    // The lock, recordings, craft mode off

    @Test
    fun aReplyUnderSomeoneElsesPublicEntryStaysPublic() = test {
        parent = """{"id":7,"content":"p","user":{"id":6,"username":"ines"},"privacy_level":"public","ai_usage":"train"}"""
        rows["parent_id=7"] = Row(5, "A reply.", "private", "none")
        val model = open(reply)
        assertEquals(AIUsage.OFF, model.aiUsage)
        assertTrue(model.lockPrivacy)
        assertEquals(PrivacyLevel.PUBLIC, model.effectivePrivacy)
        assertTrue(model.asksPublicReply)
        model.type("A reply, longer.")
        model.drafts.flush()
        assertEquals("the choice stays with the draft", "private" to "none", saves.single().settings())
    }

    /** A recording that waits in this place, taken up: its text is saved with the settings that came with it. */
    @Test
    fun aRecoveredRecordingComesBackWithItsSettings() = test {
        val recording = """"session_id":"s1","has_stored_chunks":true"""
        instead["GET /api/drafts/"] = { json(200, draft(Row(5, "", "private"), recording)) }
        instead["POST /api/drafts/streaming/s1/transcribe-remaining"] = { json(202, "{}") }
        instead["GET /api/drafts/streaming/s1/status"] = {
            json(200, """{"streaming_status":"completed","content":"Said aloud."}""")
        }
        val model = open(newEntry)
        assertEquals("not before it is asked for", PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        recover(model)
        assertEquals("Said aloud.", model.content)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.CHAT, model.shown)
        model.drafts.flush()
        assertEquals("Said aloud.", saves.single().str("content"))
        assertEquals("private" to "chat", saves.single().settings())
    }

    /** "Recover" at the recording on offer, until its text is in the box or it is clear that it doesn't come. */
    private suspend fun recover(model: NodeFormModel) {
        model.takeRecording()
        model.offerJob!!.join()
    }

    // Chosen while the form dictates, or before the text is in it

    private val recorder = FakeRecorder(scope)

    /** What the recording's own draft was told. */
    private val told get() = backend.seen.filter { it.call == SETTINGS }.map { it.json!!.settings() }

    /** What it has after all of that: each choice goes there once, two made at once together. */
    private val itHas get() = told.mapNotNull { it.first }.lastOrNull() to told.mapNotNull { it.second }.lastOrNull()

    private suspend fun dictating(config: NodeFormConfig, intervalMs: Long = 60_000): NodeFormModel {
        instead[INIT] = { json(201, """{"session_id":"s1"}""") }
        instead[SETTINGS] = { json(200, "{}") }
        instead["POST /api/drafts/streaming/s1/finalize"] = { json(200, "{}") }
        val streams = FakeStreams()
        return NodeFormModel(
            config, app, scope, debounceMs = 60_000, intervalMs = intervalMs,
            makeDictation = {
                DictationController(
                    app, FakeDictationPlatform { recorder }, scope, streams.opener,
                    DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0),
                )
            },
            unsavedDrafts = unsaved,
        ).also { it.start() }
    }

    private suspend fun NodeFormModel.record() {
        dictationPressed(FakePermissions())
        assertTrue(eventually { dictation!!.state == DictationController.State.RECORDING })
    }

    /** None chosen meanwhile is for the text: the dictation goes on, Stop works, and the text comes with both choices. */
    @Test
    fun aChoiceWhileItDictatesIsSavedWithTheRecordingAtOnce() = test {
        val model = dictating(newEntry)
        model.record()
        assertEquals("public" to "chat", sent(INIT))
        assertTrue(told.isEmpty())
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { told == listOf("private" to null) })
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { told == listOf("private" to null, null to "none") })
        assertEquals(DictationController.State.RECORDING, model.dictation!!.state)
        assertTrue("there is no text, so no other draft", saves.isEmpty())

        instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"completed","content":"Said aloud."}""") }
        model.dictationPressed(FakePermissions())
        assertTrue(eventually { model.content == "Said aloud." })
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        model.drafts.flush()
        assertEquals("Said aloud.", saves.single().str("content"))
        assertEquals("private" to "none", saves.single().settings())

        // From now on a choice goes with the text alone.
        model.chooseAIUsage(AIUsage.CHAT)
        assertTrue(eventually { saves.last().str("ai_usage") == "chat" })
        assertEquals(2, told.size)
        leave(model)
    }

    @Test
    fun chosenBeforeTheRecordingHasItsDraftItGoesThereOnceItHas() = test {
        val model = dictating(newEntry)
        instead[INIT] = { json(201, """{"session_id":"s1"}""").setHeadersDelay(300, TimeUnit.MILLISECONDS) }
        model.dictationPressed(FakePermissions())
        assertTrue(eventually { calls.contains(INIT) })
        model.chooseAIUsage(AIUsage.OFF)
        assertEquals("chat", sent(INIT).second)
        assertTrue(told.isEmpty())
        assertTrue(eventually { told == listOf(null to "none") })
        assertTrue("and it records", eventually { model.dictation!!.state == DictationController.State.RECORDING })
        leave(model)
    }

    @Test
    fun oneRequestAtATimeThenTheLastChoice() = test {
        val model = dictating(newEntry)
        model.record()
        instead[SETTINGS] = { json(200, "{}").setHeadersDelay(200, TimeUnit.MILLISECONDS) }
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { told.size == 1 })
        model.chooseAIUsage(AIUsage.TRAIN)
        model.chooseAIUsage(AIUsage.CHAT)
        assertTrue(eventually { told == listOf(null to "none", null to "chat") })
        delay(300)
        assertEquals(2, told.size)
        leave(model)
    }

    /** What the answered request had with the same value doesn't go again: another device can have chosen something else since. */
    @Test
    fun aChoiceMadeWhileOneIsOnItsWayGoesAlone() = test {
        val model = dictating(newEntry)
        model.record()
        instead[SETTINGS] = { json(200, "{}").setHeadersDelay(200, TimeUnit.MILLISECONDS) }
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { told.size == 1 })
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { told.size == 2 })
        delay(300)
        assertEquals(listOf(null to "none", "private" to null), told)
        leave(model)
    }

    /** Without an answer, or with a 5xx, it is sent again; a refusal is final: an entry already, or discarded. */
    @Test
    fun aRequestThatFailedGoesAgainUnlessItIsRefused() = test {
        for (last in listOf(200, 403, 404)) {
            backend.seen.clear()
            val model = dictating(newEntry, intervalMs = 30)
            model.record()
            instead[SETTINGS] = { if (told.size % 2 == 0) noAnswer() else json(503, "{}") }
            model.chooseAIUsage(AIUsage.OFF)
            assertTrue(eventually { told.size > 3 })
            val sofar = told.size
            instead[SETTINGS] = { json(last, "{}") }
            assertTrue(eventually { told.size > sofar })
            delay(200)
            assertTrue("$last: once more, or twice with one that was on its way", told.size - sofar in 1..2)
            assertEquals("the choice stays in the form", AIUsage.OFF, model.aiUsage)
            leave(model)
        }
    }

    /** The form was closed before the connection came back: the choice still reaches the recording it was made for. */
    @Test
    fun aFormThatIsGoneStillTellsTheRecording() = test {
        val model = dictating(newEntry, intervalMs = 30)
        model.record()
        instead[SETTINGS] = { noAnswer() }
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { told.isNotEmpty() })
        model.leave()
        // Text mode's form stays for its next visit: what is chosen there later is not for that recording.
        model.chooseAIUsage(AIUsage.TRAIN)
        val sofar = told.size
        instead[SETTINGS] = { json(200, "{}") }
        assertTrue(eventually { told.size > sofar })
        delay(200)
        assertTrue("$told", told.all { it == null to "none" })
    }

    /**
     * Another device goes on with it, or nothing was said: what is chosen from now on is for the next text. What was
     * chosen before still goes to it.
     */
    @Test
    fun aRecordingThatIsGoneTakesNoLaterChoice() = test {
        val endings = listOf<Pair<String, suspend (NodeFormModel) -> Unit>>(
            "elsewhere" to { recorder.onElsewhere!!(RecordingDevice.TAKEN_OVER_MESSAGE) },
            "nothing said" to { model ->
                recorder.outcome = UploadOutcome(produced = 0, stored = 0, failed = emptyList())
                model.dictationPressed(FakePermissions())
            },
        )
        for ((name, end) in endings) {
            backend.seen.clear()
            val model = dictating(newEntry, intervalMs = 30)
            model.record()
            instead[SETTINGS] = { noAnswer() }
            model.choosePrivacy(PrivacyLevel.PRIVATE)
            assertTrue(name, eventually { told.isNotEmpty() })
            end(model)
            assertTrue(name, eventually { !model.isRecording })
            model.chooseAIUsage(AIUsage.TRAIN)
            delay(100)
            val sofar = told.size
            instead[SETTINGS] = { json(200, "{}") }
            delay(200)
            assertTrue("$name: ${told.size} after $sofar", told.size - sofar in 1..2)
            assertTrue("$name: $told", told.all { it == "private" to null })
            leave(model)
        }
    }

    /**
     * Its text did not come and it waits in this place: a choice is for it too, but one made for another text never
     * makes it more open.
     */
    @Test
    fun aRecordingThatFailedTakesAStricterChoiceOnly() = test {
        val failures = listOf<Pair<String, suspend (NodeFormModel) -> Unit>>(
            "not transcribed" to { it.dictationPressed(FakePermissions()) },
            "not uploaded" to { model ->
                recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1))
                model.dictationPressed(FakePermissions())
            },
            "not readable" to { recorder.onFatal!!("The recording could not be processed.") },
        )
        instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"failed","content":""}""") }
        for ((name, fail) in failures) {
            backend.seen.clear()
            val model = dictating(newEntry)
            model.record()
            fail(model)
            assertTrue(name, eventually { model.dictation!!.state == DictationController.State.ERROR })
            model.choosePrivacy(PrivacyLevel.PRIVATE)
            model.chooseAIUsage(AIUsage.OFF)
            assertTrue("$name: $told", eventually { itHas == "private" to "none" })

            model.type("Another text.")
            model.choosePrivacy(PrivacyLevel.PUBLIC)
            model.chooseAIUsage(AIUsage.TRAIN)
            assertTrue(name, eventually { rows[""]?.privacy == "public" && rows[""]?.aiUsage == "train" })
            delay(100)
            assertEquals("$name: $told", "private" to "none", itHas)
            assertTrue("$name: $told", told.none { it.first == "public" || it.second == "train" })
            leave(model)
        }
    }

    /** Chosen while it still recorded, it stays after the failure too; what was not chosen for it stays as it began. */
    @Test
    fun aFailedRecordingKeepsWhatItHad() = test {
        val model = dictating(newEntry)
        model.record()
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { told == listOf("private" to null) })
        recorder.onFatal!!("The recording could not be processed.")
        assertTrue(eventually { !model.isRecording })
        model.type("Another text.")
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.chooseAIUsage(AIUsage.TRAIN)
        delay(100)
        assertEquals("what is more open is for the other text only", listOf("private" to null), told)
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue("$told", eventually { told == listOf("private" to null, null to "none") })
        leave(model)
    }

    /** The same for one that was left behind, however its recovery ends without a text. */
    @Test
    fun aRecordingThatCouldNotBeRecoveredTakesAStricterChoiceOnly() = test {
        instead["GET /api/drafts/"] = { json(200, draft(Row(5, "", "private", "none"), """"session_id":"s1","has_stored_chunks":true""")) }
        instead[SETTINGS] = { json(200, "{}") }
        instead["POST /api/drafts/streaming/s1/transcribe-remaining"] = { json(202, "{}") }
        // A clock that goes on by 100 s at each look.
        var now = 0L
        instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"finalizing","content":"","completed_chunks":0}""") }
        val model = form(newEntry, LeftRecording(app.api, null, lookAgainAfterMs = 1) { now += 100_000; now })
        model.start()
        recover(model)
        assertEquals(LeftRecording.NOT_READY, model.state.value.offerProblem)
        assertEquals("the recording's stay with it", PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        model.type("Another text.")
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.chooseAIUsage(AIUsage.TRAIN)
        assertTrue(eventually { saves.lastOrNull()?.settings() == "public" to "train" })
        delay(100)
        assertTrue("$told", told.isEmpty())
        leave(model)
    }

    /** The text came before a choice had reached the recording: it still does, and is not the last there when another follows. */
    @Test
    fun aChoiceStillOnItsWayWhenTheTextArrivesReachesTheRecording() = test {
        val model = dictating(newEntry, intervalMs = 30)
        model.record()
        instead[SETTINGS] = { noAnswer() }
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { told.isNotEmpty() })
        instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"completed","content":"Said aloud."}""") }
        model.dictationPressed(FakePermissions())
        assertTrue(eventually { model.content == "Said aloud." })
        model.chooseAIUsage(AIUsage.OFF)
        instead[SETTINGS] = { json(200, "{}") }
        assertTrue(eventually { itHas == "private" to "none" })
        delay(100)
        val sofar = told.size
        model.chooseAIUsage(AIUsage.CHAT)
        delay(100)
        assertEquals("both arrived: now the text's own draft takes the choices", sofar, told.size)
        assertEquals("chat", saves.last().str("ai_usage"))
        leave(model)
    }

    /** While it still records, "Discard draft" takes the typed text only: what was and is chosen is for what is being said. */
    @Test
    fun discardDraftWhileItRecordsKeepsTheRecordingsChoices() = test {
        instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"completed","content":"Said aloud."}""") }
        instead[SAVE_AS_NODE] = { json(201, """{"id":20}""") }
        val model = dictating(newEntry)
        model.type("Typed first.")
        model.record()
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.discardDraft()
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.CHAT, model.shown)
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { itHas == "private" to "none" })
        model.dictationPressed(FakePermissions())
        assertTrue(eventually { !model.isRecording })
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        model.submit()
        assertNull(model.error)
        assertEquals("private" to "none", sent(SAVE_AS_NODE))
        leave(model)
    }

    /** Text typed before the dictation has a draft of its own: both take the choice. */
    @Test
    fun withTextTypedBeforeBothDraftsTakeTheChoice() = test {
        val model = dictating(reply)
        model.type("Typed first.")
        model.drafts.flush()
        model.record()
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { told == listOf(null to "none") && rows["parent_id=7"]?.aiUsage == "none" })
        assertEquals("Typed first.", rows["parent_id=7"]?.content)
        leave(model)
    }

    /**
     * A recording left behind is turned into text. What was chosen in the form before counts for it only where it is
     * stricter; what is chosen from then on is for it, whatever it is.
     */
    @Test
    fun aChoiceWhileARecordingIsRecoveredIsSavedWithIt() = test {
        val status = java.util.concurrent.atomic.AtomicReference("""{"streaming_status":"recording","content":""}""")
        instead["GET /api/drafts/"] = { json(200, draft(Row(5, "", "private"), """"session_id":"s1","has_stored_chunks":true""")) }
        instead["POST /api/drafts/streaming/s1/transcribe-remaining"] = { json(202, "{}") }
        instead["GET /api/drafts/streaming/s1/status"] = { json(200, status.get()) }
        instead[SETTINGS] = { json(200, "{}") }
        val model = open(newEntry)
        model.chooseAIUsage(AIUsage.TRAIN)
        delay(50)
        assertTrue("it is not this form's yet: $told", told.isEmpty())
        model.takeRecording()
        assertTrue(eventually { calls.contains("GET /api/drafts/streaming/s1/status") })
        assertTrue(model.isRecoveringAudio)
        assertTrue("Train is more open than the Chat it was made with: $told", told.isEmpty())
        assertEquals("its own settings come with its text", PrivacyLevel.PUBLIC to AIUsage.TRAIN, model.shown)
        model.chooseAIUsage(AIUsage.OFF)
        assertTrue(eventually { told == listOf(null to "none") })
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        assertTrue(eventually { told.lastOrNull() == "public" to null })
        assertTrue(saves.isEmpty())
        status.set("""{"streaming_status":"completed","content":"Said aloud."}""")
        model.offerJob!!.join()
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.OFF, model.shown)
        model.drafts.flush()
        assertEquals("Said aloud.", saves.single().str("content"))
        assertEquals("public" to "none", saves.single().settings())
        assertEquals(2, told.size)
        leave(model)
    }

    /** Another device turns out to be recording it: what is chosen here is not for that recording. */
    @Test
    fun aRecordingThatRunsElsewhereGetsNoChoiceFromHere() = test {
        instead["GET /api/drafts/"] = {
            json(200, draft(Row(5, "", "private"), """"session_id":"s1","has_stored_chunks":true"""))
        }
        instead["POST /api/drafts/streaming/s1/transcribe-remaining"] = { json(409, """{"error":"In progress","code":"session_live"}""") }
        val model = open(newEntry)
        recover(model)
        assertEquals(false, model.isRecoveringAudio)
        model.chooseAIUsage(AIUsage.OFF)
        delay(100)
        assertTrue("$told", told.isEmpty())
        leave(model)
    }

    /**
     * A recording this form has taken up is its own until it is sent: "Discard draft" waits for its text, and one
     * without any words keeps its audio for the entry.
     */
    @Test
    fun aRecordingLeftBehindTakesTheChoicesUntilItIsSent() = test {
        instead["GET /api/drafts/"] = {
            json(200, draft(Row(5, "The first part.", "private", "none"), """"session_id":"s1","has_stored_chunks":true"""))
        }
        instead["POST /api/drafts/streaming/s1/transcribe-remaining"] = { json(202, "{}") }
        instead[SAVE_AS_NODE] = { json(201, """{"id":20}""") }
        instead[SETTINGS] = { json(200, "{}") }
        val endings = listOf(
            """{"streaming_status":"completed","content":"The first part. And the second."}""" to "The first part. And the second.",
            """{"streaming_status":"failed","content":""}""" to "",
        )
        for ((ending, content) in endings) {
            backend.seen.clear()
            val status = java.util.concurrent.atomic.AtomicReference("""{"streaming_status":"recording","content":""}""")
            instead["GET /api/drafts/streaming/s1/status"] = { json(200, status.get()) }
            val model = open(newEntry)
            model.takeRecording()
            assertTrue(eventually { calls.contains("GET /api/drafts/streaming/s1/status") })
            model.discardDraft()
            assertTrue(model.isRecoveringAudio)
            assertTrue("what was chosen there needs no request: $told", told.isEmpty())
            status.set(ending)
            model.offerJob!!.join()
            assertEquals(content, model.content)
            assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
            model.type("$content Typed after it.")
            model.chooseAIUsage(AIUsage.CHAT)
            model.chooseAIUsage(AIUsage.OFF)
            model.submit()
            assertNull(model.error)
            assertEquals("private" to "none", sent(SAVE_AS_NODE))
            assertFalse(calls.contains("DELETE /api/drafts/streaming/s1/discard"))
            val sofar = told.size
            model.chooseAIUsage(AIUsage.TRAIN)
            delay(100)
            assertEquals("sent: the next choice is for the next text", sofar, told.size)
            leave(model)
        }
    }

    /** While a recording runs, a choice is saved with the text typed before it, and at its end with the transcript. */
    @Test
    fun aChoiceDuringARecordingIsSavedWithTheTypedText() = test {
        val model = open(newEntry)
        model.type("Typed first.")
        model.dictationStarted()
        model.dictationTranscript("said")
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        assertTrue(eventually { rows[""]?.privacy == "private" })
        assertEquals("Typed first.", rows[""]?.content)
        assertEquals("Typed first.\n\nsaid", model.content)
        model.dictationFinished("s1", "said aloud")
        model.drafts.flush()
        assertEquals("Typed first.\n\nsaid aloud", rows[""]?.content)
        assertEquals("private", saves.last().str("privacy_level"))

        // Nothing typed before it: the transcript brings the choice.
        backend.seen.clear()
        val spoken = open(reply)
        spoken.dictationStarted()
        spoken.dictationTranscript("said")
        spoken.chooseAIUsage(AIUsage.CHAT)
        leave(spoken)
        assertTrue("$saves", saves.isEmpty())
        spoken.dictationFinished("s2", "said aloud")
        spoken.drafts.flush()
        assertEquals("said aloud", saves.single().str("content"))
        assertEquals("chat", saves.single().str("ai_usage"))
    }

    /**
     * Without craft mode the form shows its two selectors for a draft that brings a setting (the screen:
     * `DraftSettingsScreenTest`). The line above Send and Record's reason go with them, until Discard draft.
     */
    @Test
    fun theSimpleFormTakesWhatComesWithTheDraft() = test {
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT, craftMode = false)
        for (config in listOf(WriteNewEntry.config(craftMode = false), TextMode.config(craftMode = false, glean = false, app))) {
            rows[""] = Row(5, "A first line.", aiUsage = "none")
            val model = open(config)
            assertEquals(PrivacyLevel.PUBLIC to AIUsage.OFF, model.shown)
            assertNull("the selector shows Public", model.hiddenPrivacyNotice)
            assertEquals(NodeFormModel.AI_OFF_REASON, model.audioDisabledReason)
            model.chooseAIUsage(AIUsage.CHAT)
            assertTrue(eventually { rows[""]?.aiUsage == "chat" })
            assertNull(model.audioDisabledReason)
            assertNull(model.hiddenPrivacyNotice)
            model.discardDraft()
            assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
            assertEquals(NodeFormModel.PUBLIC_ENTRY_NOTICE, model.hiddenPrivacyNotice)
            leave(model)
            assertTrue(eventually { rows.isEmpty() })
        }
    }

    /** A draft that brings no setting changes nothing in the simple form, a reply's included. */
    @Test
    fun aDraftWithoutSettingsLeavesTheSimpleFormAsItIs() = test {
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT, craftMode = false)
        rows[""] = Row(5, "A first line.")
        val model = open(WriteNewEntry.config(craftMode = false))
        assertEquals("A first line.", model.content)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        assertEquals(NodeFormModel.PUBLIC_ENTRY_NOTICE, model.hiddenPrivacyNotice)
        parent = parent.replace("train", "none")
        rows["parent_id=7"] = Row(6, "A reply.")
        val replying = open(reply.copy(hidePowerFeatures = true))
        assertEquals("A reply.", replying.content)
        assertEquals(NodeFormModel.AI_OFF_REASON_CRAFT, replying.audioDisabledReason)
    }

    /** A new entry cannot be sent as Circles: Private stands there, as for an account default of Circles. */
    @Test
    fun aNewEntryIsNeverCircles() = test {
        rows[""] = Row(5, "A first line.", "circles")
        assertEquals(PrivacyLevel.PRIVATE, open(newEntry).privacy)
        rows["parent_id=7"] = Row(6, "A reply.", "circles")
        assertEquals(PrivacyLevel.CIRCLES, open(reply).privacy)
    }

    private companion object {
        /** The entry's author is the person signed in. */
        const val MINE = """"user":{"id":5,"username":"seowriter"}"""

        const val INIT = "POST /api/drafts/streaming/init"
        const val SETTINGS = "POST /api/drafts/streaming/s1/settings"
        const val SAVE_AS_NODE = "POST /api/drafts/streaming/s1/save-as-node"
    }
}
