package org.loore.app

import android.app.Application
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.click
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.core.content.IntentCompat
import androidx.test.core.app.ApplicationProvider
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
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.gates.TermsScreen
import org.loore.app.feature.gates.WaitlistScreen
import org.loore.app.state.LocalSessionModels
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.Gates
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.Phase
import org.loore.core.state.RecordingHooks
import org.loore.core.state.RootScreen
import org.loore.core.state.SignOutQuestion
import org.robolectric.Shadows.shadowOf
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * What a person can do on the Terms screen without accepting (A.250; Terms
 * §13): export their data, sign out, delete their account; and what follows
 * "I Agree". The answers come from inside the client; nothing reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class TermsWaysOutTest {
    @get:Rule
    val compose = createComposeRule()

    /** Each request and what it carried. */
    private val asked: MutableList<String> = Collections.synchronizedList(mutableListOf())
    private val exported = CountDownLatch(1)
    private val readAgain = CountDownLatch(1)

    @Volatile
    private var exportStatus = 200

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val path = request.url.encodedPath
        asked += "${request.method} $path ${request.body?.let { body -> Buffer().also { body.writeTo(it) }.readUtf8() } ?: ""}".trim()
        val (status, body) = when (path) {
            "/api/export/threads" -> {
                exported.await(10, TimeUnit.SECONDS)
                exportStatus to "A walk by the river."
            }
            "/api/dashboard/" -> {
                readAgain.await(10, TimeUnit.SECONDS)
                200 to """{"user":${person(terms = true, more = OFFERED)}}"""
            }
            "/api/account/delete" -> 202 to """{"status":"confirm_email","expires_in":3600}"""
            else -> 200 to "{}"
        }
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(status).message("stand-in")
            .body(body.toResponseBody((if (path.startsWith("/api/export")) "text/plain" else "application/json").toMediaType())).build()
    }.build()

    private class Hooks(private val holds: Boolean) : RecordingHooks {
        val signedOut = mutableListOf<Int?>()
        override fun signedIn(account: Int) = Unit
        override fun signedOutByPerson(account: Int?) { signedOut += account }
        override fun signedOutBySystem(deleted: DeletedAccount?) = Unit
        override fun holdsUnsentAudio(account: Int?) = holds
    }

    private var models: SessionModels? = null

    @After
    fun close() {
        exported.countDown()
        readAgain.countDown()
        models?.close()
    }

    private fun person(terms: Boolean = false, waiting: Boolean = false, more: String = "") =
        """{"id":5,"username":"ana","email":"ana@example.test","approved":${!waiting},"terms_up_to_date":$terms,$more
           "account_deletion":{"grace_days":30,"username_reserve_days":365,"confirm_by_email":true,"link_expires_in":3600}}"""

    /**
     * Ana, whose accepted Terms are an older version. [waiting]: not approved, so the waiting page lies under the
     * Terms. [more]: further fields of the account. [behind]: what lies under the Terms, which go as in the app's
     * root screen once they are not needed.
     */
    private fun show(
        waiting: Boolean = false, hooks: RecordingHooks? = null, more: String = "",
        behind: @Composable (AppState) -> Unit = { if (waiting) WaitlistScreen(it) },
    ): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser.from(LooreJson.parseObject(person(waiting = waiting, more = more))))
            recordingHooks = hooks
        }
        assertTrue("the Terms cover the app", Gates.needsTerms(app.phase.value, app.user.value))
        val kept = SessionModels(app).also { models = it }
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalSessionModels provides kept) {
                    val phase by app.phase.collectAsState()
                    val user by app.user.collectAsState()
                    Box(Modifier.fillMaxSize()) {
                        behind(app)
                        if (Gates.needsTerms(phase, user)) TermsScreen(app, onLink = {})
                    }
                }
            }
        }
        return app
    }

    private fun waitFor(what: () -> Boolean) = compose.waitUntil(5_000) {
        shadowOf(android.os.Looper.getMainLooper()).idle()
        what()
    }

    @Test
    fun belowIAgreeStandTheWaysOut() {
        show()
        compose.onNodeWithTag("terms.agree").assertExists()
        compose.onNodeWithText(
            "Not ready to agree? You can take your writing with you, delete your account, or sign out, without agreeing.",
        ).performScrollTo()
        compose.onNodeWithTag("terms.export").performScrollTo().assertIsEnabled().assertTextEquals("Export my data")
        compose.onNodeWithTag("terms.signOut").performScrollTo().assertIsEnabled().assertTextEquals("Sign out")
        compose.onNodeWithTag("deleteAccount.open").performScrollTo().assertIsEnabled().assertTextEquals("Delete my account…")
        assertTrue("nothing is asked before a press: $asked", asked.isEmpty())
    }

    @Test
    fun theExportIsOfferedToOtherAppsAndTheTermsStay() {
        val app = show()
        compose.onNodeWithTag("terms.export").performScrollTo().performClick()
        waitFor { asked.isNotEmpty() }
        compose.onNodeWithTag("terms.export").assertTextEquals("Exporting…").assertIsNotEnabled()
        exported.countDown()
        val context = ApplicationProvider.getApplicationContext<Application>()
        var chooser: Intent? = null
        waitFor { shadowOf(context).nextStartedActivity?.also { chooser = it } != null }
        assertEquals(Intent.ACTION_CHOOSER, chooser!!.action)
        val send = IntentCompat.getParcelableExtra(chooser!!, Intent.EXTRA_INTENT, Intent::class.java)!!
        assertEquals(Intent.ACTION_SEND, send.action)
        val file = IntentCompat.getParcelableExtra(send, Intent.EXTRA_STREAM, Uri::class.java)!!
        assertTrue("$file", file.lastPathSegment!!.matches(Regex("loore-export-\\d{4}-\\d{2}-\\d{2}\\.txt")))
        assertEquals("A walk by the river.", context.contentResolver.openInputStream(file)!!.use { it.reader().readText() })
        assertEquals(listOf("GET /api/export/threads"), asked.toList())
        waitFor { compose.onAllNodes(hasText("Export my data")).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("terms.agree").assertExists()
        assertEquals(false, app.user.value?.termsUpToDate)
    }

    @Test
    fun anExportThatFailsSaysSoAndCanBeAskedAgain() {
        exportStatus = 500
        exported.countDown()
        val app = show()
        compose.onNodeWithTag("terms.export").performScrollTo().performClick()
        waitFor { app.toasts.toasts.value.isNotEmpty() }
        assertEquals(listOf("Export failed. Please try again."), app.toasts.toasts.value.map { it.message })
        waitFor { compose.onAllNodes(hasText("Export my data")).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("terms.export").assertIsEnabled()
        assertNull(shadowOf(ApplicationProvider.getApplicationContext<Application>()).nextStartedActivity)
    }

    @Test
    fun signOutGoesAtOnceWhenNoAudioWaits() {
        val hooks = Hooks(holds = false)
        val app = show(hooks = hooks)
        compose.onNodeWithTag("terms.signOut").performScrollTo().performClick()
        waitFor { app.phase.value == Phase.SignedOut }
        assertEquals(listOf<Int?>(5), hooks.signedOut)
        assertTrue("the Terms are gone with the sign-in", !Gates.needsTerms(app.phase.value, app.user.value))
    }

    /** As everywhere (#763): the sign-out would delete the audio, so it asks first. */
    @Test
    fun signOutAsksFirstWhenAudioWaitsOnThePhone() {
        val hooks = Hooks(holds = true)
        val app = show(hooks = hooks)
        compose.onNodeWithTag("terms.signOut").performScrollTo().performClick()
        compose.onNodeWithText(SignOutQuestion.SIGN_OUT.message!!).assertExists()
        compose.onNodeWithTag("signOutQuestion.cancel").performClick()
        compose.waitForIdle()
        assertTrue("Stay signed in deletes nothing", hooks.signedOut.isEmpty())
        assertEquals(Phase.SignedIn, app.phase.value)

        compose.onNodeWithTag("terms.signOut").performScrollTo().performClick()
        compose.onNodeWithTag("signOutQuestion.confirm").performClick()
        waitFor { app.phase.value == Phase.SignedOut }
        assertEquals(listOf<Int?>(5), hooks.signedOut)
    }

    @Test
    fun theAccountCanBeDeletedFromHere() {
        show()
        compose.onNodeWithTag("deleteAccount.open").performScrollTo().performClick()
        askForTheDeletion()
        compose.onNodeWithTag("deleteAccount.linkSent").performScrollTo()
        // The link of the email is taken here too: the app it is pasted into is the one signed in.
        compose.onNodeWithTag("deleteAccount.pasteLink").performScrollTo().performClick()
        compose.onNodeWithTag("confirmAccountDeletion.pasteField").assertExists()
        compose.onNodeWithTag("terms.agree").assertExists()
    }

    /** A waiting account can't export (the server refuses it); its waiting page, with a delete block of its own, lies under the Terms. */
    @Test
    fun aWaitingAccountSignsOutOrDeletesItself() {
        show(waiting = true)
        compose.onNodeWithText("Not ready to agree? You can delete your account or sign out, without agreeing.").assertExists()
        compose.onNodeWithText("take your writing with you", substring = true).assertDoesNotExist()
        compose.onNodeWithTag("terms.export").assertDoesNotExist()
        compose.onNodeWithTag("terms.signOut").assertExists()
        compose.onAllNodesWithTag("deleteAccount.open").assertCountEquals(2).onLast().performScrollTo().performClick()
        askForTheDeletion()
        compose.onAllNodesWithTag("deleteAccount.linkSent").assertCountEquals(2)
    }

    /** The card takes every touch by itself; around it the screen behind must not get any either. */
    @Test
    fun aTapBesideTheCardDoesNotReachThePageBehind() {
        var behind = 0
        show(behind = { Box(Modifier.fillMaxSize().clickable { behind++ }) })
        compose.onRoot().performTouchInput { click(Offset(LooreSpacing.sm.toPx() / 2, centerY)) }
        compose.waitForIdle()
        assertEquals(0, behind)
        compose.onNodeWithTag("terms.agree").assertExists()
    }

    /**
     * Someone without an invitation is offered the free period only once the Terms are accepted, so the user is read
     * again (`AppState.acceptTerms`), and the answer comes when this screen has gone.
     */
    @Test
    fun afterIAgreeTheFreePeriodIsOfferedAlthoughTheScreenHasGone() {
        val app = show(more = NOT_LET_IN)
        assertEquals(RootScreen.NO_SUBSCRIPTION, Gates.rootScreen(app.phase.value, app.user.value))
        compose.onNodeWithTag("terms.agree").performScrollTo().performClick()
        waitFor { "GET /api/dashboard/" in asked && compose.onAllNodesWithTag("terms").fetchSemanticsNodes().isEmpty() }
        readAgain.countDown()
        waitFor { Gates.rootScreen(app.phase.value, app.user.value) == RootScreen.FREE_PERIOD_START }
    }

    /** Types the username in the open sheet and confirms; the sheet closes once the request is taken. */
    private fun askForTheDeletion() {
        compose.onNodeWithTag("deleteAccount.confirmField").performTextInput("ana")
        compose.onNode(hasText("Email me the confirmation link") and hasClickAction()).assertIsEnabled().performScrollTo().performClick()
        waitFor { compose.onAllNodesWithTag("deleteAccount.linkSent").fetchSemanticsNodes().isNotEmpty() }
        waitFor { compose.onAllNodesWithTag("deleteAccount.sheet").fetchSemanticsNodes().isEmpty() }
        assertEquals(listOf("""POST /api/account/delete {"confirm":"ana"}"""), asked.toList())
    }

    private companion object {
        /** Payments are on, and the account has neither a subscription nor a free period. */
        const val NOT_LET_IN = """"payments_enabled":true,"subscription":{"state":"none"},"""

        /** The same account once the Terms are accepted: a free period, not started yet. */
        const val OFFERED = NOT_LET_IN + """"free_period":{"state":"not_started","days":14,"source":"signup"},"""
    }
}
