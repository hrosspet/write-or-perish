package org.loore.core.feature

import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.yield
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.model.AIUsage
import org.loore.core.model.DeletedAccount
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.AppState
import org.loore.core.state.Phase
import org.loore.core.state.RecordingHooks
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Default privacy and Default AI usage are the account's: set on one device,
 * they count on every other too (A.254). The app reads them again when it is
 * in front again and when a new entry's form opens; what an open form makes of
 * them depends on what is in it.
 */
class AccountDefaultsTest : StubbedAppTest() {
    @Volatile private var now = 1_000_000L
    private val here = AppState(backend.client, backend.auth, prefs, scope, deviceZone = { "UTC" }, clock = { now })
        .apply { skipUpdates = true }

    /** The account as the server has it. */
    @Volatile private var account = defaults("public", "chat")
    @Volatile private var id = 5
    @Volatile private var more = ""
    @Volatile private var connected = true
    private var beforeTheAnswer: () -> Unit = {}
    @Volatile private var refusal = 401 to UNAUTHORIZED

    /** Holds the next answers back, the one asked for first with the first of these. */
    private val held = ConcurrentLinkedQueue<CountDownLatch>()
    private val reads: Int get() = backend.seen.count { it.path == "/api/dashboard/" }

    private fun stub() = backend.stub { r: Seen ->
        when (r.path) {
            "/api/dashboard/", "/api/dashboard/user" -> {
                val fields = account.entries.joinToString(",") { (key, value) -> "\"$key\":\"$value\"" }
                val user = """{"user":{"id":$id,"username":"ines","approved":true,"terms_up_to_date":true,$fields$more}}"""
                beforeTheAnswer()
                held.poll()?.await(5, TimeUnit.SECONDS)
                json(200, user).apply {
                    if (!connected) socketPolicy = SocketPolicy.DISCONNECT_AFTER_REQUEST
                }
            }
            "/api/account/data" -> {
                held.poll()?.await(5, TimeUnit.SECONDS)
                json(200, """{"status":"scheduled","purge_at":"2027-01-12T10:00:00Z"}""")
            }
            "/api/terms/accept" -> {
                held.poll()?.await(5, TimeUnit.SECONDS)
                json(200, "{}")
            }
            "/api/log" -> {
                held.poll()?.await(5, TimeUnit.SECONDS)
                refusal.let { (status, body) -> json(status, body) }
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
        account = defaults(privacy, ai)
        here.refreshOnReturn()
        settle()
    }

    private fun defaults(privacy: String, ai: String) = mapOf("default_privacy_level" to privacy, "default_ai_usage" to ai)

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
    fun openingsReadItOnceIn30Seconds() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        here.refreshAccountDefaults()
        here.refreshAccountDefaults()
        assertEquals(1, reads)
        now += 29_000
        here.refreshAccountDefaults()
        assertEquals(1, reads)
        now += 1_000
        here.refreshAccountDefaults()
        assertEquals(2, reads)
        now -= 3_600_000
        here.refreshAccountDefaults()
        assertEquals("a clock set back doesn't hold it up", 3, reads)
    }

    /** Also when it was changed on the other device a few seconds after the app was opened here. */
    @Test
    fun everyReturnReadsIt() = test {
        stub()
        here.loadUser()
        now += 20_000
        changedElsewhere("private", "none")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
        changedElsewhere("private", "chat")
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.CHAT, here.defaults)
        assertEquals(3, reads)
    }

    private val AppState.defaults get() = user.value!!.run { defaultPrivacyLevel to defaultAIUsage }

    /** A question that is with the server, which says what holds now; the answer waits. */
    private inner class Asked(val answer: CountDownLatch, val job: Job) {
        suspend fun arrives() {
            answer.countDown()
            job.join()
            settle()
        }
    }

    private suspend fun asks(ask: suspend () -> Unit = { here.refreshOnReturn() }): Asked {
        val answer = CountDownLatch(1).also(held::add)
        val job = scope.launch { ask() }
        assertTrue(eventually { held.isEmpty() })
        return Asked(answer, job)
    }

    @Test
    fun aFormThatOpensWhileAnAnswerIsOnItsWayAsksForNoOther() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        account = defaults("private", "none")
        val answer = asks()
        here.refreshAccountDefaults()
        assertEquals(1, reads)
        answer.arrives()
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
    }

    /** The first answer hangs: the next return asks all the same, and what the first one says after that is older. */
    @Test
    fun onlyTheNewestAnswerCounts() = test {
        for (payments in listOf("", PAYING)) {
            more = payments
            account = defaults("private", "none")
            stub()
            here.loadUser()
            account = defaults("public", "chat")
            val old = asks()
            changedElsewhere("private", "none")
            old.arrives()
            assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
        }
    }

    /** Saved in Account here while the older answer was on its way: the save stands, and the account is read once more. */
    @Test
    fun anAnswerOlderThanAChangeMadeHereIsDropped() = test {
        for (payments in listOf("", PAYING)) {
            more = payments
            account = defaults("public", "chat")
            stub()
            here.loadUser()
            val old = asks()
            here.replaceUser(here.user.value!!.copy(defaultPrivacyLevel = PrivacyLevel.PRIVATE))
            account = defaults("private", "none")
            val before = reads
            old.arrives()
            assertEquals(before + 1, reads)
            assertEquals("the other one was set elsewhere", PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
        }
    }

    @Test
    fun alsoWhenItWasChangedHereAndBack() = test {
        account = defaults("private", "none")
        stub()
        here.loadUser()
        val strict = here.user.value!!
        account = defaults("public", "chat")
        val old = asks()
        here.replaceUser(strict.copy(defaultPrivacyLevel = PrivacyLevel.PUBLIC))
        here.replaceUser(strict.copy())
        account = defaults("private", "none")
        val before = reads
        old.arrives()
        assertEquals(before + 1, reads)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
    }

    /** The readings that take the whole user whenever they come bring no older default back either. */
    @Test
    fun theWholeUserBringsNoOlderDefaultBack() = test {
        for (ask in listOf<suspend () -> Unit>({ here.loadUser() }, { here.reloadUser() })) {
            more = ""
            account = defaults("public", "chat")
            stub()
            here.loadUser()
            more = PAYING
            val old = asks(ask)
            here.replaceUser(here.user.value!!.copy(defaultPrivacyLevel = PrivacyLevel.PRIVATE, defaultAIUsage = AIUsage.OFF))
            old.arrives()
            assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
            assertTrue("the rest is taken", here.user.value!!.paymentsEnabled)
        }
    }

    /** Signed out while it was on its way; and then somebody else, or the same person, signed in. */
    @Test
    fun anAnswerCountsOnlyForTheSignInThatAskedForIt() = test {
        val questions = mapOf<String, suspend () -> Unit>(
            "return" to { here.refreshOnReturn() },
            "form" to { here.refreshAccountDefaults() },
            "load" to { here.loadUser() },
            "reload" to { here.reloadUser() },
            "save" to { here.updateUser(buildJsonObject { put("craft_mode", true) }) },
        )
        for (payments in listOf("", PAYING)) for ((what, question) in questions) for (next in listOf(null, 9, 5)) {
            id = 5
            more = payments
            account = defaults("public", "chat")
            stub()
            here.loadUser()
            now += 31_000
            account = defaults("public", "train")
            val old = asks(question)
            here.signOutLocally()
            if (next != null) {
                id = next
                account = defaults("private", "none")
                here.signInCompleted()
            }
            val signedIn = here.user.value
            val read = reads
            assertEquals(next, signedIn?.id)
            old.arrives()
            assertEquals("$what, then $next", signedIn, here.user.value)
            assertEquals("$what, then $next", if (next == null) Phase.SignedOut else Phase.SignedIn, here.phase.value)
            assertEquals("$what, then $next", read, reads)
        }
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
    }

    /** The first request after a return can fail because the connection isn't back yet. */
    @Test
    fun aFailedOneDoesNotCount() = test {
        for (next in listOf<suspend () -> Unit>({ here.refreshOnReturn() }, { here.refreshAccountDefaults() })) {
            account = defaults("public", "chat")
            val model = open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
            here.loadUser()
            now += 3_600_000
            connected = false
            changedElsewhere("private", "none")
            assertEquals(PrivacyLevel.PUBLIC to AIUsage.CHAT, model.shown)
            connected = true
            now += 2_000
            next()
            settle()
            assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, model.shown)
        }
    }

    @Test
    fun onlyTheTwoAreTaken() = test {
        open(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        val before = here.user.value!!
        more = ""","craft_mode":false,"plan":"free""""
        changedElsewhere("private", "chat")
        assertEquals(before.copy(defaultPrivacyLevel = PrivacyLevel.PRIVATE), here.user.value)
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

    /** So do the answers about a part of the account; and the next sign-in doesn't wait for the last one's. */
    @Test
    fun anAnswerAboutAPartCountsOnlyForTheSignInThatAskedForIt() = test {
        val questions = mapOf<String, suspend () -> Unit>(
            "deletion" to { here.refreshDataDeletion() },
            "terms" to { here.acceptTerms() },
        )
        for ((what, question) in questions) for (next in listOf(9, 5)) {
            id = 5
            stub()
            here.loadUser()
            val old = asks(question)
            here.signOutLocally()
            id = next
            here.signInCompleted()
            val signedIn = here.user.value
            val read = reads
            old.arrives()
            assertEquals("$what, then $next", signedIn, here.user.value)
            assertEquals("$what, then $next", read, reads)
        }
        val old = asks { here.refreshDataDeletion() }
        here.signOutLocally()
        here.signInCompleted()
        here.refreshDataDeletion()
        assertEquals("scheduled", here.user.value?.dataDeletion?.get("status")?.jsonPrimitive?.content)
        old.arrives()
    }

    /** And so do the refusals, the one that ends a sign-in and a spent budget. */
    @Test
    fun aRefusalCountsOnlyForTheSignInThatAsked() = test {
        val ended = mutableListOf<Int>()
        here.recordingHooks = object : RecordingHooks {
            override fun signedIn(account: Int) = Unit
            override fun signedOutByPerson(account: Int?) = Unit
            override fun signedOutBySystem(deleted: DeletedAccount?) = Unit
            override fun accountDeleted(deleted: DeletedAccount) { ended += deleted.account }
        }
        val log: suspend () -> Unit = { runCatching { here.api.get("/api/log") { it } } }
        val spent = 402 to """{"error":"monthly_spend_limit_reached","message":"capped"}"""
        val gone = 401 to """{"error":"Unauthorized","code":"account_deleted","user_id":5,"delete_on":null,"restorable":false}"""
        for (answer in listOf(401 to UNAUTHORIZED, gone, spent)) for (next in listOf(9, 5)) {
            id = 5
            stub()
            here.loadUser()
            refusal = answer
            val old = asks(log)
            here.signOutLocally()
            id = next
            here.signInCompleted()
            val signedIn = here.user.value
            old.arrives()
            delay(50)
            assertEquals("$answer, then $next", Phase.SignedIn, here.phase.value)
            assertEquals("$answer, then $next", signedIn, here.user.value)
            assertFalse("$answer, then $next", here.spendCapped.value)
        }
        assertEquals("what it says about a deleted account counts for that one's recordings", listOf(5, 5), ended)

        // The present one's.
        refusal = spent
        log()
        assertTrue(eventually { here.spendCapped.value })
        refusal = 401 to UNAUTHORIZED
        log()
        assertTrue(eventually { here.phase.value == Phase.SignedOut })
        assertEquals(null, here.user.value)
    }

    /** With payments on every return reads the whole user: something bought on the web shows. */
    @Test
    fun withPaymentsOnTheWholeUserIsRead() = test {
        more = PAYING
        stub()
        here.loadUser()
        more = ""","payments_enabled":true,"subscription":{"state":"none","ai_replies":false}"""
        changedElsewhere("private", "none")
        assertEquals(2, reads)
        assertTrue(here.user.value!!.notLetIn)
        assertEquals(PrivacyLevel.PRIVATE to AIUsage.OFF, here.defaults)
        more = PAYING
        here.refreshOnReturn()
        assertEquals(3, reads)
        assertFalse(here.user.value!!.notLetIn)
    }

    private companion object {
        const val UNAUTHORIZED = """{"error":"Unauthorized"}"""
        const val PAYING = ""","payments_enabled":true,"subscription":{"state":"active","status":"active","ai_replies":true}"""
    }
}
