package org.loore.app

import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.thread.ThreadPage
import org.loore.app.feature.thread.ThreadScreen
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodeFormResult
import org.loore.core.feature.ThreadModel
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * What is written under an entry follows the entry's AI usage on its page: the form below it, also after
 * an edit on the same page, and the reply sheet of another entry, which starts with that entry's own while
 * its request for it has no answer. The page comes from inside the client; nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class ReplyFollowsEntryTest {
    @get:Rule
    val compose = createComposeRule()

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val page = request.url.encodedPath == "/api/nodes/7"
        val body = if (page) {
            """{"id":7,"content":"The kitchen is quiet again.","node_type":"user","privacy_level":"private","ai_usage":"chat",
               "reply_ai_usage":"chat","user":{"id":5,"username":"ana"},"ancestors":[],"created_at":"2026-12-20T09:00:00Z",
               "children":[{"id":8,"content":"For me only.","node_type":"user","user_id":5,"username":"ana","privacy_level":"private",
               "ai_usage":"none","created_at":"2026-12-20T10:00:00Z","children":[]}]}"""
        } else {
            "{}"
        }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(if (page) 200 else 404).message("stand-in")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build()

    @Test
    fun theFormsUnderAnEntryTakeItsAIUsage() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, username = "ana", approved = true, termsUpToDate = true, craftMode = true, defaultAIUsage = AIUsage.CHAT))
        }
        val models = SessionModels(app)
        val thread = ThreadModel(7, null, app, null, models.scope)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                ThreadScreen(thread, app, models, ThreadPage(AppTab.LOG, 0), openNode = {}, onLink = {}, severalGleanSources = false)
            }
        }
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("aiUsage.select").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("aiUsage.select").assertTextContains("Chat", substring = true)

        /** The entry's edit form is opened, and its answer arrives. */
        fun saved(usage: AIUsage) {
            val entry = thread.node!!.copy(aiUsage = usage, replyAIUsage = usage)
            compose.runOnIdle {
                models.scope.launch {
                    thread.beginEdit(thread.target(thread.node!!))
                    thread.editSaved(NodeFormResult(id = 7, editedNode = entry))
                }
            }
            compose.waitForIdle()
        }
        saved(AIUsage.OFF)
        compose.onNodeWithTag("aiUsage.select").assertTextContains("None", substring = true)
        saved(AIUsage.CHAT)
        compose.onNodeWithTag("aiUsage.select").assertTextContains("Chat", substring = true)

        compose.runOnIdle { thread.beginReply(thread.target(thread.node!!.children.single())) }
        compose.waitForIdle()
        assertEquals(AIUsage.OFF, models.form("sheet/reply/8") { error("the reply sheet has no form") }.aiUsage)
        models.close()
    }
}
