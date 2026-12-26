package org.loore.app

import androidx.compose.foundation.layout.Column
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.write.NodeForm
import org.loore.app.feature.write.caretIn
import org.loore.app.feature.write.typedInto
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodeFormConfig
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.shadows.ShadowLooper
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList

private const val DISCARD = "DELETE /api/drafts/streaming/s1/discard"
private const val STATUS = "GET /api/drafts/streaming/s1/status"

/**
 * A recording that waits in the writing form's place (A.247): the form asks
 * under its text, and the recording's text comes in after what is typed. The
 * client answers itself; nothing here reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class LeftRecordingScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private val asked = CopyOnWriteArrayList<String>()
    private val answers = ConcurrentHashMap(
        mapOf(
            "GET /api/drafts/" to (200 to """{"id":5,"content":"Typed.","interrupted":{"id":8,"session_id":"s1","note":"This part came late."}}"""),
            STATUS to (200 to """{"session_id":"s1","streaming_status":"completed","content":"Spoken.","chunks":[]}"""),
        ),
    )

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val call = chain.request().run { "$method ${url.encodedPath}" }
        asked += call
        // The form's own draft is no news to it.
        if (call == "POST /api/drafts/") answers["GET /api/drafts/"] = 404 to """{"error":"No draft found"}"""
        val (code, body) = answers[call] ?: (200 to """{"id":5,"content":""}""")
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(code).message("stand-in")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build()

    /** Runs [test] on a new entry's form, once its draft is in it. */
    private fun form(text: String, test: () -> Unit) {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, craftMode = true, defaultAIUsage = AIUsage.CHAT))
        val models = SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                Column { NodeForm("test", NodeFormConfig(parentId = null), app, models, onSuccess = {}) }
            }
        }
        waitFor(holds(text))
        test()
        models.close()
    }

    private fun holds(text: String) =
        hasTestTag("nodeForm.text.new") and SemanticsMatcher.expectValue(SemanticsProperties.EditableText, AnnotatedString(text))

    private fun waitFor(what: SemanticsMatcher) = waitUntil { compose.onAllNodes(what).fetchSemanticsNodes().isNotEmpty() }

    private fun waitUntil(what: () -> Boolean) = compose.waitUntil(5_000) {
        ShadowLooper.idleMainLooper()
        what()
    }

    // Below the selectors, past the test screen's height.
    private fun press(tag: String) = compose.onNodeWithTag(tag).performSemanticsAction(SemanticsActions.OnClick)

    private fun isShown(tag: String) = compose.onAllNodesWithTag(tag).fetchSemanticsNodes().isNotEmpty()

    @Test
    fun theRecordingsTextComesInAfterTheTypedOne() = form("Typed.") {
        compose.onNodeWithTag("nodeForm.recording").assertTextEquals("Unfinished Voice recording")
        compose.onNodeWithTag("nodeForm.recording.note")
            .assertTextEquals("This part came late. Recover turns the recording into text in this box.")
        compose.onNodeWithTag("nodeForm.recording.take").assertTextEquals("Recover")
        assertFalse(STATUS in asked)

        press("nodeForm.recording.take")
        waitFor(holds("Typed.\n\nSpoken."))
        assertFalse(isShown("nodeForm.recording"))
        // It stands above the field until the text is sent or discarded.
        compose.onNodeWithTag("nodeForm.recordingNote").assertTextEquals("This part came late.")
        press("nodeForm.discard.new")
        waitFor(holds(""))
        assertFalse(isShown("nodeForm.recordingNote"))
    }

    @Test
    fun aDiscardThatIsRefusedSaysSoAndTheOfferStays() = form("Typed.") {
        answers[DISCARD] = 503 to "{}"
        compose.onNodeWithTag("nodeForm.recording.dismiss").assertTextEquals("Discard")
        press("nodeForm.recording.dismiss")
        waitUntil { isShown("nodeForm.recording.problem") }
        compose.onNodeWithTag("nodeForm.recording.problem").assertTextEquals("The recording couldn't be discarded. Please try again.")
        assertEquals(true, isShown("nodeForm.recording"))

        answers[DISCARD] = 200 to "{}"
        answers["GET /api/drafts/"] = 200 to """{"id":5,"content":"Typed."}"""
        press("nodeForm.recording.dismiss")
        waitUntil { !isShown("nodeForm.recording") }
        assertFalse(isShown("nodeForm.recording.problem"))
        compose.onNodeWithTag("nodeForm.text.new")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.EditableText, AnnotatedString("Typed.")))
    }

    /** Until its text is here nothing is written, sent or discarded. */
    @Test
    fun theFormWaitsForTheRecordingsText() = form("Typed.") {
        fun boxIsOpen(open: Boolean) = SemanticsMatcher.expectValue(SemanticsProperties.IsEditable, open)
        compose.onNodeWithTag("nodeForm.text.new").assert(boxIsOpen(true))
        answers[STATUS] = 200 to """{"session_id":"s1","streaming_status":"finalizing","content":"Spo","chunks":[]}"""
        press("nodeForm.recording.take")
        waitFor(holds("Typed.\n\nSpo"))
        for (tag in listOf("nodeForm.discard.new", "nodeForm.send.new")) compose.onNodeWithTag(tag).assertIsNotEnabled()
        compose.onNodeWithTag("nodeForm.text.new").assert(boxIsOpen(false))
    }

    /** To the end of what comes in, but not away from where the person writes. */
    @Test
    fun theCaretStaysWhereThePersonWrites() {
        fun field(text: String, caret: Int, from: Int = caret) = TextFieldValue(text, TextRange(from, caret))
        assertEquals(TextRange(11), caretIn("Typed. One.", field("Typed.", 6)))
        assertEquals(TextRange(3), caretIn("Typed. One.", field("Typed.", 3)))
        assertEquals("a selection, too", TextRange(1, 4), caretIn("Typed. One.", field("Typed.", 4, from = 1)))
        assertEquals("another text", TextRange(5), caretIn("Other", field("Typed.", 3)))
        assertEquals(TextRange(0), caretIn("", field("Typed.", 3)))
        // Words above it, too, and in between.
        val whole = "# A heading\n\nOne.\n\nTwo.\n\nThree.\n\nFour."
        for (letters in listOf("O", "One", "One.\n\n", "One.\n\nTh", "One.\n\nThree")) {
            val caret = caretIn(whole, field("One.\n\nThree.", letters.length))
            assertTrue("$letters: $caret", whole.substring(0, caret.end).endsWith(letters.substringAfterLast("\n")))
            assertTrue(whole.substring(caret.end).startsWith("One.\n\nThree.".substring(letters.length).substringBefore("\n")))
        }
    }

    /** A letter typed in the moment in which the recording's next words come in: the box gets both. */
    @Test
    fun whatIsTypedWhileWordsComeInKeepsBoth() {
        val field = TextFieldValue("Typed. One.", TextRange(6))
        val typed = TextFieldValue("Typed!. One.", TextRange(6), composition = TextRange(0, 6))
        assertEquals(typed.copy(text = "Typed!. One. Two."), typedInto(field, typed, "Typed. One. Two."))
        assertEquals("nothing came in", typed, typedInto(field, typed, "Typed. One."))
        assertEquals("another text: what is typed now", typed, typedInto(field, typed, "Another text"))
        // They came in further up: what the keyboard is working on moves down with its letters.
        val both = typedInto(field, typed, "Early.\n\nTyped. One.\n\nTwo.")
        assertEquals("Early.\n\nTyped!. One.\n\nTwo.", both.text)
        assertEquals("Early.\n\nTyped!", both.text.substring(0, both.selection.end))
        assertEquals("Typed!", both.composition!!.let { both.text.substring(it.start, it.end) })
    }

    /** Whatever is typed over what, and wherever words come in, the box has both. */
    @Test
    fun aKeyAndWordsInTheSameMoment() {
        val old = "One.\n\nThree."
        val whole = "Zero.\n\nOne.\n\nTwo.\n\nThree.\n\nFour."
        for ((from, to) in listOf(0 to 0, 2 to 2, 2 to 3, 4 to 4, 5 to 5, 6 to 6, 8 to 10, 12 to 12, 11 to 12)) {
            val typed = TextFieldValue(old.replaceRange(from, to, "x"), TextRange(from + 1))
            val both = typedInto(TextFieldValue(old, TextRange(to)), typed, whole)
            assertEquals("$from to $to", whole, both.text.replaceFirst("x", old.substring(from, to)))
            assertEquals("$from to $to", both.text.indexOf('x') + 1, both.selection.end)
        }
    }
}
