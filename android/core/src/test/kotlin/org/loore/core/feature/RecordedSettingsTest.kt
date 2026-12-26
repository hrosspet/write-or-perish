package org.loore.core.feature

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.DictationController
import org.loore.core.audio.FakeDictationPlatform
import org.loore.core.audio.FakePermissions
import org.loore.core.audio.FakeStreams
import org.loore.core.audio.LeftRecording
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.voice.FakeRecorder
import java.util.concurrent.ConcurrentHashMap

private const val PLACE = "GET /api/drafts/"
private const val SAVE = "POST /api/drafts/"
private const val SETTINGS = "POST /api/drafts/streaming/s1/settings"
private const val LOOK = "GET /api/drafts/streaming/s1/status"

/**
 * The words of a recording never stand in a form, or in its draft, with a more open privacy level or AI usage than the
 * recording's (A.247, `docs/DRAFTS.md`; port of the cases of `NodeForm.draftSettings.test.js`). The stricter one holds
 * for the whole from the moment they are in the person's own text: in a dictation from its first words on, after
 * "Recover" once the text is whole. What the person chooses after the recording began counts, whatever it is.
 */
class RecordedSettingsTest : StubbedAppTest() {
    private val answers = ConcurrentHashMap<String, () -> MockResponse>()
    private val recorder = FakeRecorder(scope)
    private val streams = FakeStreams()

    /** Text mode's form is kept for its next visit; the others go with their screen. */
    private val newEntry = WriteNewEntry.config(craftMode = false)
    private val reply = NodeFormConfig(parentId = 7, hidePowerFeatures = true)

    @Before
    fun standIn() {
        backend.stub { r -> answers[r.call]?.invoke() ?: json(404, """{"error":"unexpected ${r.call}"}""") }
        answers[SAVE] = { json(200, """{"id":5,"content":"","version":"5-saved","updated_at":"2026-12-25T10:00:00Z"}""") }
        answers["POST /api/drafts/streaming/init"] = { json(201, """{"session_id":"s1"}""") }
        for (call in listOf(SETTINGS, "POST /api/drafts/streaming/s1/transcribe-remaining", "DELETE /api/drafts/")) {
            answers[call] = { json(200, "{}") }
        }
        account(PrivacyLevel.PUBLIC, AIUsage.CHAT)
    }

    private fun account(privacy: PrivacyLevel, aiUsage: AIUsage) =
        app.useForTesting(USER.copy(defaultPrivacyLevel = privacy, defaultAIUsage = aiUsage))

    private fun status(state: String, text: String) {
        answers[LOOK] = { json(200, """{"session_id":"s1","streaming_status":"$state","content":"$text"}""") }
    }

    /** A recording that waits in the form's place, [its] settings, and what was typed there before it ([typed]: settings). */
    private fun leftBehind(its: String, typed: String? = null) {
        val older = typed?.let { ""","older_draft":{"id":4,"content":"Typed before.","version":"4-a","updated_at":"2026-12-24T09:00:00Z"$it}""" }
        answers[PLACE] = {
            json(200, """{"id":5,"content":"","version":"5-a","session_id":"s1","has_stored_chunks":true$its${older.orEmpty()}}""")
        }
        status("recording", "Said")
    }

    private var ahead = 0L

    private fun form(config: NodeFormConfig = newEntry) = NodeFormModel(
        config, app, scope, debounceMs = 60_000, intervalMs = 60_000,
        makeDictation = {
            DictationController(
                app, FakeDictationPlatform { recorder }, scope, streams.opener,
                DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0),
            )
        },
        leftRecording = LeftRecording(app.api, null, lookAgainAfterMs = 10) { System.currentTimeMillis() + ahead },
    )

    private suspend fun open(config: NodeFormConfig = newEntry) = form(config).also { it.start() }

    private fun NodeFormModel.type(text: String) = contentChanged(content, text)

    private suspend fun NodeFormModel.record() {
        dictationPressed(FakePermissions())
        assertTrue(eventually { dictation!!.state == DictationController.State.RECORDING })
    }

    private suspend fun NodeFormModel.recover(text: String?) {
        if (offerJob?.isActive != true) takeRecording()
        assertTrue(eventually { calls.contains(LOOK) })
        if (text != null) status("completed", text)
        offerJob!!.join()
    }

    /** What the selectors show, or would show where there are none. */
    private val NodeFormModel.shown get() = "${privacy.raw} ${aiUsage.raw}"

    private fun JsonObject.settings(): String = listOf("privacy_level", "ai_usage").joinToString(" ") { this[it]?.jsonPrimitive?.contentOrNull ?: "null" }

    /** What the recording's own draft was told. */
    private val told get() = backend.seen.filter { it.call == SETTINGS }.map { it.json!!.settings() }

    /** The text and the settings the form's draft got last. */
    private suspend fun NodeFormModel.saved(): Pair<String?, String> {
        drafts.flush()
        return body(SAVE)!!.let { it["content"]?.jsonPrimitive?.contentOrNull to it.settings() }
    }

    // A dictation

    @Test
    fun theyStayWhenTheEntryAboveBecomesMoreOpenMeanwhile() = test {
        answers["GET /api/nodes/7"] = {
            json(200, """{"id":7,"content":"p","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat"}""")
        }
        val model = open(reply)
        model.record()
        model.parentPrivacyChanged(PrivacyLevel.PUBLIC)
        assertEquals("no words are here yet: the form follows the entry", "public chat", model.shown)
        assertFalse(model.showsSelectors)
        model.dictationTranscript("Said")
        assertEquals("private chat", model.shown)
        assertTrue("the person sees what will be used", model.showsSelectors)
        model.type("Said, and typed.")
        assertEquals("Said, and typed." to "private chat", model.saved())
        model.dictationFinished("s1", "Said aloud.")
        assertEquals("private chat", model.shown)
        assertEquals("private chat", model.saved().second)
        model.replyAIUsageChanged(AIUsage.TRAIN)
        assertEquals("private chat", model.shown)
        // Once none of them is left.
        model.discardDraft()
        assertEquals("public train", model.shown)
        assertFalse(model.showsSelectors)
    }

    @Test
    fun aDraftThatComesInAfterTheDictationBeganDoesNotOpenThem() = test {
        account(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val arrives = CompletableDeferred<Unit>()
        answers[PLACE] = {
            runBlocking { arrives.await() }
            json(200, """{"id":4,"content":"Typed before.","privacy_level":"public","ai_usage":"train"}""")
        }
        val model = form()
        val opens = launch { model.start() }
        model.record()
        arrives.complete(Unit)
        opens.join()
        assertEquals("public train", model.shown)
        model.dictationTranscript("Said")
        assertEquals("Typed before.\n\nSaid", model.content)
        assertEquals("private chat", model.shown)
        assertTrue("$told", told.isEmpty())
        // What the person chooses now counts for both.
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.dictationTranscript("Said aloud")
        assertEquals("public chat", model.shown)
        assertTrue("$told", eventually { told == listOf("public null") })
        assertEquals("public chat", model.saved().second)
    }

    /** "Discard draft" takes the typed text and what was chosen for that; the words stay, with theirs. */
    @Test
    fun theyStayWithTheWordsWhenTheTypedTextIsDiscarded() = test {
        account(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val model = open(newEntry)
        model.type("Typed.")
        model.record()
        account(PrivacyLevel.PUBLIC, AIUsage.TRAIN)
        model.followAccountDefaults()
        model.dictationTranscript("Said")
        assertEquals("private chat", model.shown)
        model.discardDraft()
        assertEquals("Said", model.content)
        assertEquals("private chat", model.shown)
        model.dictationFinished("s1", "Said aloud.")
        assertEquals("Said aloud." to "private chat", model.saved())
    }

    /**
     * A form kept for its next visit (Text mode's) is left while it dictates. The recording takes its words along, and
     * the form has its own settings again; words in what the person has written keep theirs, and what was typed the
     * account's default from before that one was made more open (A.254).
     */
    @Test
    fun aFormThatIsLeftHasItsOwnAgainUnlessWordsStayInIt() = test {
        for ((typed, corrected) in listOf(false to false, true to false, true to true)) {
            account(PrivacyLevel.PRIVATE, AIUsage.CHAT)
            val model = open(newEntry)
            if (typed) model.type("Typed.")
            model.chooseAIUsage(AIUsage.TRAIN)
            model.record()
            model.dictationTranscript("Said")
            account(PrivacyLevel.PUBLIC, AIUsage.CHAT)
            model.followAccountDefaults()
            assertEquals("private train", model.shown)
            if (corrected) {
                model.type("Typed.\n\nSaid, corrected.")
                model.dictationTranscript("Said\n\nMore.")
            }
            model.leave()
            assertEquals(if (corrected) "Typed.\n\nSaid, corrected." else if (typed) "Typed." else "", model.content)
            assertEquals(if (typed) "private train" else "public train", model.shown)
        }
    }

    @Test
    fun aFormThatIsLeftWithNothingInItFollowsTheAccountAgain() = test {
        account(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val model = open(newEntry)
        model.record()
        account(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        model.followAccountDefaults()
        assertEquals("private chat", model.shown)
        model.leave()
        assertEquals("public chat", model.shown)
    }

    // A recording on offer

    @Test
    fun aChoiceMadeWhileTheTextIsComingCountsForTheWhole() = test {
        leftBehind(""","privacy_level":"private","ai_usage":"none"""", typed = ""","ai_usage":"train"""")
        val model = open()
        assertEquals("Typed before.", model.content)
        model.takeRecording()
        assertTrue(eventually { calls.contains(LOOK) })
        assertEquals("public train", model.shown)
        assertTrue("the earlier choice was for the typed text only: $told", told.isEmpty())
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        assertTrue(eventually { told == listOf("public null") })
        assertEquals("Typed before." to "public train", model.saved())
        model.recover("Said aloud.")
        assertEquals("public none", model.shown)
        assertEquals("Typed before.\n\nSaid aloud." to "public none", model.saved())
    }

    @Test
    fun alsoWhenTheTextComesOnlyAtTheSecondRecover() = test {
        leftBehind(""","privacy_level":"private","ai_usage":"none"""", typed = "")
        val model = open()
        model.takeRecording()
        assertTrue(eventually { calls.contains(LOOK) })
        model.chooseAIUsage(AIUsage.CHAT)
        assertTrue(eventually { told == listOf("null chat") })
        ahead += 2 * LeftRecording.NOTHING_NEW_FOR_MS
        model.offerJob!!.join()
        assertEquals("Typed before.", model.content)
        assertEquals("public chat", model.shown)
        leftBehind(""","privacy_level":"private"""", typed = "")
        model.recover("Said aloud.")
        assertEquals("Typed before.\n\nSaid aloud.", model.content)
        assertEquals("private chat", model.shown)
    }

    /** What it was recorded under counts as it was when the form was told: null is no stricter than the form's own start then. */
    @Test
    fun whatTheServerLeavesOutIsWhatTheFormStartedWithThen() = test {
        account(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        leftBehind("")
        val model = open()
        account(PrivacyLevel.PUBLIC, AIUsage.TRAIN)
        model.followAccountDefaults()
        assertEquals("public train", model.shown)
        // No answer when the form asks once more.
        answers[PLACE] = { json(503, "{}") }
        model.recover("Said aloud.")
        assertEquals("private chat", model.shown)
        assertEquals("Said aloud." to "private chat", model.saved())
    }

    @Test
    fun theyGoWithTheTextThatIsDiscarded() = test {
        answers[PLACE] = {
            json(
                200,
                """{"id":5,"content":"The first one.","session_id":"s0","privacy_level":"private",""" +
                    """"interrupted":{"id":6,"session_id":"s1","ai_usage":"none"}}""",
            )
        }
        status("recording", "Said")
        val model = open()
        assertEquals("private chat", model.shown)
        model.discardDraft()
        assertEquals("public chat", model.shown)
        answers[PLACE] = { json(404, "{}") }
        model.recover("Said aloud.")
        assertEquals("Said aloud.", model.content)
        assertEquals("the next recording comes with its own", "public none", model.shown)
    }
}
