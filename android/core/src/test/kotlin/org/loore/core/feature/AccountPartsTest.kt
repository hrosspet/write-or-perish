package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.auth.StoredCookie
import org.loore.core.model.CurrentUser
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.Phase
import java.util.Collections

/**
 * Account's parts from the iPhone's PR 904 that Android lacked: Sign out
 * everywhere (A.153) and Background tasks (#599), with the web's sentences.
 * Against a local stand-in; nothing reaches a server.
 */
class AccountPartsTest {
    private val backend = TestBackend()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val app = AppState(backend.client, backend.auth, InMemoryPrefs(), scope, deviceZone = { "Europe/Prague" }).apply {
        skipUpdates = true
    }
    private val requests: MutableList<RecordedRequest> = Collections.synchronizedList(mutableListOf())

    private fun serve(routes: Map<String, () -> MockResponse>) {
        backend.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests += request
                return routes["${request.method} ${request.requestUrl?.encodedPath}"]?.invoke() ?: backend.json(404, """{"error":"not found"}""")
            }
        }
    }

    private fun user(extra: String = "") =
        """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true$extra}}"""

    private suspend fun signedIn(extra: String = "", routes: Map<String, () -> MockResponse> = emptyMap()) {
        serve(mapOf("GET /api/dashboard/" to { backend.json(200, user(extra)) }) + routes)
        backend.jar.set(StoredCookie("session", "s1", "127.0.0.1").toCookie(sessionOnly = true))
        backend.vault.capture(backend.jar.all())
        app.loadUser()
        assertEquals(Phase.SignedIn, app.phase.value)
    }

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
    }

    @Test
    fun signOutEverywhereSendsAnEmptyJsonBodyAndOnlyASuccessSignsThisPhoneOut() = runBlocking {
        var answer = 500
        signedIn(routes = mapOf("POST /auth/sign-out-everywhere" to {
            if (answer == 200) backend.json(200, """{"ok":true}""") else backend.json(answer, """{"error":"Try again later."}""")
        }))
        val model = AccountModel(app)
        model.askSignOutEverywhere()
        assertTrue(model.state.value.signOutEverywhereAsked)
        model.signOutEverywhere()
        assertEquals("the server's words, in the question", "Try again later.", model.state.value.signOutEverywhereError)
        assertTrue(model.state.value.signOutEverywhereAsked)
        assertEquals(Phase.SignedIn, app.phase.value)
        val post = requests.last { it.requestUrl?.encodedPath == "/auth/sign-out-everywhere" }
        assertEquals("{}", post.body.readUtf8())
        assertTrue(post.getHeader("Content-Type").orEmpty().startsWith("application/json"))

        answer = 302
        model.signOutEverywhere()
        assertEquals("a redirect is a failure too", AccountModel.SIGN_OUT_EVERYWHERE_FAILED, model.state.value.signOutEverywhereError)
        assertEquals(Phase.SignedIn, app.phase.value)

        model.closeSignOutEverywhere()
        assertFalse(model.state.value.signOutEverywhereAsked)
        assertNull(model.state.value.signOutEverywhereError)

        answer = 200
        model.askSignOutEverywhere()
        model.signOutEverywhere()
        assertEquals(Phase.SignedOut, app.phase.value)
        assertFalse("the stored sign-in is gone", backend.vault.hasRecord)
        assertEquals(
            listOf(
                "Every browser and phone signed in to this account is signed out, this one too. To use Loore there again, sign in again.",
                "The Chrome clipper's token keeps working. You can revoke it on the References page.",
            ),
            AccountModel.SIGN_OUT_EVERYWHERE_PARAGRAPHS,
        )
    }

    /** No answer is not a no: nothing is selected until the person chooses; the helper says what each choice does. */
    @Test
    fun backgroundTasksShowsTheAnswerAndSavesAChangeOrSaysItDidNot() = runBlocking {
        var fails = false
        signedIn(
            extra = ""","profile_provider":"anthropic"""",
            routes = mapOf("PUT /api/dashboard/user" to {
                if (fails) backend.json(500, """{"error":"boom"}""")
                else backend.json(200, user(""","profile_provider":"anthropic","profile_both_providers":true"""))
            }),
        )
        val model = AccountModel(app)
        assertEquals("", model.backgroundTasksChoice)
        assertEquals(listOf("both" to "Anthropic and OpenAI", "one" to "Anthropic only"), model.backgroundTasksOptions)
        assertEquals(
            "Loore does some work in the background, such as building your profile from your writing. In our tests, using both gave the best results. With both, your writing can be read by OpenAI's and Anthropic's models. With Anthropic only, all of it stays with Anthropic, as it does until you answer.",
            AccountModel.backgroundTasksHelper(app.user.value),
        )
        model.saveBackgroundTasks(both = true)
        val put = requests.last { it.method == "PUT" }
        assertEquals("""{"profile_both_providers":true}""", put.body.readUtf8())
        assertEquals("both", model.backgroundTasksChoice)
        assertTrue(AccountModel.backgroundTasksHelper(app.user.value).endsWith("all of it stays with Anthropic."))

        fails = true
        model.saveBackgroundTasks(both = false)
        assertEquals("Couldn't save your answer. Please try again.", model.state.value.backgroundTasksError)
        assertEquals("the saved answer stays", "both", model.backgroundTasksChoice)

        val sentence = "Two things use OpenAI whichever you choose: turning recordings into text and reading text aloud. If you keep to Anthropic, Glean uses Anthropic's Haiku, and search by meaning is off, because search data is computed by OpenAI."
        assertEquals(sentence, AccountModel.backgroundTasksNote(app.user.value))
        assertEquals(sentence, AccountModel.OPENAI_PATHS_NOTE)
        assertNull(AccountModel.backgroundTasksNote(CurrentUser(id = 1, profileProvider = "openai")))

        assertEquals("your default model's provider", AccountModel.ownProviderName(CurrentUser(id = 1)))
        assertEquals("OpenAI", AccountModel.ownProviderName(CurrentUser(id = 1, profileProvider = "openai")))
    }
}
