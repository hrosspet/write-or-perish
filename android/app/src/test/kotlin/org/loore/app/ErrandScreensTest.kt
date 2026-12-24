package org.loore.app

import android.os.Looper
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.hasStateDescription
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isHeading
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.errand.ErrandOffer
import org.loore.app.feature.errand.ErrandScreen
import org.loore.app.feature.log.BubbleData
import org.loore.app.feature.thread.ThreadPage
import org.loore.app.feature.thread.ThreadScreen
import org.loore.app.feature.updates.NotificationItem
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.feature.UpdatesModel
import org.loore.core.model.CurrentUser
import org.loore.core.model.LogCard
import org.loore.core.model.ToolCallMeta
import org.loore.core.model.UpdateNotification
import org.loore.core.model.UpdatesPayload
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.IOException
import java.util.concurrent.CopyOnWriteArrayList

private const val LINE = "I could find out what you would be liable for."
private const val NOTE = "What is the person liable for who signs for the hall?"

/**
 * Errands (A.240) on the screen: each state of the errand's page, the offer
 * under a reply and what stands under an answer, in the order it is read.
 * The requests are answered in the client itself; nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
@Config(qualifiers = "w360dp-h640dp")
class ErrandScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val calls = CopyOnWriteArrayList<Pair<String, String>>()

    /** What the server answers to "METHOD /path": status and body; null: no connection. */
    @Volatile
    private var answers: (String) -> Pair<Int, String>? = { 404 to """{"error":"Not found"}""" }

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val call = "${request.method} ${request.url.encodedPath}"
        calls += call to (request.body?.let { b -> Buffer().also(b::writeTo).readUtf8() } ?: "")
        val (status, body) = answers(call) ?: throw IOException("no connection")
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(status).message("stand-in")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val app: AppState by lazy {
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, username = "ines", approved = true, termsUpToDate = true))
        }
    }
    private val models: SessionModels by lazy { SessionModels(app) }
    private val links = mutableListOf<String>()

    @After
    fun stop() {
        models.errand(7).left()
    }

    private fun view(state: String, vararg more: Pair<String, String>): String {
        val fields = linkedMapOf(
            "id" to "7", "state" to "\"$state\"", "node_id" to "30", "next_id" to "null", "intention" to "\"Let the repair café live without me\"",
            "questions" to "[]", "text" to "\"$NOTE\"", "hers" to "\"Whether you sign.\"", "left_out" to "[\"the name of the town\"]",
            "provider" to "\"Anthropic\"", "sent" to "\"$NOTE\"", "trail" to TRAIL, "sent_at" to "\"2027-01-04T21:10:00Z\"", "fine" to "false",
        )
        fields += more
        return fields.entries.joinToString(",", "{", "}") { "\"${it.key}\":${it.value}" }
    }

    private fun open(answer: (String) -> Pair<Int, String>?) {
        answers = answer
        app.router.push(AppRoute.Thread(30))
        app.router.push(AppRoute.Errand(7))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ErrandScreen(models.errand(7), app, onLink = { links += it }) } }
        until { models.errand(7).state.value.let { it.errand != null || it.gone || it.loadProblem != null } }
    }

    private fun tag(name: String): SemanticsNodeInteraction = compose.onNodeWithTag(name)

    private fun until(done: () -> Boolean) {
        // The answers come from the client's threads: what they left on the main thread runs first.
        compose.waitUntil(10_000) {
            shadowOf(Looper.getMainLooper()).idle()
            done()
        }
        compose.waitForIdle()
    }

    private fun shown(text: String) = compose.onAllNodes(hasText(text)).fetchSemanticsNodes().isNotEmpty()

    private fun top(text: String): Float =
        compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().firstOrNull()?.positionInRoot?.y ?: error("not on the screen: $text")

    private fun inThisOrder(vararg texts: String) {
        val tops = texts.map(::top)
        assertEquals("the order of ${texts.toList()}", tops.sorted(), tops)
    }

    // The errand's own page

    @Test
    fun loreWritesTheNote() {
        open { 200 to view("writing") }
        compose.onNodeWithText("Loore is writing it.").assertIsDisplayed()
        compose.onNodeWithText("It reads your session for this, as for any answer. Nothing goes out: you read the note first.").assertIsDisplayed()
        tag("errand.dontWrite").assertHasClickAction()
        assertTrue(compose.onAllNodesWithTag("errand.send").fetchSemanticsNodes().isEmpty())
    }

    @Test
    fun theQuestionsAreAnsweredOrLeftEmpty() {
        open { call -> 200 to if (call.endsWith("/answers")) view("writing") else view("questions", "questions" to """[{"q":"In which country?"},{"q":"Would you sign?"}]""") }
        compose.onNodeWithText("In which country?").assertExists()
        tag("errand.answer.1").performScrollTo().performTextReplacement("Myself")
        tag("errand.sendAnswers").performScrollTo().performClick()
        until { shown("Loore is writing it.") }
        assertEquals("""{"answers":["","Myself"]}""", calls.single { it.first.endsWith("/answers") }.second)
    }

    /** The sheet, what is not on it, and only then "Send it" with where the text goes. */
    @Test
    fun theNoteIsReadBeforeItCanGo() {
        open { call -> if (call.startsWith("PUT")) null else 200 to if (call.endsWith("/send")) view("away", "step" to "\"searching\"") else view("note") }
        inThisOrder(
            "The note", "For your intention “Let the repair café live without me”", "Whoever goes has only this sheet", NOTE, "What Loore left out",
            "the name of the town", "No other user sees this list.", "What stays yours: Whether you sign.", "Send it", "The text on the sheet is all that goes out.",
            "Back to the session",
        )
        // No connection while it is changed: it says so, and what goes is what stands there.
        tag("errand.sheet").performScrollTo().performTextReplacement("My own words")
        until { shown("Your changes are not saved yet.") }
        tag("errand.send").performScrollTo().assertIsEnabled().performClick()
        until { shown("On its way") }
        assertEquals("""{"text":"My own words"}""", calls.single { it.first.endsWith("/send") }.second)
    }

    @Test
    fun anEmptySheetDoesNotGo() {
        open { 200 to view("note") }
        tag("errand.sheet").performScrollTo().performTextReplacement(" ")
        compose.waitForIdle()
        tag("errand.send").performScrollTo().assertIsNotEnabled()
        // Struck, what stays theirs still stands there.
        answers = { 200 to view("note", "hers" to "\"\"", "text" to "\" \"") }
        tag("errand.strike").performScrollTo().performClick()
        until { shown("Put it back") }
        compose.onNodeWithText("What stays yours: Whether you sign.").assertExists()
    }

    @Test
    fun onItsWayItSaysWhatItLooksFor() {
        open { 200 to view("away", "step" to "\"searching\"") }
        inThisOrder(
            "On its way", "It takes some minutes, up to half an hour.", "Stop", "What a private person is liable for", "searched for “liability hall town”",
            "law.example, part 1 of 3", "Looking further", "The note that went out",
        )
        compose.onNodeWithText("law.example, part 1 of 3").performScrollTo().performClick()
        assertEquals(listOf("https://law.example/a"), links)
        // The sheet is closed here; it opens in place.
        assertFalse(shown(NOTE))
        compose.onNode(hasTestTag("errand.sent").and(hasStateDescription("Collapsed"))).performScrollTo().performClick()
        assertTrue(shown(NOTE))
        compose.onNode(hasTestTag("errand.sent").and(hasStateDescription("Expanded"))).assertExists()
    }

    @Test
    fun pastTheSearchThereIsNothingToStop() {
        open { 200 to view("away", "step" to "\"meaning\"") }
        compose.onNodeWithText("Loore is writing what it means for you").assertExists()
        // Its room stays, so that the trail doesn't jump; there is nothing to press or to hear.
        tag("errand.stop").assertDoesNotExist()
        assertFalse(shown("Stop"))
    }

    /** The line on Home: looking is the main button of an errand's line, in the last place; "Got it" of every other. */
    @Test
    fun theLineOnHomeLeadsToTheErrand() {
        val updates = UpdatesModel(UpdatesPayload(), app.api, scope)
        val looked = mutableListOf<String>()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                Column {
                    NotificationItem(UpdateNotification(1, "errand", "Your errand is back", link = "/node/41"), updates) { looked += it }
                    NotificationItem(UpdateNotification(2, "profile_ready", "Your profile is ready", link = "/profile"), updates) { looked += it }
                }
            }
        }
        fun left(text: String, which: Int) = compose.onAllNodesWithText(text)[which].getUnclippedBoundsInRoot().left
        assertTrue(left("Later", 0) < left("Got it", 0) && left("Got it", 0) < left("Take a look", 0))
        assertTrue(left("Later", 1) < left("Take a look", 1) && left("Take a look", 1) < left("Got it", 1))
        compose.onAllNodesWithText("Take a look")[0].performClick()
        assertEquals(listOf("/node/41"), looked)
    }

    /** The answer, the server's sentences about the work, Loore's own words; then the rest. */
    @Test
    fun itIsBack() {
        open {
            200 to view(
                "back", "result" to """{"answer":"You would be liable.","remarks":["The time for this errand is used up.","One quoted sentence wasn't found."],"draft":"Dear Ms [name],"}""",
                "result_node_id" to "41", "meaning" to "\"In October it ran for an hour without you.\"",
            )
        }
        inThisOrder(
            "It is back", "You would be liable.", "The time for this errand is used up.", "One quoted sentence wasn't found.", "What this means for you",
            "In October it ran for an hour without you.", "Read all of it in your session", "That's what I needed", "What it looked for", "The note that went out",
            "Delete this errand",
        )
        compose.onNode(hasText("What this means for you").and(isHeading())).assertExists()
        tag("errand.copyDraft").performScrollTo().performClick()
        until { shown("Copied.") }
        // "Send it again" asks what is missing; the new note opens, nothing is sent.
        answers = { 201 to view("note").replace("\"id\":7", "\"id\":8") }
        tag("errand.again").performScrollTo().performClick()
        compose.waitForIdle()
        tag("errand.missing").performScrollTo().performTextReplacement("What an insurance costs")
        tag("errand.addMissing").performScrollTo().performClick()
        until { app.router.path(app.router.selectedTab.value).last() == AppRoute.Errand(8) }
        assertEquals("""{"missing":"What an insurance costs"}""", calls.single { it.first.endsWith("/again") }.second)
        assertFalse(calls.any { it.first.endsWith("/send") })
    }

    @Test
    fun withoutAResultItSaysWhy() {
        open { 200 to view("failed", "message" to "\"This month's AI usage is used up, so Loore stopped.\"", "result" to "null") }
        inThisOrder("It came back without a result", "This month's AI usage is used up, so Loore stopped.", "Send it again", "What it looked for", NOTE, "Back to the session")
        tag("errand.fine").assertDoesNotExist()
        tag("errand.meaning").assertDoesNotExist()
        // Deleting asks first, and "Keep it" keeps it.
        tag("errand.delete").performScrollTo().performClick()
        compose.onNodeWithText("Delete the note and everything that belongs to it?").assertIsDisplayed()
        tag("errand.keep").performClick()
        compose.waitForIdle()
        assertFalse(calls.any { it.first.startsWith("DELETE") })
        tag("errand.delete").performScrollTo().performClick()
        answers = { 200 to """{"ok":true}""" }
        tag("errand.deleteNow").performClick()
        until { app.router.path(app.router.selectedTab.value) == listOf<AppRoute>(AppRoute.Thread(30)) }
    }

    @Test
    fun aNoteThatWasNeverSentIsTriedAgain() {
        open { 200 to view("failed", "sent_at" to "null", "sent" to "\"\"", "trail" to "[]", "text" to "\"\"", "message" to "\"m\"") }
        compose.onNodeWithText("The note was not written").assertIsDisplayed()
        tag("errand.retry").assertIsDisplayed()
        tag("errand.again").assertDoesNotExist()
    }

    /** Deleted, another person's, or errands are off: 404. */
    @Test
    fun anErrandThatIsNotThere() {
        open { 404 to """{"error":"Not found"}""" }
        compose.onNodeWithText("This errand is not there").assertIsDisplayed()
        compose.onNodeWithText("It was deleted, or the entry it belonged to was.").assertIsDisplayed()
        tag("errand.home").assertIsDisplayed()
    }

    @Test
    fun withoutAConnectionItSaysSo() {
        open { null }
        compose.onNodeWithText("Loore did not answer. Try again in a moment.").assertIsDisplayed()
        answers = { 200 to view("writing") }
        models.errand(7).readAgain()
        until { shown("Loore is writing it.") }
    }

    // Under a reply

    private fun meta(json: String): List<ToolCallMeta> = listOf(ToolCallMeta.from(LooreJson.parseObject(json)))
    private val waiting = """{"name":"propose_errand","status":"success","apply_status":"pending_approval"}"""
    private val reply = "You put it back again.\\n\\n### Errand\\n$LINE"

    private fun node(content: String, meta: String, llm: Boolean = true) =
        """{"id":41,"content":"$content","node_type":"${if (llm) "llm" else "user"}","user":{"id":5,"username":"ines"},"human_owner_id":5,"llm_model":${if (llm) "\"claude-opus-5.5\"" else "null"},
        "llm_task_status":"completed","tool_calls_meta":$meta,"privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}"""

    private fun openThread(content: String, meta: String, errand: (String) -> Pair<Int, String>?) {
        answers = { call -> if (call == "GET /api/nodes/41") 200 to node(content, meta) else if ("/errands" in call) errand(call) else 404 to "{}" }
        val route = AppRoute.Thread(41)
        app.router.push(route)
        compose.setContent {
            LooreTheme(ThemeChoice.LIGHT) {
                ThreadScreen(models.thread(AppTab.REFLECT, 0, route), app, models, ThreadPage(AppTab.REFLECT, 0), openNode = {}, onLink = { links += it }, severalGleanSources = false)
            }
        }
        until { models.thread(AppTab.REFLECT, 0, route).state.value.node != null }
    }

    @Test
    fun theOfferStandsUnderTheReplyWithItsTwoAnswers() {
        openThread(reply, "[$waiting]") { 200 to """{"ok":true}""" }
        inThisOrder("You put it back again.", LINE, "Write the note")
        assertFalse(shown("Errand"))
        assertEquals(1, compose.onAllNodes(hasText(LINE, substring = true)).fetchSemanticsNodes().size)
        tag("errand.aside").performClick()
        until { compose.onAllNodesWithTag("errand.write").fetchSemanticsNodes().isEmpty() }
        // The sentence stays, as the server keeps it.
        compose.onNodeWithText(LINE).assertExists()
        assertEquals("""{"node_id":41}""", calls.single { it.first == "POST /api/errands/aside" }.second)
    }

    @Test
    fun writeTheNoteOpensTheErrand() {
        openThread(reply, "[$waiting]") { 201 to view("writing") }
        tag("errand.write").performClick()
        until { app.router.path(app.router.selectedTab.value).last() == AppRoute.Errand(7) }
        // Back under the reply: the way to it, and no second offer.
        tag("errand.open").assertHasClickAction()
        tag("errand.write").assertDoesNotExist()
    }

    /** Off: the server writes no mark, and the reply is plain text. */
    @Test
    fun withoutErrandsNothingHintsAtThem() {
        openThread("You put it back again.", "null") { error("nothing is asked") }
        compose.onNodeWithText("You put it back again.", substring = true).assertExists()
        tag("errand.offer").assertDoesNotExist()
        assertFalse(calls.any { "/errands" in it.first })
    }

    /** A yes in the session: the way to its note. */
    @Test
    fun aYesInTheSessionLeadsToTheNote() {
        openThread("I'll write it.", """[{"name":"apply_errand","status":"success","errand_id":7}]""") { 404 to "{}" }
        tag("errand.agreed").performClick()
        assertEquals(AppRoute.Errand(7), app.router.path(app.router.selectedTab.value).last())
    }

    /** In Voice the session goes on: the note is a link there. */
    @Test
    fun inVoiceTheScreenStays() {
        answers = { 201 to view("writing") }
        app.router.push(AppRoute.Voice())
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    ErrandOffer(41, "You put it back again.\n\n### Errand\n$LINE", meta(waiting), app, models, stay = true)
                }
            }
        }
        tag("errand.write").performClick()
        until { compose.onAllNodesWithTag("errand.open").fetchSemanticsNodes().isNotEmpty() }
        assertEquals(listOf<AppRoute>(AppRoute.Voice()), app.router.path(app.router.selectedTab.value))
        compose.onNodeWithText("Open the errand").assertIsDisplayed()
    }

    private val cameBack = "### What came back\\n\\nYou would be liable.\\n\\nOne page could not be opened.\\n\\n**How sure this is.** Fairly.\\n\\n" +
        "**What it rests on**\\n\\n1. The rule stands in the law.\\n\\n2. Towns often insure.\\n\\n**What wasn't found**\\n\\n- a price\\n\\n" +
        "**A draft**\\n\\nDear Ms \\\\[name\\\\],\\n\\n**Now yours.** Ask the town."
    private val resultMeta = """[{"name":"_errand","status":"success","errand_id":7,"part":"result"}]"""

    /** Directly under the answer Loore's words on it, then how sure it is, then the long parts, closed, then the two answers. */
    @Test
    fun underTheAnswerStandWhatItMeans() {
        openThread(cameBack, resultMeta) { 200 to view("back", "result" to """{"answer":"x","draft":"Dear Ms [name],"}""", "meaning" to "\"In October it ran for an hour without you.\"") }
        until { shown("What this means for you") }
        inThisOrder(
            "You would be liable.", "One page could not be opened.", "What this means for you", "In October it ran for an hour without you.", "How sure this is.",
            "2 findings with their sources", "What wasn't found", "A draft", "Now yours.", "That's what I needed", "Send it again with what is missing", "Copy the draft",
        )
        assertFalse(shown("The rule stands in the law."))
        compose.onNodeWithText("2 findings with their sources").performScrollTo().performClick()
        compose.onNodeWithText("The rule stands in the law.", substring = true).assertExists()
        tag("errand.fine").performScrollTo().performClick()
        until { calls.any { it.first == "POST /api/errands/7/fine" } }
        tag("errand.page").performScrollTo().performClick()
        assertEquals(AppRoute.Errand(7), app.router.path(app.router.selectedTab.value).last())
    }

    /** The words on it are still being written: the answer is not left to stand alone. */
    @Test
    fun beforeLooresWordsAreThereItSaysSo() {
        openThread(cameBack, resultMeta) { 200 to view("away", "step" to "\"meaning\"") }
        until { shown("Loore is writing it.") }
        inThisOrder("You would be liable.", "What this means for you", "Loore is writing it.", "How sure this is.")
        tag("errand.judgement").assertDoesNotExist()
        answers = { 200 to view("back", "meaning" to "\"Loore hasn't compared this with your entries.\"", "result" to """{"answer":"x","draft":""}""") }
        until { shown("Loore hasn't compared this with your entries.") }
        tag("errand.copyDraft").assertDoesNotExist()
    }

    /** Errands were switched off, or it was deleted: what came back stays readable. */
    @Test
    fun withoutTheErrandTheEntryStays() {
        openThread(cameBack, resultMeta) { 404 to """{"error":"Not found"}""" }
        until { calls.any { it.first == "GET /api/errands/7" } }
        inThisOrder("You would be liable.", "How sure this is.", "2 findings with their sources", "Now yours.")
        tag("errand.meaning").assertDoesNotExist()
        tag("errand.judgement").assertDoesNotExist()
        tag("errand.page").assertDoesNotExist()
    }

    /** On a card the sentence stands without its heading; a person's own text is left alone. */
    @Test
    fun aCardHasTheSentenceWithoutItsHeading() {
        val text = "You put it back again.\n\n### Errand\n$LINE"
        assertEquals("You put it back again.\n\n$LINE", BubbleData.of(LogCard(id = 41, preview = text, llmModel = "claude-opus-5.5")).text)
        assertEquals(text, BubbleData.of(LogCard(id = 42, preview = text)).text)
    }

    private companion object {
        const val TRAIL = """[{"kind":"search","line":"What a private person is liable for","words":"liability hall town","url":"","host":""},
            {"kind":"page","line":"","words":"","url":"https://law.example/a","host":"law.example, part 1 of 3"}]"""
    }
}
