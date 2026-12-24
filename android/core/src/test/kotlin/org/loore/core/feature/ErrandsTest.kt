package org.loore.core.feature

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.Runnable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.json.string
import org.loore.core.model.Errand
import org.loore.core.model.ErrandState
import org.loore.core.model.NodeUpdateResponse
import org.loore.core.model.ToolCallMeta
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiError
import org.loore.core.state.AppEnvironment
import org.loore.core.state.showsSavedContent
import org.loore.core.text.BubblePreview
import kotlin.coroutines.CoroutineContext

private const val LINE = "I could find out what you would be liable for."
private const val REPLY = "You put it back again.\n\n### Errand\n$LINE"
private const val NOTE = "What is the person liable for who signs for the hall?"

private fun meta(json: String): List<ToolCallMeta> = listOf(ToolCallMeta.from(LooreJson.parseObject(json)))

/** The rules of the web's `utils/errands.js` and the words of its pages. */
class ErrandTextTest {
    private val waiting = meta("""{"name":"propose_errand","status":"success","apply_status":"pending_approval"}""")

    @Test
    fun anOfferIsTheLineUnderItsHeading() {
        assertEquals(Errands.Split("You put it back again.", LINE), Errands.splitOffer(REPLY))
        assertEquals(Errands.Split("A\n\n\n\nB", LINE), Errands.splitOffer("A\n\n### Errand\n\n$LINE\n\nB"))
        assertEquals(LINE, Errands.splitOffer("## errand  \n$LINE").line)
        // No line under it, or another heading: the text stays as it is.
        for (text in listOf("### Errand", "### Errand\n\n### Priority\nx", "### Errands\n$LINE", "An errand\n$LINE", "")) {
            assertEquals(Errands.Split(text, ""), Errands.splitOffer(text))
        }
    }

    @Test
    fun theOfferNeedsTheServersMark() {
        assertEquals(Errands.Offer(LINE, waiting = true, errandId = null), Errands.offer(waiting, REPLY))
        // Errands are off: no mark, so the reply is plain text.
        assertNull(Errands.offer(null, REPLY))
        assertNull(Errands.offer(meta("""{"name":"propose_todo","status":"success"}"""), REPLY))
        // For somebody who only reads the thread the mark has no state: the sentence without buttons.
        assertEquals(Errands.Offer(LINE, waiting = false, errandId = null), Errands.offer(meta("""{"name":"propose_errand","status":"success"}"""), REPLY))
        val written = meta("""{"name":"propose_errand","status":"success","apply_status":"completed","errand_id":7}""")
        assertEquals(Errands.Offer(LINE, waiting = false, errandId = 7), Errands.offer(written, REPLY))
    }

    @Test
    fun aYesInTheSessionLeadsToItsNote() {
        assertEquals(Errands.Agreed(7, true), Errands.agreed(meta("""{"name":"apply_errand","status":"success","errand_id":7}""")))
        assertEquals(Errands.Agreed(null, false), Errands.agreed(meta("""{"name":"apply_errand","status":"error","error":"x"}""")))
        assertNull(Errands.agreed(waiting))
    }

    /** The answer first; what is long gets a title to fold it under. */
    @Test
    fun whatCameBackFallsIntoItsParts() {
        val result = meta("""{"name":"_errand","status":"success","errand_id":7,"part":"result"}""")
        val content = "### What came back\n\nYou would be liable.\n\nOne page could not be opened.\n\n" +
            "**How sure this is.** Fairly.\n\n**What it rests on**\n\n1. One\n   more\n\n2. Two\n\n**What wasn't found**\n\n- a price\n\n" +
            "**A draft**\n\nDear Ms \\[name\\],\n\n**Now yours.** Ask the town."
        val parts = Errands.resultParts(result, content)!!
        assertEquals("### What came back\n\nYou would be liable.\n\nOne page could not be opened.", parts.lead)
        assertEquals(listOf("", "2 findings with their sources", "What wasn't found", "A draft", ""), parts.sections.map { it.title })
        assertEquals("**How sure this is.** Fairly.", parts.sections.first().text)
        assertEquals("Dear Ms \\[name\\],", parts.sections[3].text)
        val one = Errands.resultParts(result, "A\n\n**What it rests on**\n\n1. One")!!
        assertEquals("1 finding with its source", one.sections.single().title)
        assertEquals("What it rests on", Errands.resultParts(result, "A\n\n**What it rests on**\n\nNothing.")!!.sections.single().title)
        assertEquals(7, Errands.ofResult(result))
        // Loore's own words, and any other entry, are shown as they are.
        assertNull(Errands.resultParts(meta("""{"name":"_errand","status":"success","errand_id":7,"part":"meaning"}"""), content))
        assertNull(Errands.resultParts(waiting, content))
        assertNull(Errands.ofResult(waiting))
    }

    @Test
    fun theErrandAsTheServerSendsIt() {
        val errand = Errand.from(
            LooreJson.parseObject(
                """{"id":7,"state":"back","step":null,"node_id":30,"next_id":null,"intention":"i","questions":[{"q":"Q","a":"A"}],"text":"t","hers":"h",
                "left_out":["a","b"],"sent":"s","provider":"OpenAI","waiting":false,"trail":[{"kind":"page","line":"","words":"","url":"https://law.example/a","host":"law.example, part 1 of 3"}],
                "result":{"answer":"Yes.","remarks":["Loore stopped searching.","One page wasn't there."],"draft":"","findings":[]},"result_node_id":41,"meaning":"m","message":null,"fine":true,"sent_at":"2027-01-04T21:10:00Z"}""",
            ),
        )
        assertEquals(ErrandState.BACK, errand.state)
        assertEquals(listOf("a", "b"), errand.leftOut)
        assertEquals("law.example, part 1 of 3", errand.trail.single().host)
        assertEquals(listOf("Loore stopped searching.", "One page wasn't there."), errand.result?.remarks)
        assertEquals("", errand.message)
        assertEquals(41, errand.sessionNodeId)
        // A field an older server doesn't have, and a state this app doesn't know.
        val bare = Errand.from(LooreJson.parseObject("""{"id":7,"state":"resting","result":{"answer":"Yes."}}"""))
        assertEquals(emptyList<String>(), bare.result?.remarks)
        assertEquals(ErrandState.UNKNOWN, bare.state)
    }

    @Test
    fun theWayInWords() {
        val away = errand("""{"state":"away","step":"searching","trail":[
            {"kind":"page","line":"","words":"","url":"https://zero.example/a","host":"zero.example"},
            {"kind":"search","line":"Looking for the law","words":"liability hall","url":"","host":""},
            {"kind":"page","line":"","words":"","url":"https://one.example/a","host":"one.example"},
            {"kind":"reread","line":"Read its answer again","words":"","url":"","host":""}]}""")
        val groups = Errands.together(away.trail)
        assertEquals(listOf("", "Looking for the law", "Read its answer again"), groups.map { it.line })
        assertEquals(listOf(1, 2, 0), groups.map { it.steps.size })
        assertEquals("searched for “liability hall”", Errands.searchedFor(groups[1].steps[0].words))
        assertEquals("Looking further", Errands.now(away))
        assertEquals("Looking for a start", Errands.now(away.copy(trail = emptyList())))
        assertEquals("Waiting for its turn", Errands.now(away.copy(waiting = true)))
        assertEquals("Writing down what it found", Errands.now(away.copy(step = "writing_up")))
        assertEquals("Reading its answer again against the pages", Errands.now(away.copy(step = "rereading")))
        assertEquals("Opening the pages again, to see whether every quoted sentence stands there", Errands.now(away.copy(step = "checking")))
        assertEquals("Loore is writing what it means for you", Errands.now(away.copy(step = "meaning")))
        assertEquals(4, Errands.trailNow(away).size)
        assertEquals(3, Errands.trailNow(away.copy(step = "rereading")).size)
        assertEquals(
            listOf(true, true, true, false, false),
            listOf("searching", "writing_up", "rereading", "checking", "meaning").map { Errands.canStop(away.copy(step = it)) },
        )
    }

    @Test
    fun howItEnded() {
        val sent = errand("""{"state":"back","sent_at":"2027-01-04T21:10:00Z","result":{"answer":"Yes."}}""")
        assertEquals("It is back" to "Yes.", Errands.endTitle(sent) to Errands.endText(sent))
        assertEquals("You deleted what came back.", Errands.endText(sent.copy(result = null)))
        val stopped = sent.copy(state = ErrandState.STOPPED, result = null)
        assertEquals("Stopped" to "You stopped it. What it had looked at until then stands here.", Errands.endTitle(stopped) to Errands.endText(stopped))
        assertEquals("AI is off.", Errands.endText(stopped.copy(message = "AI is off.")))
        val failed = sent.copy(state = ErrandState.FAILED, result = null, message = "This month's AI usage is used up, so Loore stopped.")
        assertEquals("It came back without a result" to "This month's AI usage is used up, so Loore stopped.", Errands.endTitle(failed) to Errands.endText(failed))
        assertEquals("The note was not written", Errands.endTitle(failed.copy(sentAt = null)))
        assertTrue(Errands.deleteQuestion(sent).endsWith("What came back stays in your session until you delete it there."))
        assertEquals("Delete the note and everything that belongs to it?", Errands.deleteQuestion(failed))
    }

    @Test
    fun whereTheTextGoesAndWhatWentWrong() {
        val note = errand("""{"state":"note","provider":"Anthropic"}""")
        assertEquals(
            "The text on the sheet is all that goes out. It goes to Anthropic, the provider of your model, which searches the web with " +
                "words from it and passes them to a search company.",
            Errands.whereItGoes(note),
        )
        assertTrue("It goes to the provider of your model which searches" in Errands.whereItGoes(note.copy(provider = null)))
        assertEquals("Loore did not answer. Try again in a moment.", Errands.problem(ApiError.Transport(ApiError.TransportKind.OFFLINE, "x")))
        assertEquals("That did not work. Try again.", Errands.problem(ApiError.Server(500, null)))
    }

    @Test
    fun itsPlacesInTheRestOfTheApp() {
        val route = AppRoute.parse("/errands/7", AppEnvironment.PRODUCTION)
        assertEquals(AppRoute.Errand(7), route)
        assertEquals(AppRoute.Errand(7), AppRoute.parse("https://loore.org/errands/7", AppEnvironment.PRODUCTION))
        assertNull(AppRoute.Errand(7).preferredTab)
        assertEquals("/errands/7", AppRoute.Errand(7).webPath)
        assertEquals(AppRoute.Home, AppRoute.parse("/errands/x", AppEnvironment.PRODUCTION))
        assertTrue(showsSavedContent(AppRoute.Errand(7)))
        assertEquals("You put it back again.\n\n$LINE", BubblePreview.withoutErrandHeading(REPLY))
        assertEquals("What came back\n\nYou would be liable.", BubblePreview.withoutErrandHeading("### What came back\n\nYou would be liable."))
        assertEquals("### Errands are fine", BubblePreview.withoutErrandHeading("### Errands are fine"))
        assertEquals(
            "This thread holds text you didn't write (a saved reference and what an errand brought back), so Loore asks before the AI changes your data.",
            ToolApprovalGroup.reason(listOf("errand", "saved_reference")),
        )
        assertEquals("1 reply stays at Chat. Because of the web.", ThreadModel.keptFromTrainRepliesNote(1, "Because of the web."))
        assertEquals("3 replies stay at Chat. ${ThreadModel.TRAIN_REFUSED_MESSAGE}", ThreadModel.keptFromTrainRepliesNote(3))
        val answer = NodeUpdateResponse.from(LooreJson.parseObject("""{"node":{"id":1,"content":"x"},"kept_from_train":1,"kept_from_train_message":"m"}"""))
        assertEquals("m", answer.keptFromTrainMessage)
    }

    private fun errand(json: String): Errand = Errand.from(JsonObject(LooreJson.parseObject("""{"id":7}""") + LooreJson.parseObject(json)))
}

/** The errand's page: what goes out is what stands on the sheet, only "Send it" sends, and every end is said. */
class ErrandModelTest : StubbedAppTest() {
    private fun view(state: String, vararg more: Pair<String, String>): String {
        val fields = linkedMapOf(
            "id" to "7", "state" to "\"$state\"", "step" to "null", "node_id" to "30", "next_id" to "null", "questions" to "[]",
            "text" to "\"$NOTE\"", "hers" to "\"Whether you sign.\"", "left_out" to "[\"the name of the town\"]", "provider" to "\"Anthropic\"",
            "trail" to "[]", "result" to "null", "result_node_id" to "null", "meaning" to "\"\"", "message" to "null", "fine" to "false", "sent_at" to "null",
        )
        fields += more
        return fields.entries.joinToString(",", "{", "}") { "\"${it.key}\":${it.value}" }
    }

    private val away = view("away", "step" to "\"searching\"", "sent" to "\"$NOTE\"", "sent_at" to "\"2027-01-04T21:10:00Z\"")
    private val broken: MockResponse get() = MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST)

    /** What the server answers; a test changes it on the way. */
    private var answers: (Seen) -> MockResponse = { json(200, view("note")) }

    /** As in the app (`Dispatchers.Main.immediate`): what is launched on the screens' thread begins at once, within the launch. */
    private val screens = CoroutineScope(
        SupervisorJob(scope.coroutineContext[Job]) + object : CoroutineDispatcher() {
            private val thread = runBlocking(main) { Thread.currentThread() }
            override fun isDispatchNeeded(context: CoroutineContext) = Thread.currentThread() !== thread
            override fun dispatch(context: CoroutineContext, block: Runnable) = main.dispatch(context, block)
        },
    )

    private val offers = ErrandOffers(app, screens)

    private suspend fun opened(answer: (Seen) -> MockResponse, saveMs: Long = 40): ErrandModel {
        answers = answer
        backend.stub { answers(it) }
        app.router.push(AppRoute.Thread(30))
        app.router.push(AppRoute.Errand(7))
        val model = ErrandModel(7, app, screens, offers, pollMs = 40, saveMs = saveMs, retryMs = 40).apply { leaveMs = 0 }
        model.appeared()
        assertTrue(eventually { model.state.value.errand != null || model.state.value.gone || model.state.value.loadProblem != null })
        return model
    }

    private val path: List<AppRoute> get() = app.router.path(app.router.selectedTab.value)

    @Test
    fun whatIsSentIsWhatStandsOnTheSheet() = test {
        val model = opened({ r -> json(200, if (r.path.endsWith("/send")) away else view("note")) }, saveMs = 5_000)
        assertEquals(NOTE, model.state.value.text)
        model.change("My own words")
        model.send()
        // A second press, and writing after the press, do nothing.
        model.send()
        model.change("Something later")
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.AWAY })
        assertEquals(1, calls.count { it == "POST /api/errands/7/send" })
        assertEquals("My own words", body("POST /api/errands/7/send")?.string("text"))
        // The change that waited to be saved does not come after the sending.
        model.left()
        delay(60)
        assertFalse("PUT /api/errands/7" in calls)
    }

    /** A save that failed never lets the old text go out: the sheet's own text is sent. */
    @Test
    fun aFailedSaveNeverSendsTheOldText() = test {
        val model = opened({ r ->
            when {
                r.method == "PUT" -> broken
                r.path.endsWith("/send") -> json(200, away)
                else -> json(200, view("note"))
            }
        })
        model.change("My own words")
        assertTrue(eventually { model.state.value.saved == ErrandModel.Saved.NOT_YET })
        assertEquals("Your changes are not saved yet.", model.state.value.saved.text)
        model.send()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.AWAY })
        assertEquals("My own words", body("POST /api/errands/7/send")?.string("text"))
    }

    @Test
    fun theSheetIsSavedByItselfAndAgainAfterALostConnection() = test {
        var connected = false
        val model = opened({ r -> if (r.method == "PUT" && !connected) broken else json(200, view("note", "text" to "\"Changed\"")) })
        app.online.value = false
        model.change("Changed again")
        assertTrue(eventually { model.state.value.saved == ErrandModel.Saved.NOT_YET })
        // Somewhere else and back: the text still stands there, whatever the server has.
        model.left()
        model.appeared()
        assertTrue(eventually { calls.count { it == "GET /api/errands/7" } >= 2 })
        delay(60)
        assertEquals("Changed again", model.state.value.text)
        connected = true
        app.online.value = true
        assertTrue(eventually { model.state.value.saved == ErrandModel.Saved.SAVED })
        assertEquals("Changed again", body("PUT /api/errands/7")?.string("text"))
    }

    /** The phone is turned, or the app left and opened again, without a connection: the change is saved as soon as there is one. */
    @Test
    fun aChangeIsSavedLaterAfterThePageWasLeftAndOpenedAgain() = test {
        var connected = false
        val model = opened({ r -> if (r.method == "PUT" && !connected) broken else json(200, view("note")) })
        model.change("Changed before the turn")
        assertTrue(eventually { model.state.value.saved == ErrandModel.Saved.NOT_YET })
        model.left()
        model.appeared()
        delay(100)
        connected = true
        assertTrue(eventually { model.state.value.saved == ErrandModel.Saved.SAVED })
        assertEquals("Changed before the turn", body("PUT /api/errands/7")?.string("text"))
    }

    @Test
    fun leavingThePageSavesAtOnce() = test {
        val model = opened({ json(200, view("note")) }, saveMs = 60_000)
        model.change("Typed in the last second")
        model.left()
        assertTrue(eventually { body("PUT /api/errands/7")?.string("text") == "Typed in the last second" })
        // Back on it: what the web changed meanwhile is shown, nothing of theirs is lost by it.
        answers = { json(200, view("note", "text" to "\"Changed on the web\"")) }
        model.appeared()
        assertTrue(eventually { model.state.value.text == "Changed on the web" })
    }

    /** An answer to a save that comes after "Send it" is an old one. */
    @Test
    fun aLateSaveDoesNotBringTheNoteBack() = test {
        val model = opened({ r ->
            when {
                r.method == "PUT" -> json(200, view("note", "text" to "\"One\"")).setBodyDelay(300, java.util.concurrent.TimeUnit.MILLISECONDS)
                r.path.endsWith("/send") -> json(200, away)
                r.method == "GET" && "POST /api/errands/7/send" in calls -> json(200, away)
                else -> json(200, view("note"))
            }
        }, saveMs = 0)
        model.change("One")
        assertTrue(eventually { "PUT /api/errands/7" in calls })
        model.send()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.AWAY })
        delay(400)
        assertEquals(ErrandState.AWAY, model.state.value.errand?.state)
        assertNull(model.state.value.problem)
    }

    @Test
    fun anEmptySheetIsNotSentAndARefusalIsSaid() = test {
        val capped = "This month's AI usage is used up, so Loore stopped."
        val model = opened({ r -> if (r.path.endsWith("/send")) json(409, """{"error":"$capped","code":"capped"}""") else json(200, view("note")) }, saveMs = 60_000)
        model.change("  ")
        assertFalse(model.state.value.canSend)
        model.send()
        model.change("x")
        assertTrue(model.state.value.canSend)
        model.send()
        assertTrue(eventually { model.state.value.problem == capped })
        assertEquals("x", model.state.value.text)
        assertEquals(ErrandState.NOTE, model.state.value.errand?.state)
        assertEquals(1, calls.count { it == "POST /api/errands/7/send" })
        assertTrue(model.state.value.canSend)
    }

    /** The answer to "Send it" was lost: the page asks how it stands, and nothing is sent twice. */
    @Test
    fun aLostAnswerIsAskedFor() = test {
        var arrived = false
        val model = opened({ r ->
            if (r.path.endsWith("/send")) {
                arrived = true
                broken
            } else {
                json(200, if (arrived) away else view("note"))
            }
        })
        model.send()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.AWAY && !model.state.value.busy && model.state.value.problem == null })
        assertEquals(1, calls.count { it == "POST /api/errands/7/send" })
    }

    @Test
    fun whatStaysTheirsIsStruckAndPutBack() = test {
        val model = opened({ r -> json(200, if (r.method == "PUT") view("note", "hers" to "\"${r.json?.string("hers")}\"") else view("note")) })
        model.strike()
        assertTrue(eventually { model.state.value.errand?.hers == "" })
        assertEquals("", body("PUT /api/errands/7")?.string("hers"))
        assertEquals("Whether you sign.", model.state.value.struck)
        model.strike()
        assertTrue(eventually { model.state.value.errand?.hers == "Whether you sign." })
        // The sheet has nothing to do with it.
        assertNull(body("PUT /api/errands/7")?.get("text"))
        assertEquals(NOTE, model.state.value.text)
    }

    @Test
    fun theQuestionsMayStayEmpty() = test {
        val questions = """[{"q":"In which country?"},{"q":"Would you sign yourself?"}]"""
        var written = false
        val model = opened({ r ->
            when {
                r.path.endsWith("/answers") -> json(200, view("writing"))
                written -> json(200, view("note"))
                "POST /api/errands/7/answers" in calls -> json(200, view("writing"))
                else -> json(200, view("questions", "questions" to questions, "text" to "\"\""))
            }
        })
        assertEquals(listOf("", ""), model.state.value.answers)
        model.answer(1, "Myself")
        model.sendAnswers()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.WRITING })
        assertEquals(listOf("", "Myself"), body("POST /api/errands/7/answers")!!["answers"]!!.jsonArray.map { it.jsonPrimitive.content })
        // The page asks by itself until the note is there.
        written = true
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.NOTE })
        assertEquals(NOTE, model.state.value.text)
    }

    @Test
    fun itAsksOnlyWhileThePageIsThere() = test {
        val model = opened({ json(200, away) })
        assertTrue(eventually { calls.size >= 3 })
        model.left()
        delay(60)
        val asked = calls.size
        delay(200)
        assertEquals(asked, calls.size)
        // Back again after a while: it came back meanwhile.
        answers = { json(200, view("back", "sent_at" to "\"x\"", "result" to """{"answer":"Yes."}""", "result_node_id" to "41")) }
        model.appeared()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.BACK })
        delay(100)
        val settled = calls.size
        delay(200)
        assertEquals(settled, calls.size)
        // What came back stands in another thread than the page before: that one opens.
        model.toSession()
        assertEquals(AppRoute.Thread(41), path.last())
        assertEquals(3, path.size)
    }

    @Test
    fun stopKeepsWhatItHadLookedAt() = test {
        val trail = """[{"kind":"search","line":"Looking","words":"w","url":"","host":""}]"""
        val model = opened({ r -> json(200, if (r.path.endsWith("/stop") || "POST /api/errands/7/stop" in calls) view("stopped", "trail" to trail, "sent_at" to "\"x\"") else away) })
        model.stop()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.STOPPED })
        assertEquals(1, model.state.value.errand?.trail?.size)
    }

    /** "Don't write it": nothing of it is kept, and the session is there again. */
    @Test
    fun aNoteThatIsNotWantedIsNotWritten() = test {
        val model = opened({ r -> json(200, if (r.path.endsWith("/stop")) """{"ok":true,"gone":true}""" else view("writing")) })
        model.stop()
        assertTrue(eventually { path == listOf<AppRoute>(AppRoute.Thread(30)) })
        assertTrue(7 in offers.state.value.gone)
        val asked = calls.size
        delay(150)
        assertEquals(asked, calls.size)
    }

    @Test
    fun deletingAsksFirstAndLeadsBack() = test {
        val model = opened({ json(200, if (it.method == "DELETE") """{"ok":true}""" else view("note")) }, saveMs = 60_000)
        model.change("Not wanted")
        model.askDelete(true)
        assertTrue(model.state.value.asks)
        assertFalse("DELETE /api/errands/7" in calls)
        model.delete()
        assertTrue(eventually { path == listOf<AppRoute>(AppRoute.Thread(30)) })
        model.left()
        delay(60)
        // Nothing is written to an errand that is gone.
        assertFalse("PUT /api/errands/7" in calls)
    }

    /** From the updates or a link: the session takes this page's place. */
    @Test
    fun withoutTheSessionBelowItTheSessionTakesItsPlace() = test {
        val model = opened({ json(200, if (it.method == "DELETE") """{"ok":true}""" else view("note")) })
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Errand(7)))
        model.delete()
        assertTrue(eventually { path == listOf<AppRoute>(AppRoute.Thread(30)) })
    }

    /** The conversation in Voice goes on: the way back is the way to it. */
    @Test
    fun fromVoiceTheSessionIsTheConversation() = test {
        val model = opened({ json(200, view("note")) })
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Voice(), AppRoute.Errand(7)))
        model.toSession()
        assertEquals(listOf<AppRoute>(AppRoute.Voice()), path)
    }

    @Test
    fun anErrandThatIsNotThereSaysSo() = test {
        val model = opened({ json(404, """{"error":"Not found"}""") })
        assertTrue(model.state.value.gone)
        delay(150)
        assertEquals(1, calls.size)
    }

    @Test
    fun aPageThatCouldNotBeReadIsReadAgain() = test {
        val model = opened({ broken })
        assertEquals(Errands.NO_ANSWER, model.state.value.loadProblem)
        answers = { json(200, view("note")) }
        model.readAgain()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.NOTE && model.state.value.loadProblem == null })
    }

    @Test
    fun aNoteThatCouldNotBeWrittenIsTriedAgain() = test {
        val model = opened({ r -> json(200, if (r.path.endsWith("/retry")) view("writing") else view("failed", "text" to "\"\"", "message" to "\"m\"")) })
        assertTrue(Errands.neverSent(model.state.value.errand!!))
        model.retry()
        assertTrue(eventually { model.state.value.errand?.state == ErrandState.WRITING })
        assertFalse(calls.any { it.endsWith("/send") })
    }

    // Under a reply

    private val offer = Errands.Offer(LINE, waiting = true, errandId = null)

    @Test
    fun writeTheNoteOpensItsPage() = test {
        backend.stub { json(201, view("writing")) }
        app.router.push(AppRoute.Thread(41))
        offers.write(41, stay = false)
        offers.write(41, stay = false)
        assertTrue(eventually { path.last() == AppRoute.Errand(7) })
        assertEquals("""{"node_id":41}""", backend.seen.single { it.call == "POST /api/errands" }.body)
        val shown = offers.state.value.shown(41, offer)
        assertFalse(shown.waiting)
        assertEquals(7, shown.errandId)
        // Another reply's offer still waits; the server's own record goes before the press.
        assertTrue(offers.state.value.shown(43, offer).waiting)
        assertNull(offers.state.value.shown(41, offer.copy(waiting = false)).errandId)
        offers.gone(7)
        assertNull(offers.state.value.shown(41, offer).errandId)
        assertFalse(offers.state.value.shown(41, offer).waiting)
    }

    /** In Voice the session goes on: the note is a link. And somebody who went on is not called back. */
    @Test
    fun theVoiceScreenStays() = test {
        backend.stub { json(201, view("writing")) }
        app.router.push(AppRoute.Voice())
        offers.write(41, stay = true)
        assertTrue(eventually { offers.state.value.shown(41, offer).errandId == 7 })
        assertEquals(listOf<AppRoute>(AppRoute.Voice()), path)
        offers.write(43, stay = false)
        app.router.pop()
        assertTrue(eventually { offers.state.value.shown(43, offer).errandId == 7 })
        assertEquals(emptyList<AppRoute>(), path)
    }

    @Test
    fun notNowKeepsTheSentence() = test {
        var off = true
        backend.stub { if (off) json(409, """{"error":"This month's AI usage is used up, so Loore stopped."}""") else json(200, """{"ok":true}""") }
        offers.setAside(41)
        assertTrue(eventually { offers.state.value.shown(41, offer).problem != null })
        assertTrue(offers.state.value.shown(41, offer).waiting)
        off = false
        offers.setAside(41)
        assertTrue(eventually { !offers.state.value.shown(41, offer).waiting })
        assertEquals(LINE, offers.state.value.shown(41, offer).line)
        assertNull(offers.state.value.shown(41, offer).problem)
        assertEquals("POST /api/errands/aside", calls.last())
    }

    // Under what came back

    @Test
    fun underTheResultItAsksUntilLooresWordsAreThere() = test {
        var state = 0
        backend.stub {
            state += 1
            when (state) {
                1 -> json(200, view("away", "step" to "\"meaning\""))
                2 -> broken
                else -> json(200, view("back", "meaning" to "\"On 2 December you signed.\""))
            }
        }
        val model = ErrandResultModel(7, app, screens, pollMs = 30)
        model.appeared()
        assertTrue(eventually { model.errand.value?.meaning == "On 2 December you signed." })
        delay(100)
        assertEquals(3, calls.size)
        // Deleted, or errands are off: nothing but the entry's own text.
        backend.stub { json(404, "{}") }
        model.left()
        model.appeared()
        assertTrue(eventually { model.errand.value == null })
        delay(100)
        assertEquals(4, calls.size)
    }

    @Test
    fun whatIsMissingGoesIntoANewNote() = test {
        backend.stub { json(201, view("note").replace("\"id\":7", "\"id\":8")) }
        app.router.push(AppRoute.Thread(41))
        val model = ErrandJudgementModel(7, app, screens)
        model.open(true)
        model.setMissing("What an insurance costs")
        model.again()
        assertTrue(eventually { path.last() == AppRoute.Errand(8) })
        assertEquals("What an insurance costs", body("POST /api/errands/7/again")?.string("missing"))
        assertEquals(ErrandJudgementModel.State(), model.state.value)
        assertFalse(calls.any { it.endsWith("/send") })
    }

    @Test
    fun aNewNoteChangedElsewhereIsNotWrittenOver() = test {
        val error = "You have changed the new note already, so Loore left it as it is."
        backend.stub { json(409, """{"error":"$error","code":"newer","errand_id":9}""") }
        val model = ErrandJudgementModel(7, app, screens)
        model.open(true)
        model.setMissing("A date")
        model.again()
        assertTrue(eventually { model.state.value.problem == error && !model.state.value.busy })
        assertEquals(9, model.state.value.newer)
        // What was typed is still there.
        assertEquals("A date", model.state.value.missing)
        assertEquals(emptyList<AppRoute>(), path)
    }

    @Test
    fun thatIsWhatINeededIsKept() = test {
        backend.stub { json(200, view("back", "fine" to "true")) }
        var changed: Errand? = null
        ErrandJudgementModel(7, app, screens).fine { changed = it }
        assertTrue(eventually { changed?.fine == true })
        assertEquals(listOf("POST /api/errands/7/fine"), calls)
    }
}
