package org.loore.core.feature

import kotlinx.coroutines.launch
import kotlinx.coroutines.yield
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.AppState
import org.loore.core.state.Phase
import java.util.concurrent.TimeUnit

/**
 * Default privacy and Default AI usage are the account's: set on one device,
 * they count on every other too (A.254). The app reads them again when it is
 * in front again and when a new entry's form opens; what an open form makes of
 * them depends on what is in it.
 */
class AccountDefaultsTest : StubbedAppTest() {
    private var now = 1_000_000L
    private val here = AppState(backend.client, backend.auth, prefs, scope, deviceZone = { "UTC" }, clock = { now })
        .apply { skipUpdates = true }

    /** The account as the server has it. */
    private var account = mapOf("default_privacy_level" to "public", "default_ai_usage" to "chat")
    private var more = ""
    private var connected = true
    private var beforeTheAnswer: () -> Unit = {}
    private val reads: Int get() = backend.seen.count { it.path == "/api/dashboard/" }

    private fun stub() = backend.stub { r: Seen ->
        when (r.path) {
            "/api/dashboard/" -> {
                val fields = account.entries.joinToString(",") { (key, value) -> "\"$key\":\"$value\"" }
                beforeTheAnswer()
                json(200, """{"user":{"id":5,"username":"ines","approved":true,"terms_up_to_date":true,$fields$more}}""").apply {
                    if (!connected) socketPolicy = SocketPolicy.DISCONNECT_AFTER_REQUEST
                }
            }
            "/api/textmode/start" -> json(202, """{"conversation_id":1,"user_node_id":2,"llm_node_id":3}""")
            else -> json(404, """{"error":"No draft"}""")
        }
    }

    /** Signed in here with these, and a new entry's form open, with [text] in it. */
    private suspend fun open(privacy: PrivacyLevel, ai: AIUsage, text: String = "", craftMode: Boolean = true): NodeFormModel {
        stub()
        here.useForTesting(USER.copy(defaultPrivacyLevel = privacy, defaultAIUsage = ai))
        val model = NodeFormModel(WriteNewEntry.config(craftMode), here, scope)
        model.formAppeared()
        model.start()
        model.content = text
        assertEquals(privacy to ai, model.shown)
        return model
    }

    private val NodeFormModel.shown get() = privacy to aiUsage

    /** The account's defaults are changed on another device, and the app comes back to the front here. */
    private suspend fun changedElsewhere(privacy: String, ai: String) {
        account = mapOf("default_privacy_level" to privacy, "default_ai_usage" to ai)
        now += 31_000
        here.refreshOnReturn()
        settle()
    }

    /** The form's own watch of the account runs on this thread, after what is queued now. */
    private suspend fun settle() = repeat(5) { yield() }

    // Made stricter elsewhere.

    @Test
    fun stricterReachesAnEmptyForm() = test {
        val model = open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        changedElsewhere("private", "none")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        val next = NodeFormModel(WriteNewEntry.config(true), here, scope)
        assertEquals("the next form starts with it", PrivacyLevel.PRIVATE to AIUsage.OFF, next.shown)
    }

    @Test
    fun stricterReachesAFormWithText() = test {
        val model = open(PrivacyLevel.PUBLIC, AIUsage.CHAT, "The river was high.")
        changedElsewhere("private", "none")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        assertEquals("The river was high.", model.content)
    }

    @Test
    fun stricterLeavesWhatWasPicked() = test {
        val model = open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        changedElsewhere("private", "none")
        assertEquals("the one not picked follows", PrivacyLevel.PUBLIC to AIUsage.OFF, model.shown)
        model.chooseAIUsage(AIUsage.TRAIN)
        changedElsewhere("private", "chat")
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.TRAIN, model.shown)
    }

    // Made more open elsewhere.

    @Test
    fun moreOpenReachesAnEmptyForm() = test {
        val model = open(PrivacyLevel.PRIVATE, AIUsage.OFF, craftMode = false)
        changedElsewhere("public", "chat")
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        assertFalse(model.showsSelectors)
    }

    @Test
    fun moreOpenLeavesAFormWithText() = test {
        val model = open(PrivacyLevel.PRIVATE, AIUsage.OFF, "The river was high.")
        changedElsewhere("public", "chat")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        changedElsewhere("public", "train")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        model.discardDraft()
        assertEquals("nothing is in it any more", PrivacyLevel.PUBLIC to AIUsage.TRAIN, model.shown)
    }

    @Test
    fun aFormWithoutSelectorsShowsThemThen() = test {
        val model = open(PrivacyLevel.PRIVATE, AIUsage.OFF, "The river was high.", craftMode = false)
        assertFalse(model.showsSelectors)
        changedElsewhere("public", "chat")
        assertTrue("so that it can be changed", model.showsSelectors)
        model.chooseAIUsage(AIUsage.CHAT)
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        assertTrue("they don't go away under the finger", model.showsSelectors)
        model.discardDraft()
        assertFalse(model.showsSelectors)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
    }

    @Test
    fun moreOpenLeavesWhatWasPicked() = test {
        val model = open(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.chooseAIUsage(AIUsage.OFF)
        changedElsewhere("public", "train")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
    }

    @Test
    fun moreOpenLeavesAFormWithARecording() = test {
        val model = open(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        model.dictationStarted()
        changedElsewhere("public", "train")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.CHAT, model.shown)
        model.dictationFinished("s-1", "")
        changedElsewhere("public", "train")
        assertEquals("its text is still with the server", PrivacyLevel.PRIVATE to AIUsage.CHAT, model.shown)
        changedElsewhere("private", "none")
        assertEquals("stricter reaches it", PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
    }

    /** Replies keep their thread's settings, edits their entry's. */
    @Test
    fun repliesAndEditsAreLeftAlone() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        val reply = NodeFormModel(
            NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PUBLIC, replyAIUsage = AIUsage.CHAT), here, scope,
        )
        val edit = NodeFormModel(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x", PrivacyLevel.PUBLIC, AIUsage.CHAT)), here, scope)
        val before = listOf(reply.shown, edit.shown)
        reply.formAppeared()
        edit.formAppeared()
        changedElsewhere("private", "none")
        assertEquals(before, listOf(reply.shown, edit.shown))
    }

    // Reading the account.

    @Test
    fun itIsReadOnceIn30Seconds() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        here.refreshAccountDefaults()
        here.refreshAccountDefaults()
        here.refreshOnReturn()
        assertEquals(1, reads)
        now += 29_000
        here.refreshOnReturn()
        assertEquals(1, reads)
        now += 1_000
        here.refreshOnReturn()
        here.refreshAccountDefaults()
        assertEquals(2, reads)
        now -= 3_600_000
        here.refreshAccountDefaults()
        assertEquals("a clock set back doesn't hold it up", 3, reads)
    }

    @Test
    fun theStartOfTheAppCountsAsAReading() = test {
        stub()
        here.loadUser()
        assertEquals(1, reads)
        here.refreshAccountDefaults()
        assertEquals(1, reads)
    }

    @Test
    fun withoutAConnectionNothingChanges() = test {
        val model = open(PrivacyLevel.PUBLIC, AIUsage.CHAT, "The river was high.")
        val before = here.user.value
        connected = false
        changedElsewhere("private", "none")
        assertTrue(reads > 0)
        assertEquals(before, here.user.value)
        assertEquals(Phase.SignedIn, here.phase.value)
        assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
        val tried = reads
        here.refreshAccountDefaults()
        assertEquals("a failed one counts too", tried, reads)
    }

    @Test
    fun onlyTheTwoAreTaken() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        val before = here.user.value!!
        more = ""","craft_mode":false,"plan":"free""""
        changedElsewhere("private", "chat")
        assertEquals(before.copy(defaultPrivacyLevel = PrivacyLevel.PRIVATE), here.user.value)
    }

    /** Saved in Account here while the older answer was on its way: the save stands. */
    @Test
    fun anAnswerOlderThanAChangeMadeHereIsDropped() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        val saved = here.user.value!!.copy(defaultPrivacyLevel = PrivacyLevel.PRIVATE)
        beforeTheAnswer = { here.useForTesting(saved) }
        changedElsewhere("public", "train")
        assertEquals(saved, here.user.value)
    }

    /** Send doesn't wait for the answer: the entry goes with what the form shows. */
    @Test
    fun sendBeforeTheAnswerTakesWhatTheFormShows() = test {
        val model = open(PrivacyLevel.PUBLIC, AIUsage.CHAT, "The river was high.", craftMode = false)
        beforeTheAnswer = { TimeUnit.MILLISECONDS.sleep(700) }
        val reading = launch { changedElsewhere("private", "none") }
        assertTrue(eventually { reads == 1 })
        model.submit()
        val entry = backend.body("POST /api/textmode/start")!!
        assertEquals("public", entry["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("chat", entry["ai_usage"]?.jsonPrimitive?.content)
        reading.join()
        assertEquals("the next one starts with the new ones", PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
    }

    /** With payments on the return reads the whole user, at once where something bought on the web is waited for. */
    @Test
    fun withPaymentsOnTheWholeUserIsRead() = test {
        stub()
        val paying = ""","payments_enabled":true,"subscription":{"state":"active","status":"active","ai_replies":true}"""
        more = paying
        here.loadUser()
        assertEquals(1, reads)
        here.refreshOnReturn()
        assertEquals(1, reads)
        more = ""","payments_enabled":true,"subscription":{"state":"none","ai_replies":false}"""
        changedElsewhere("private", "none")
        assertEquals(2, reads)
        assertTrue(here.user.value!!.notLetIn)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.user.value!!.run { defaultPrivacyLevel to defaultAIUsage })
        more = paying
        here.refreshOnReturn()
        assertEquals("a payment is waited for", 3, reads)
        assertFalse(here.user.value!!.notLetIn)
    }
}
