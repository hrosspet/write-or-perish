package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.BufferedSource
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Review of PR 876 (13 December): the Account's four requests (Delete all my
 * content, Delete my account, Sign out everywhere, Background tasks) end
 * their "busy" state on every outcome: when the scope that ran them is
 * cancelled (the screen made again by a rotation) and when something other
 * than an API error goes wrong. The answers come from inside the client;
 * nothing reaches a server.
 */
class AccountRequestsTest {
    /** How the stand-in answers the request under test. */
    private enum class Mode { HOLD, BREAK }

    private var mode = Mode.HOLD
    private val arrived = CountDownLatch(1)
    private val released = CountDownLatch(1)

    /** A body whose reading fails with something other than an I/O error. */
    private object BrokenBody : ResponseBody() {
        override fun contentType(): MediaType = "application/json".toMediaType()
        override fun contentLength(): Long = -1
        override fun source(): BufferedSource = throw IllegalStateException("not an API error")
    }

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val underTest = request.method != "GET"
        if (underTest && mode == Mode.HOLD) {
            arrived.countDown()
            released.await(10, TimeUnit.SECONDS)
        }
        val builder = Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("stand-in")
            .header("Content-Type", "application/json")
        if (underTest && mode == Mode.BREAK) builder.body(BrokenBody) else builder.body("{}".toResponseBody("application/json".toMediaType()))
        builder.build()
    }.build()

    private val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
    private val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), appScope).apply {
        useForTesting(
            CurrentUser.from(
                LooreJson.parseObject(
                    """{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,
                       "data_deletion":{"status":null,"grace_days":30},"account_deletion":{"status":null}}""",
                ),
            ),
        )
    }

    @After
    fun tearDown() {
        released.countDown()
        appScope.cancel()
    }

    /** Runs [request] in a scope standing for the screen's, cancels it once the request is out, and waits for the end. */
    private fun cancelledDuring(request: suspend () -> Unit) = runBlocking {
        val screen = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val job = screen.launch { request() }
        assertTrue("the request went out", arrived.await(5, TimeUnit.SECONDS))
        screen.cancel()
        job.join()
    }

    @Test
    fun deleteAllMyContentEndsBusyWhenItsScopeIsCancelledOrSomethingElseFails() = runBlocking {
        val model = DeleteContentModel(app)
        model.setTyped("seowriter")
        cancelledDuring { model.requestDeletion() }
        assertFalse(model.state.value.busy)
        assertTrue("Delete can be pressed again", model.canConfirm)

        mode = Mode.BREAK
        assertFalse(model.requestDeletion())
        assertFalse(model.state.value.busy)
        assertEquals("Could not delete your content. Please try again.", model.state.value.error)
    }

    @Test
    fun deleteMyAccountEndsBusyWhenItsScopeIsCancelledOrSomethingElseFails() = runBlocking {
        val model = DeleteAccountModel(app)
        model.setTyped("seowriter")
        cancelledDuring { model.requestDeletion() }
        assertFalse(model.state.value.busy)

        mode = Mode.BREAK
        assertFalse(model.requestDeletion())
        assertFalse(model.state.value.busy)
        assertEquals(DeleteAccountModel.REQUEST_FAILED, model.state.value.error)
    }

    @Test
    fun signOutEverywhereEndsBusyWhenItsScopeIsCancelledOrSomethingElseFails() = runBlocking {
        val model = AccountModel(app)
        model.askSignOutEverywhere()
        cancelledDuring { model.signOutEverywhere() }
        assertFalse(model.state.value.signOutEverywhereBusy)

        mode = Mode.BREAK
        model.signOutEverywhere()
        assertFalse(model.state.value.signOutEverywhereBusy)
        assertEquals(AccountModel.SIGN_OUT_EVERYWHERE_FAILED, model.state.value.signOutEverywhereError)
        assertTrue("still signed in", app.user.value != null)
    }

    @Test
    fun backgroundTasksGivesTheChoicesBackWhenItsScopeIsCancelledOrSomethingElseFails() = runBlocking {
        val model = AccountModel(app)
        cancelledDuring { model.saveBackgroundTasks(both = true) }
        assertFalse("profile_both_providers" in model.state.value.savingFields)

        mode = Mode.BREAK
        model.saveBackgroundTasks(both = false)
        assertFalse("profile_both_providers" in model.state.value.savingFields)
        assertEquals("Couldn't save your answer. Please try again.", model.state.value.backgroundTasksError)
    }
}
