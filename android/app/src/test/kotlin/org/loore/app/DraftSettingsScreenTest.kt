package org.loore.app

import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.text.AnnotatedString
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.log.LogScreen
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.util.concurrent.atomic.AtomicReference

/**
 * Write New Entry opened again shows the privacy and AI usage chosen with its
 * draft (A.245): the sheet, its two selectors (without craft mode only for
 * such a draft) and Discard draft. The draft is kept by the client itself, as
 * `/api/drafts/` keeps it; nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class DraftSettingsScreenTest {
    @get:Rule
    val compose = createComposeRule()

    /** The new entry's draft, as the last save left it. */
    private val draft = AtomicReference<JsonObject?>(null)

    private val answeringClient = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val drafts = request.url.encodedPath == "/api/drafts/"
        when {
            drafts && request.method == "POST" -> {
                val sent = LooreJson.parseObject(Buffer().also { request.body!!.writeTo(it) }.readUtf8())
                val kept = draft.get() ?: JsonObject(mapOf("privacy_level" to JsonNull, "ai_usage" to JsonNull))
                draft.set(JsonObject(kept + sent + ("id" to JsonPrimitive(5))))
            }
            drafts && request.method == "DELETE" -> draft.set(null)
        }
        val body = draft.get()?.takeIf { drafts }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1)
            .code(if (body == null) 404 else 200).message("stand-in")
            .body((body?.toString() ?: "{}").toResponseBody("application/json".toMediaType())).build()
    }.build()

    private fun app(craftMode: Boolean): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port, and answered by the client itself: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = answeringClient, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(
                CurrentUser(
                    id = 5, approved = true, termsUpToDate = true, craftMode = craftMode,
                    defaultAIUsage = AIUsage.CHAT, defaultPrivacyLevel = PrivacyLevel.PUBLIC,
                ),
            )
        }
    }

    /** Runs [test] on the Log, whose plus opens the form. */
    private fun log(craftMode: Boolean, test: () -> Unit) {
        val app = app(craftMode)
        val models = SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { LogScreen(app, models.log, models, onOpenNode = {}) }
        }
        test()
        models.close()
    }

    /** Opens the form again: the draft's text is in it. */
    private fun openAgain(text: String) {
        compose.onNodeWithTag("log.write").performClick()
        val shown = hasTestTag("nodeForm.text.new") and hasText(text)
        compose.waitUntil(5_000) { compose.onAllNodes(shown).fetchSemanticsNodes().isNotEmpty() }
    }

    private fun close() {
        compose.onNodeWithText("Close").performScrollTo().performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("nodeForm.text.new").fetchSemanticsNodes().isEmpty() }
    }

    private fun discard() {
        compose.onNodeWithTag("nodeForm.discard.new").performScrollTo().performClick()
        compose.waitUntil(5_000) { draft.get() == null }
        compose.onNodeWithTag("nodeForm.text.new")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.EditableText, AnnotatedString("")))
    }

    private fun choose(selector: String, option: String) {
        compose.onNodeWithTag(selector).performScrollTo().performClick()
        compose.onNodeWithText(option, substring = true).performClick()
    }

    private fun shows(privacy: String, aiUsage: String) {
        compose.onNodeWithTag("privacy.select").assertTextContains(privacy, substring = true)
        compose.onNodeWithTag("aiUsage.select").assertTextContains(aiUsage, substring = true)
    }

    /** The form without its selectors; the line above Send says that the entry will be public. */
    private fun showsNoSelectors() {
        compose.onNodeWithTag("privacy.select").assertDoesNotExist()
        compose.onNodeWithTag("aiUsage.select").assertDoesNotExist()
        compose.onNodeWithTag("nodeForm.privacyNotice").assertTextEquals("This entry will be public.")
    }

    private fun kept(key: String): String? = (draft.get()?.get(key) as? JsonPrimitive)?.contentOrNull

    @Test
    fun theSelectorsShowWhatWasChosenWhenTheFormIsOpenedAgain() = log(craftMode = true) {
        compose.onNodeWithTag("log.write").performClick()
        shows("Public", "Chat")
        compose.onNodeWithTag("nodeForm.text.new").performTextReplacement("A first line.")
        choose("privacy.select", "Private · No other user can see this")
        choose("aiUsage.select", "None · No AI access")
        // Saved at once, with no letter typed after them.
        compose.waitUntil(5_000) { kept("privacy_level") == "private" && kept("ai_usage") == "none" }
        close()

        openAgain("A first line.")
        shows("Private", "None")
        discard()
        shows("Public", "Chat")
    }

    @Test
    fun withoutCraftModeTheyShowForADraftThatBringsASetting() = log(craftMode = false) {
        draft.set(LooreJson.parseObject("""{"id":5,"content":"A first line.","privacy_level":null,"ai_usage":null}"""))
        openAgain("A first line.")
        showsNoSelectors()
        close()

        draft.set(LooreJson.parseObject("""{"id":5,"content":"A first line.","privacy_level":null,"ai_usage":"none"}"""))
        openAgain("A first line.")
        shows("Public", "None")
        compose.onNodeWithTag("nodeForm.privacyNotice").assertDoesNotExist()
        compose.onNodeWithText("Agentic Reply").assertDoesNotExist()
        choose("privacy.select", "Private · No other user can see this")
        compose.waitUntil(5_000) { kept("privacy_level") == "private" }
        shows("Private", "None")
        discard()
        showsNoSelectors()
    }
}
