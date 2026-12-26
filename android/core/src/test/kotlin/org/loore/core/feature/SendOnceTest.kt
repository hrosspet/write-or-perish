package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.nav.AppRoute
import org.loore.core.state.PrefKey
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * Send pressed again after a lost answer saves the entry once (#1008,
 * `docs/SEND-ONCE.md`). The server here saves an entry before it answers and
 * can cut the answer off; like Loore's, it knows a press by its key together
 * with the place, the text and the settings.
 */
class SendOnceTest : StubbedAppTest() {
    private data class Saved(val id: Int, val press: List<JsonElement?>)

    private val saved = CopyOnWriteArrayList<Saved>()
    private val sends = CopyOnWriteArrayList<Seen>()

    /** The keys the phone held each time a new entry reached the server. */
    private val heldAtSend = CopyOnWriteArrayList<List<Any>>()

    /** The same when a saved entry's draft is deleted. */
    private val heldAtDelete = CopyOnWriteArrayList<List<Any>>()

    /** How the server treats the next entries, in order; then each answer arrives. */
    private val next = CopyOnWriteArrayList<(MockResponse) -> MockResponse>()

    /** The place's draft, as `GET /api/drafts/` gives it. */
    @Volatile private var draft: String? = null

    /** Instead of the usual answer to `GET /api/drafts/`. */
    @Volatile private var draftAnswer: (() -> MockResponse)? = null

    /** Instead of the usual 404 for the entry a reply is under. */
    @Volatile private var parentAnswer: (() -> MockResponse)? = null

    /** Instead of the usual answer to `POST /api/nodes/<id>/llm`. */
    @Volatile private var replyAnswer: (() -> MockResponse)? = null

    /** Instead of the usual answer to `DELETE /api/drafts/`. */
    @Volatile private var deleteAnswer: (() -> MockResponse)? = null
    private val opened = mutableListOf<NodeFormResult>()

    /** The answer's headers promise more than the connection brings before it closes. */
    private val lost: (MockResponse) -> MockResponse =
        { it.setHeader("Content-Length", 1000).setSocketPolicy(SocketPolicy.DISCONNECT_AT_END) }

    private fun storedKeys(): List<Any> = prefs.values.filterKeys { it.startsWith("loore_send_key") }.values.toList()

    private fun serve() = backend.stub { r ->
        val makesEntry = r.method == "POST" &&
            (r.path == "/api/nodes/" || r.path == "/api/textmode/start" || r.path.endsWith("/save-as-node"))
        when {
            makesEntry -> {
                sends += r
                heldAtSend += storedKeys()
                val treat = if (next.isEmpty()) { answer: MockResponse -> answer } else next.removeAt(0)
                treat(saveOnce(r))
            }
            r.path.endsWith("/llm") -> replyAnswer?.invoke() ?: json(202, """{"node_id":99,"status":"pending"}""")
            r.method == "GET" && r.path == "/api/drafts/" -> draftAnswer?.invoke()
                ?: draft?.let { json(200, """{"id":3,"content":"$it","updated_at":"2026-12-24T06:00:00Z"}""") } ?: json(404, """{"error":"No draft"}""")
            r.method == "GET" && r.path == "/api/nodes/7" -> parentAnswer?.invoke() ?: json(404, "{}")
            r.method == "DELETE" -> {
                heldAtDelete += storedKeys()
                deleteAnswer?.invoke() ?: json(200, "{}").also { draft = null }
            }
            else -> json(404, "{}")
        }
    }

    private fun saveOnce(r: Seen): MockResponse {
        val o = r.json!!
        val agentic = if (r.path == "/api/textmode/start") "true" else o["agentic"]?.jsonPrimitive?.content
        val press = listOf("send_key", "parent_id", "content", "privacy_level", "ai_usage", "entry").map { o[it] } +
            JsonPrimitive(agentic == "true")
        val entry = (if (o["send_key"] == null) null else saved.firstOrNull { it.press == press })
            ?: Saved(30 + saved.size, press).also { saved += it }
        val status = if (r.path == "/api/textmode/start") 202 else 201
        return json(status, """{"id":${entry.id},"user_node_id":${entry.id},"tip_id":${entry.id},"privacy_level":"private"}""")
    }

    /** The running app: its forms share what they have on the way to the server. */
    private var session = newSession()
    private var unsaved = UnsavedDrafts(app.api, session)

    private fun newSession() = CoroutineScope(scope.coroutineContext + SupervisorJob(scope.coroutineContext[Job]))

    /** The app ends, and starts again with what the phone has in its preferences. */
    private fun appEnds() {
        session.cancel()
        session = newSession()
        unsaved = UnsavedDrafts(app.api, session)
    }

    private fun form(config: NodeFormConfig, recorded: Boolean = false): NodeFormModel =
        NodeFormModel(config, app, session, unsavedDrafts = unsaved).also { model ->
            model.onSuccess = { opened += it }
            if (recorded) model.streamingSessionId = "s1"
        }

    private fun NodeFormModel.write(text: String) = contentChanged(content, text)

    private val JsonObject.key: String? get() = this["send_key"]?.jsonPrimitive?.content
    private fun keys(): List<String?> = sends.map { it.json!!.key }

    private val writeNewEntry get() = WriteNewEntry.config(craftMode = true)
    private val reply = NodeFormConfig(parentId = 7)
    private val saveAsNode = "/api/drafts/streaming/s1/save-as-node"

    private class Form(val name: String, val route: String, val config: NodeFormConfig, val recorded: Boolean = false, val aiOff: Boolean = false)

    /** Every form of the app that makes an entry. */
    private fun forms() = listOf(
        Form("Write", "/api/textmode/start", writeNewEntry),
        Form("Write, AI usage None", "/api/nodes/", writeNewEntry, aiOff = true),
        Form("Write, recorded", saveAsNode, writeNewEntry, recorded = true),
        Form("Text mode", "/api/textmode/start", TextMode.config(craftMode = false, glean = false, app)),
        Form("Text mode, AI usage None", "/api/nodes/", TextMode.config(craftMode = true, glean = false, app), aiOff = true),
        Form("Text mode, recorded", saveAsNode, TextMode.config(craftMode = false, glean = false, app), recorded = true),
        Form("Text mode, recorded, AI usage None", saveAsNode, TextMode.config(true, false, app), recorded = true, aiOff = true),
        Form("Glean", "/api/textmode/start", TextMode.config(craftMode = false, glean = true, app)),
        Form("a reply", "/api/nodes/", reply),
        Form("a reply, recorded", saveAsNode, reply, recorded = true),
    )

    @Test
    fun aSecondPressGetsTheEntryWhoseAnswerWasLost() = test {
        app.useForTesting(USER.copy(gleanEnabled = true))
        serve()
        for (f in forms()) {
            listOf(saved, sends, next, heldAtSend, heldAtDelete).forEach { it.clear() }
            opened.clear()
            next += lost
            val model = form(f.config, f.recorded)
            if (f.aiOff) model.chooseAIUsage(AIUsage.OFF)
            model.write("Yes.")
            model.submit()
            assertEquals("${f.name}: nothing opens", 0, opened.size)
            assertEquals("${f.name}: the text stays", "Yes.", model.content)
            assertNotNull("${f.name}: the form says so", model.error)

            model.submit()
            assertEquals("${f.name}: one entry", 1, saved.size)
            assertEquals(f.name, listOf(f.route, f.route), sends.map { it.path })
            assertEquals("${f.name}: the same request", sends[0].json, sends[1].json)
            assertEquals("${f.name}: goes on as after a first answer", listOf(30), opened.map { it.id })
            assertNull(f.name, model.error)
            assertTrue("${f.name}: the key is on the phone before the entry leaves", heldAtSend.all { it == listOf(keys()[0]) })
            // Ended before the draft is deleted, the app finds both again; then the key is forgotten.
            assertTrue(f.name, eventually { heldAtDelete.isNotEmpty() })
            assertEquals("${f.name}: the draft goes first", listOf(listOf(keys()[0])), heldAtDelete.toList())
            assertTrue("${f.name}: the key is forgotten", eventually { storedKeys().isEmpty() })

            // The same words sent again afterwards are an entry of their own.
            form(f.config, f.recorded).also { again ->
                if (f.aiOff) again.chooseAIUsage(AIUsage.OFF)
                again.write("Yes.")
                again.submit()
            }
            assertEquals("${f.name}: a new entry", 2, saved.size)
            assertTrue(eventually { heldAtDelete.size == 2 && storedKeys().isEmpty() })
        }
    }

    /** A recorded reply names the entry it was recorded under: the server compares the place. */
    @Test
    fun aRecordedReplySendsItsPlaceWithTheKey() = test {
        serve()
        form(reply, recorded = true).also { it.write("Said aloud.") }.submit()
        assertEquals("7", sends.single().json!!["parent_id"]!!.jsonPrimitive.content)
        assertNotNull(keys().single())
    }

    /** Auto-generate without Agentic Reply asks for the reply itself: once, when the entry's answer is there. */
    @Test
    fun theReplyTheFormAsksForIsAskedForOnce() = test {
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        serve()
        next += lost
        val model = form(writeNewEntry)
        model.write("Yes.")
        model.submit()
        model.submit()
        assertEquals(1, saved.size)
        assertEquals(1, calls.count { it == "POST /api/nodes/30/llm" })
        assertEquals(99, opened.single().awaitLLM)
    }

    /** The app was ended after a lost answer: the text comes back from its draft, and the key with it. */
    @Test
    fun theKeyIsThereWithTheDraftWhenTheAppIsOpenedAgain() = test {
        serve()
        for (config in listOf(writeNewEntry, reply)) {
            listOf(saved, sends).forEach { it.clear() }
            next += lost
            form(config).also { it.write("Yes.") }.submit()
            appEnds()
            draft = "Yes."
            val again = form(config)
            again.start()
            assertEquals("Yes.", again.content)
            again.submit()
            assertEquals("${config.parentId}", 1, saved.size)
            assertEquals(keys()[0], keys()[1])
            allIsGone()
        }
    }

    /**
     * The app is ended after a saved entry, while its draft is being deleted. If the draft is still there, it comes
     * back with its key. If it is gone, the key is forgotten when the form opens: the same words are a new entry.
     */
    @Test
    fun anAppEndedWhileTheDraftIsDeletedLeavesNoKeyWithoutIt() = test {
        serve()
        for (config in listOf(TextMode.config(craftMode = false, glean = false, app), reply)) {
            for (deleted in listOf(false, true)) {
                listOf(saved, heldAtDelete).forEach { it.clear() }
                draft = "Good morning."
                deleteAnswer = {
                    if (deleted) draft = null
                    json(200, "{}").setHeadersDelay(5, TimeUnit.SECONDS)
                }
                val ended = form(config).also { it.write("Good morning.") }
                session.launch { ended.submit() }
                assertTrue(eventually { heldAtDelete.isNotEmpty() })
                appEnds()
                deleteAnswer = null
                assertEquals("the key is still on the phone", 1, storedKeys().size)

                val again = form(config)
                again.start()
                assertEquals(if (deleted) "" else "Good morning.", again.content)
                assertEquals("the key goes with the draft", if (deleted) 0 else 1, storedKeys().size)
                again.write("Good morning.")
                again.submit()
                assertNull(again.error)
                assertEquals("${config.parentId}, deleted $deleted", if (deleted) 2 else 1, saved.size)
                allIsGone()
            }
        }
    }

    /** Only the server's "no draft" counts: a draft that could not be read may be there. */
    @Test
    fun aDraftThatCannotBeReadKeepsTheKey() = test {
        serve()
        for (unread in listOf({ json(502, "{}") }, { lost(json(200, "{}")) })) {
            saved.clear()
            next += lost
            form(writeNewEntry).also { it.write("Yes.") }.submit()
            appEnds()
            draftAnswer = unread
            val again = form(writeNewEntry)
            again.start()
            again.write("Yes.")
            again.submit()
            assertEquals(1, saved.size)
            allIsGone()
        }
    }

    /** On a slow connection Send can be pressed before the server has said that there is no draft. */
    @Test
    fun aKeyMadeBeforeTheServerSaysThereIsNoDraftStays() = test {
        serve()
        next += lost
        draftAnswer = { json(404, "{}").setHeadersDelay(500, TimeUnit.MILLISECONDS) }
        val model = form(writeNewEntry)
        val starting = scope.launch { model.start() }
        model.write("Yes.")
        model.submit()
        assertNotNull(model.error)
        starting.join()
        assertEquals("the phone has it too", listOf(keys()[0]), storedKeys())
        model.submit()
        assertEquals(1, saved.size)
    }

    /**
     * The key belongs to the form that has the text: another one at the place that is sent, or discards the draft, takes
     * only the phone's copy away.
     */
    @Test
    fun aSecondFormAtTheSamePlaceLeavesTheFirstItsKey() = test {
        serve()
        for ((first, second) in listOf(TextMode.config(craftMode = false, glean = false, app) to writeNewEntry, reply to reply)) {
            for (discarded in listOf(false, true)) {
                appEnds()
                listOf(saved, sends, heldAtSend).forEach { it.clear() }
                next += lost
                val waiting = form(first).also { it.write("Yes.") }
                waiting.submit()
                draft = "Yes."
                val other = form(second)
                other.start()
                if (discarded) other.discardDraft() else other.submit()
                assertTrue(eventually { draft == null })
                assertTrue("the phone's copy is gone", eventually { storedKeys().isEmpty() })

                waiting.submit()
                assertEquals("${first.parentId}, discarded $discarded", 1, saved.size)
                assertEquals(1, keys().toSet().size)
                assertTrue("on the phone at each press", heldAtSend.all { it == listOf(keys()[0]) })
                // What is written next in either is new.
                other.write("Yes.")
                other.submit()
                assertEquals(2, saved.size)
                allIsGone()
            }
        }
    }

    // Send on a slow connection, the page left (or the sheet closed) and opened again while the press is still under way.

    /** A press of Send that is saved; its answer waits. */
    private class Press(val job: Job, private val answer: CountDownLatch) {
        suspend fun answered() {
            answer.countDown()
            job.join()
        }
    }

    private suspend fun press(model: NodeFormModel): Press {
        val answer = CountDownLatch(1)
        val before = sends.size
        next += { held ->
            answer.await(10, TimeUnit.SECONDS)
            held
        }
        val job = session.launch { model.submit() }
        assertTrue(eventually { sends.size > before })
        return Press(job, answer)
    }

    private suspend fun allIsGone() =
        assertTrue("its draft is gone, and the phone's key", eventually { draft == null && storedKeys().isEmpty() })

    /** The answer also empties the form opened since, while a reply's still reads the entry it is under too. */
    @Test
    fun aFormOpenedDuringAPressIsEmptyOnceTheEntryIsThere() = test {
        serve()
        for ((config, readsParent) in listOf(writeNewEntry to false, reply to false, reply to true)) {
            appEnds()
            listOf(saved, sends).forEach { it.clear() }
            val parent = CountDownLatch(if (readsParent) 1 else 0)
            parentAnswer = {
                parent.await(10, TimeUnit.SECONDS)
                json(404, "{}")
            }
            val first = press(form(config).also { it.write("Yes.") })
            draft = "Yes."
            val again = form(config)
            val starting = session.launch { again.start() }
            assertTrue(eventually { again.content == "Yes." })
            if (!readsParent) starting.join()
            first.answered()
            assertEquals("", again.content)
            allIsGone()
            parent.countDown()
            starting.join()
            assertEquals("", again.content)
            again.write("Yes.")
            again.submit()
            assertEquals("what is written then is new", 2, saved.size)
            allIsGone()
        }
        parentAnswer = null
    }

    /** The form opened since has the draft from before the entry was there: Send there gets that entry. */
    @Test
    fun aDraftReadDuringAPressBringsItsKeyAlong() = test {
        serve()
        for (config in listOf(writeNewEntry, reply)) {
            appEnds()
            listOf(saved, sends).forEach { it.clear() }
            opened.clear()
            val first = press(form(config).also { it.write("Yes.") })
            val asked = calls.size
            val read = CountDownLatch(1)
            draftAnswer = {
                read.await(10, TimeUnit.SECONDS)
                json(200, """{"id":3,"content":"Yes.","updated_at":"2026-12-24T06:00:00Z"}""")
            }
            val again = form(config)
            val starting = session.launch { again.start() }
            assertTrue(eventually { "GET /api/drafts/" in calls.drop(asked) })
            first.answered()
            allIsGone()
            read.countDown()
            starting.join()
            draftAnswer = null
            assertEquals("Yes.", again.content)
            again.submit()
            assertEquals("${config.parentId}", 1, saved.size)
            assertEquals(listOf(30, 30), opened.map { it.id })
            allIsGone()
        }
    }

    /** Send pressed there too, before the first answer. */
    @Test
    fun sentInBothFormsItIsOneEntry() = test {
        serve()
        for (config in listOf(writeNewEntry, reply)) {
            for (inOrder in listOf(true, false)) {
                appEnds()
                listOf(saved, sends).forEach { it.clear() }
                opened.clear()
                val first = press(form(config).also { it.write("Yes.") })
                draft = "Yes."
                val again = form(config)
                again.start()
                val second = press(again)
                listOf(first, second).let { if (inOrder) it else it.reversed() }.forEach { it.answered() }
                assertEquals("${config.parentId}, in order $inOrder", 1, saved.size)
                assertEquals(listOf(30, 30), opened.map { it.id })
                assertEquals("", again.content)
                allIsGone()
                again.write("Yes.")
                again.submit()
                assertEquals("what is written then is new", 2, saved.size)
                allIsGone()
            }
        }
    }

    /** Changed in the form opened again, the text is an entry of its own; an emptied box forgets the taken key. */
    @Test
    fun aKeyTakenWithTheDraftIsForgottenLikeAnyOther() = test {
        serve()
        for (change in listOf<NodeFormModel.() -> Unit>({ write("Yes, twice.") }, { write(""); write("Yes.") }, { discardDraft(); write("Yes.") })) {
            saved.clear()
            next += lost
            form(writeNewEntry).also { it.write("Yes.") }.submit()
            draft = "Yes."
            val again = form(writeNewEntry)
            again.start()
            again.run(change)
            again.submit()
            assertEquals(2, saved.size)
        }
    }

    // The reply the app asks for itself: Write New Entry without Agentic Reply, and the inline reply of a thread page.

    /** Forms whose page has gone on: the entry's thread is opening. */
    private val wentOn = AtomicInteger()

    private fun formThatAsks(config: NodeFormConfig): NodeFormModel = form(config).also { model ->
        // Each time the thread page is opened it has a model of its own.
        val page = config.parentId?.let { id ->
            ThreadModel(id, null, app, NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) }), scope)
        }
        model.onSuccess = { result ->
            scope.launch {
                if (page == null) {
                    app.open(AppRoute.Thread(result.id!!, result.awaitLLM))
                } else {
                    page.load()
                    page.inlineReplySent(result)
                }
                wentOn.incrementAndGet()
            }
        }
        model.onSavedMeanwhile = { result ->
            scope.launch {
                page?.load()
                page?.inlineReplySavedMeanwhile(result)
                wentOn.incrementAndGet()
            }
        }
    }

    /** Send pressed in one form, and a second one opened with the draft before the entry's answer is there. */
    private suspend fun openedAgainDuringAPress(config: NodeFormConfig): Pair<Press, NodeFormModel> {
        appEnds()
        saved.clear()
        wentOn.set(0)
        app.router.popToRoot()
        val first = press(formThatAsks(config).also { it.write("Yes.") })
        draft = "Yes."
        val again = formThatAsks(config)
        again.start()
        assertEquals("Yes.", again.content)
        return first to again
    }

    private fun serveForAReplyAskedFor() {
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        serve()
        parentAnswer = {
            json(200, """{"id":7,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
                "ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}""")
        }
    }

    /** Two forms with the same entry: the second asks while the first one's request is under way, or later. */
    @Test
    fun twoFormsWithTheSameEntryAskForItsReplyOnce() = test {
        serveForAReplyAskedFor()
        for (config in listOf(writeNewEntry, reply)) {
            for (underWay in listOf(false, true)) {
                val case = "${config.parentId}, under way $underWay"
                val asked = calls.count { it.endsWith("/llm") }
                val answer = CountDownLatch(if (underWay) 1 else 0)
                replyAnswer = {
                    answer.await(10, TimeUnit.SECONDS)
                    json(202, """{"node_id":99,"status":"pending"}""")
                }
                val (first, again) = openedAgainDuringAPress(config)
                val second = press(again)
                val both = listOf(session.launch { first.answered() }, session.launch {
                    assertTrue(case, eventually { calls.count { it.endsWith("/llm") } == asked + 1 })
                    if (!underWay) assertTrue(case, eventually { wentOn.get() == 1 })
                    second.answered()
                })
                if (underWay) delay(500)
                answer.countDown()
                both.joinAll()
                assertTrue(case, eventually { wentOn.get() == 2 })
                assertEquals("$case: one entry", 1, saved.size)
                assertEquals("$case: one reply asked for", asked + 1, calls.count { it.endsWith("/llm") })
                // Both wait for that reply.
                val thread = AppRoute.Thread(if (config.parentId == null) 99 else 30, 99)
                assertTrue(case, eventually { app.router.path(app.router.selectedTab.value).lastOrNull() == thread })
                assertTrue(case, app.router.path(app.router.selectedTab.value).all { it == thread })
                allIsGone()
            }
        }
    }

    /** A request that failed is made again, and a text changed meanwhile is an entry with its own reply. */
    @Test
    fun aReplyNotStartedOrToAnotherEntryIsAskedFor() = test {
        serveForAReplyAskedFor()
        for (config in listOf(writeNewEntry, reply)) {
            for (changed in listOf(false, true)) {
                val case = "${config.parentId}, changed $changed"
                val before = calls.size
                val answers = CopyOnWriteArrayList(listOf(if (changed) 202 else 500, 202))
                replyAnswer = { json(answers.removeAt(0), """{"node_id":99,"status":"pending"}""") }
                val (first, again) = openedAgainDuringAPress(config)
                if (changed) again.write("Yes, twice.")
                val second = if (changed) null else press(again)
                first.answered()
                assertTrue(case, eventually { wentOn.get() == 1 })
                second?.answered() ?: again.submit()
                assertTrue(case, eventually { wentOn.get() == 2 })
                assertEquals(
                    case, listOf("POST /api/nodes/30/llm", "POST /api/nodes/${if (changed) 31 else 30}/llm"),
                    calls.drop(before).filter { it.endsWith("/llm") },
                )
                allIsGone()
            }
        }
    }

    @Test
    fun aServerStillSavingSaysSoAndTheKeyStays() = test {
        val words = "This entry is still being saved. Press Send again in a moment."
        serve()
        next += lost
        next += { json(503, """{"error":"$words","code":"still_saving"}""") }
        val model = form(writeNewEntry)
        model.write("Yes.")
        model.submit()
        model.submit()
        assertEquals(words, model.error)
        assertEquals("Yes.", model.content)
        model.submit()
        assertEquals(1, keys().toSet().size)
        assertEquals(1, saved.size)
        assertEquals(1, opened.size)
    }

    /** Changed after a lost answer, a recording's text is saved as typed text at the press after the server's words. */
    @Test
    fun aRecordingThatIsNoLongerOpenIsLetGo() = test {
        val words = "This recording is already saved as an entry, as it was when you first pressed Send. " +
            "Press Send again to save this version as a new entry."
        serve()
        for ((config, route) in listOf(
            writeNewEntry to "/api/textmode/start",
            TextMode.config(craftMode = false, glean = false, app) to "/api/textmode/start",
            reply to "/api/nodes/",
        )) {
            listOf(sends, next).forEach { it.clear() }
            opened.clear()
            next += lost
            next += { json(409, """{"error":"$words","code":"recording_closed"}""") }
            val model = form(config, recorded = true)
            model.write("Said aloud.")
            model.submit()
            assertEquals("a lost answer keeps the recording", "s1", model.streamingSessionId)
            model.write("Said aloud, and more.")
            model.submit()
            assertEquals(words, model.error)
            assertEquals("Said aloud, and more.", model.content)
            model.submit()
            assertEquals(listOf(saveAsNode, saveAsNode, route), sends.map { it.path })
            assertEquals("Said aloud, and more.", sends.last().json!!["content"]!!.jsonPrimitive.content)
            assertEquals(1, keys().toSet().size)
            assertEquals(1, opened.size)
        }
    }

    // What the person writes after they emptied the box is new, also with the same words.

    private suspend fun keysAfterALostAnswerAnd(change: NodeFormModel.() -> Unit): List<String?> {
        listOf(sends, saved).forEach { it.clear() }
        next += lost
        val model = form(writeNewEntry)
        model.write("Yes.")
        model.submit()
        model.change()
        model.submit()
        assertEquals("Yes.", sends[1].json!!["content"]!!.jsonPrimitive.content)
        return keys()
    }

    @Test
    fun theKeyGoesWhenTheBoxIsEmptiedOrTheDraftDiscarded() = test {
        serve()
        for (emptied in listOf<NodeFormModel.() -> Unit>({ write("") }, { write("  \n") }, { discardDraft() })) {
            val (first, second) = keysAfterALostAnswerAnd {
                run(emptied)
                write("Yes.")
            }
            assertNotEquals(first, second)
            assertEquals(2, saved.size)
        }
        val (first, second) = keysAfterALostAnswerAnd {
            write("Y")
            write("Yes.")
        }
        assertEquals("text changed and changed back keeps the key", first, second)
        assertEquals(1, saved.size)
    }

    @Test
    fun eachPlaceHasItsOwnKey() = test {
        serve()
        next += lost
        next += lost
        val entry = form(writeNewEntry).also { it.write("Yes.") }
        val answer = form(reply).also { it.write("Yes.") }
        entry.submit()
        answer.submit()
        assertEquals(2, keys().toSet().size)
        answer.submit()
        entry.submit()
        assertEquals("one saved entry leaves the other's key", 2, saved.size)
    }

    /** An edit repeats the same body; the server compares its text. */
    @Test
    fun anEditHasNoKeyAndLeavesTheOthersAlone() = test {
        serve()
        next += lost
        form(writeNewEntry).also { it.write("Yes.") }.submit()
        val key = storedKeys()
        val edit = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "As it was.", PrivacyLevel.PRIVATE, AIUsage.CHAT)))
        edit.write("")
        edit.write("As it is.")
        edit.submit()
        edit.discardDraft()
        assertNull(body("PUT /api/nodes/9")!!.key)
        assertEquals(key, storedKeys())
    }
}
