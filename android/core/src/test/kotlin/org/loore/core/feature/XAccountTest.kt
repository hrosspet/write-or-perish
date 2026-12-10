package org.loore.core.feature

import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.state.Phase
import java.util.concurrent.CopyOnWriteArrayList

/**
 * The Account page's X row (port of `FeaturePagesTests`: `testXRowStates`, the
 * Disconnect X tests of #494 and #815, the Connect X outcomes of #311 and #714).
 */
class XAccountTest : StubbedAppTest() {
    private val accountData = "GET /api/account/data"
    private val disconnect = "DELETE /api/dashboard/x"
    private val requests = CopyOnWriteArrayList<RecordedRequest>()
    private val steps = "on X, open Settings and privacy, then Security and account access, Apps and sessions, " +
        "Connected apps, choose Loore and revoke its permissions."

    private fun call(r: RecordedRequest) = "${r.method} ${r.requestUrl?.encodedPath}"
    private val seenCalls: List<String> get() = requests.map(::call)
    private val disconnectRequest: RecordedRequest? get() = requests.lastOrNull { call(it) == disconnect }

    /** Answers with [handler] and keeps each request with its headers. */
    private fun serve(handler: (String) -> MockResponse) {
        backend.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests += request
                return handler(call(request))
            }
        }
    }

    /** An email account that signs in with X; [xConnected] is the bookmarks connection as the app loaded it. */
    private fun signInWithX(xConnected: Boolean) {
        app.useForTesting(
            USER.copy(
                email = "a@example.com", twitterLogin = true, twitterHandle = "sw",
                dataDeletion = LooreJson.parseObject("""{"status":null,"x_connected":$xConnected}"""),
                accountDeletion = LooreJson.parseObject("""{"grace_days":30,"x_sign_in":true,"x_sign_in_revocable":true}"""),
            ),
        )
    }

    /** The bookmarks connection as the server has it now, and its answer to the disconnect. */
    private fun stubDisconnect(xConnected: Boolean, answer: String, accountDataStatus: Int = 200) = serve { c ->
        when (c) {
            accountData -> json(accountDataStatus, """{"status":null,"x_connected":$xConnected}""")
            disconnect -> json(200, answer)
            else -> json(404, """{"error":"unexpected"}""")
        }
    }

    private val xConnectedNow: Boolean? get() = app.user.value?.dataDeletion?.bool("x_connected")

    @Test
    fun xRowStates() {
        app.useForTesting(USER.copy(email = "a@example.com"))
        var model = AccountModel(app)
        assertNull("Connect X is offered", model.xConnectedText)
        assertFalse(model.showsDisconnectX)
        assertEquals("Lets you sign in with X as well. X will ask you to allow Loore.", model.xHelper)
        app.useForTesting(USER.copy(email = "a@example.com", twitterLogin = true, twitterHandle = "sw"))
        model = AccountModel(app)
        assertEquals("Connected as @sw", model.xConnectedText)
        assertTrue(model.showsDisconnectX)
        assertEquals("Sign in with X opens this account.", model.xHelper)
        app.useForTesting(USER.copy(twitterLogin = true, twitterHandle = "sw"))
        assertFalse("an X-only account cannot disconnect", AccountModel(app).showsDisconnectX)
    }

    @Test
    fun withoutABookmarkConnectionDisconnectXAsksNothingAndSendsNoBody() = test {
        signInWithX(xConnected = false)
        stubDisconnect(xConnected = false, answer = """{"twitter_login":false,"x_access_removed":true,"bookmark_sync":null}""")
        val model = AccountModel(app)
        model.startDisconnectX()
        assertFalse(model.state.value.disconnectXAsked)
        assertEquals(listOf(accountData, disconnect), seenCalls)
        assertEquals("the web sends no body without the yes", 0L, disconnectRequest?.bodySize)
        assertNull(disconnectRequest?.getHeader("Content-Type"))
        assertEquals(
            AccountModel.Message(AccountModel.Kind.SUCCESS, "X disconnected. You sign in with email. Loore has removed its access on X."),
            model.state.value.xMessage,
        )
        assertEquals(false, app.user.value?.twitterLogin)
        assertNull(app.user.value?.twitterHandle)
        assertFalse(model.state.value.xSaving)
    }

    /** The connection is read again at the tap: one made on Import (or the web) since the app loaded the user is asked about. */
    @Test
    fun aBookmarkConnectionIsAskedAboutAndNothingIsSentUntilTheAnswer() = test {
        signInWithX(xConnected = false)
        stubDisconnect(xConnected = true, answer = "{}")
        val model = AccountModel(app)
        model.startDisconnectX()
        assertTrue(model.state.value.disconnectXAsked)
        assertEquals("nothing is disconnected until the user answers", listOf(accountData), seenCalls)
        assertEquals(true, xConnectedNow)
        assertEquals(true, app.user.value?.twitterLogin)
        assertNull(model.state.value.xMessage)
        assertFalse("the dialog's choices are enabled", model.state.value.xSaving)
        model.dismissDisconnectX()
        assertFalse(model.state.value.disconnectXAsked)
        assertEquals(listOf(accountData), seenCalls)
    }

    @Test
    fun whenTheConnectionCannotBeReadTheUserLoadedWithTheAppDecides() = test {
        signInWithX(xConnected = true)
        stubDisconnect(xConnected = false, answer = "{}", accountDataStatus = 500)
        val model = AccountModel(app)
        model.startDisconnectX()
        assertTrue(model.state.value.disconnectXAsked)
        assertEquals(listOf(accountData), seenCalls)
    }

    @Test
    fun stoppingTheBookmarkSyncTooSendsTheFlag() = test {
        signInWithX(xConnected = true)
        stubDisconnect(
            xConnected = true,
            answer = """{"message":"X disconnected.","twitter_login":false,"twitter_handle":null,"x_access_removed":true,"bookmark_sync":"ended"}""",
        )
        val model = AccountModel(app)
        model.startDisconnectX()
        assertTrue(model.state.value.disconnectXAsked)
        val importRefreshes = app.signals.xBookmarksChanged.value
        model.disconnectX(endBookmarkSync = true)
        assertEquals(listOf(accountData, disconnect), seenCalls)
        assertEquals("the web's body, and nothing else", """{"end_bookmark_sync":true}""", disconnectRequest?.body?.readUtf8())
        assertTrue(disconnectRequest?.getHeader("Content-Type").orEmpty().startsWith("application/json"))
        assertFalse(model.state.value.disconnectXAsked)
        assertEquals(
            "X disconnected. You sign in with email. Bookmark sync has stopped; bookmarks already in Loore stay. " +
                "Loore has removed its access on X.",
            model.state.value.xMessage?.text,
        )
        assertEquals(AccountModel.Kind.SUCCESS, model.state.value.xMessage?.kind)
        assertEquals("the deletion dialogs' X note", false, xConnectedNow)
        assertEquals(false, app.user.value?.accountDeletion?.get("x_sign_in")?.jsonPrimitive?.boolean)
        assertEquals(false, app.user.value?.accountDeletion?.get("x_sign_in_revocable")?.jsonPrimitive?.boolean)
        assertEquals("Import's X Bookmarks card reads its status again", importRefreshes + 1, app.signals.xBookmarksChanged.value)
    }

    @Test
    fun keepingTheBookmarkSyncSendsNoFlag() = test {
        signInWithX(xConnected = true)
        stubDisconnect(xConnected = true, answer = """{"twitter_login":false,"x_access_removed":false,"bookmark_sync":"kept"}""")
        val model = AccountModel(app)
        model.startDisconnectX()
        model.disconnectX(endBookmarkSync = false)
        assertEquals(listOf(accountData, disconnect), seenCalls)
        assertEquals(0L, disconnectRequest?.bodySize)
        assertFalse(model.state.value.disconnectXAsked)
        assertEquals(
            "X disconnected. You sign in with email. Your X bookmarks keep syncing, so X still lists Loore " +
                "as an app with access to your account.",
            model.state.value.xMessage?.text,
        )
        assertEquals("the connection stays", true, xConnectedNow)
        assertEquals(false, app.user.value?.twitterLogin)
    }

    /** The web's `disconnectXMessage` for every answer, including a server from before #494. */
    @Test
    fun theMessageSaysWhatBecameOfTheSyncAndGivesTheStepsWhenXDidNotConfirm() {
        assertEquals(
            "X disconnected. You sign in with email. X may still list Loore as an app with access to your account. To remove it: $steps",
            AccountModel.disconnectXMessage(AccountModel.DisconnectXAnswer(xAccessRemoved = false)),
        )
        assertEquals(
            "X disconnected. You sign in with email. Bookmark sync has stopped; bookmarks already in Loore stay. " +
                "X may still list Loore as an app with access to your account. To remove it: $steps",
            AccountModel.disconnectXMessage(AccountModel.DisconnectXAnswer(xAccessRemoved = false, bookmarkSync = AccountModel.DisconnectXAnswer.BookmarkSync.ENDED)),
        )
        assertEquals(
            "kept: no steps, the sync needs the access",
            "X disconnected. You sign in with email. Your X bookmarks keep syncing, so X still lists Loore as an app with access to your account.",
            AccountModel.disconnectXMessage(AccountModel.DisconnectXAnswer(xAccessRemoved = true, bookmarkSync = AccountModel.DisconnectXAnswer.BookmarkSync.KEPT)),
        )
        val older = AccountModel.DisconnectXAnswer.from(LooreJson.parseObject("""{"message":"X disconnected.","twitter_login":false,"twitter_handle":null}"""))
        assertEquals(AccountModel.DisconnectXAnswer(xAccessRemoved = false, bookmarkSync = null), older)
        assertNull("an unknown value is none", AccountModel.DisconnectXAnswer.from(LooreJson.parseObject("""{"bookmark_sync":"later"}""")).bookmarkSync)
    }

    /** A server from before #494 says nothing about X's access: the steps are given (web parity). */
    @Test
    fun disconnectXCallsTheServerAndForgetsTheHandle() = test {
        app.useForTesting(USER.copy(email = "a@example.com", twitterLogin = true, twitterHandle = "sw"))
        serve { json(200, """{"twitter_login":false,"twitter_handle":null}""") }
        val model = AccountModel(app)
        model.startDisconnectX()
        assertEquals(listOf(accountData, disconnect), seenCalls)
        assertEquals(false, app.user.value?.twitterLogin)
        assertEquals(
            "X disconnected. You sign in with email. X may still list Loore as an app with access to your account. To remove it: $steps",
            model.state.value.xMessage?.text,
        )
    }

    @Test
    fun aFailedDisconnectClosesTheQuestionAndSaysWhy() = test {
        signInWithX(xConnected = true)
        serve { json(400, """{"error":"X is your only way to sign in. Add an email first."}""") }
        val model = AccountModel(app)
        model.disconnectX(endBookmarkSync = true)
        assertFalse(model.state.value.disconnectXAsked)
        assertEquals(AccountModel.Message(AccountModel.Kind.ERROR, "X is your only way to sign in. Add an email first."), model.state.value.xMessage)
        assertEquals(true, app.user.value?.twitterLogin)
        assertEquals(true, xConnectedNow)
        assertFalse(model.state.value.xSaving)
    }

    @Test
    fun xLoginOutcomeMessages() = test {
        app.useForTesting(USER.copy(email = "a@example.com"))
        serve { json(200, """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"timezone":"UTC"}}""") }
        val model = AccountModel(app)
        model.connectX()
        assertTrue(model.state.value.connectingX)
        model.xLoginReturned("taken")
        assertFalse(model.state.value.connectingX)
        assertTrue(model.state.value.xMessage?.text.orEmpty().contains("already signs in to another Loore account"))
        assertEquals(AccountModel.Kind.ERROR, model.state.value.xMessage?.kind)
        assertEquals("the user is read again", "GET /api/dashboard/", seenCalls.last())
        model.xLoginReturned("something-new")
        assertNull("an unknown outcome shows nothing", model.state.value.xMessage)
        model.connectX()
        model.closeConnectX()
        assertFalse("Cancel changes nothing", model.state.value.connectingX)
    }

    /** #714: Connect X can land on the web's question about a prepared account; the app says where to answer it. */
    @Test
    fun connectXLandingOnAPreparedAccount() {
        val base = "https://loore.test"
        assertEquals("prepared", AccountModel.xConnectOutcome("$base/prepared-account"))
        assertEquals("linked", AccountModel.xConnectOutcome("$base/account?x_login=linked#x"))
        assertNull(AccountModel.xConnectOutcome("$base/dashboard"))
        val message = AccountModel.X_LOGIN_MESSAGES["prepared"]
        assertEquals(
            "Loore prepared an account for that X account. To open it, use Connect X in Settings on the Loore website.",
            message?.text,
        )
        assertEquals(AccountModel.Kind.INFO, message?.kind)
        assertEquals(
            "An account was set up for that X account, but it can't be opened now. Write to info@loore.org.",
            AccountModel.X_LOGIN_MESSAGES["taken_placeholder"]?.text,
        )
        assertEquals(
            "Connect X was started many times from this network. Please wait a few minutes, then try again.",
            AccountModel.X_LOGIN_MESSAGES["wait"]?.text,
        )
        assertEquals(
            listOf("linked", "cancelled", "failed", "wait", "other_x", "taken", "taken_placeholder", "prepared"),
            AccountModel.X_LOGIN_MESSAGES.keys.toList(),
        )
    }
}

/** Sign in with X on the sign-in screen (the iPhone's `SignInView.handleXLogin`). */
class XSignInTest : StubbedAppTest() {
    private val signedInUser = """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"timezone":"UTC"}}"""

    private fun signedOut(): SignInModel {
        app.useForTesting(null)
        return SignInModel(app, scope)
    }

    @Test
    fun theWebViewOpensAndCancelChangesNothing() = test {
        val model = signedOut()
        model.startXSignIn()
        assertTrue(model.state.value.xSignInOpen)
        model.xSignInCancelled()
        assertFalse(model.state.value.xSignInOpen)
        assertNull(model.state.value.xError)
        assertTrue(calls.isEmpty())
        assertNull(backend.vault.load())
    }

    @Test
    fun theSignInPagesErrorIsShownAndNoCookieIsTaken() = test {
        val model = signedOut()
        model.startXSignIn()
        model.xSignInLanded("https://loore.org/login?error=x_cancelled&returnUrl=%2Fprofile", "session=s; remember_token=5|r")
        assertFalse(model.state.value.xSignInOpen)
        assertEquals("Sign in with X was cancelled.", model.state.value.xError)
        assertNull(backend.vault.load())
        assertFalse(app.auth.hasAuthCookies)
        model.startXSignIn()
        assertNull("a new try clears it", model.state.value.xError)
    }

    @Test
    fun withoutTheCookiesTheSignInDidNotFinish() = test {
        val model = signedOut()
        model.xSignInLanded("https://loore.org/profile", "guest_id=g")
        assertEquals("Sign in with X did not finish. Please try again.", model.state.value.xError)
        assertEquals(Phase.SignedOut, app.phase.value)
    }

    @Test
    fun theCookiesSignInAndTheAppLoadsTheUser() = test {
        val model = signedOut()
        backend.stub { json(200, signedInUser) }
        model.xSignInLanded("https://loore.org/profile", "session=s1; remember_token=5|r")
        assertTrue(eventually { app.phase.value == Phase.SignedIn })
        assertEquals(5, app.user.value?.id)
        assertEquals("GET /api/dashboard/", calls.first())
        assertEquals(listOf("remember_token", "session"), backend.vault.load()?.cookies?.map { it.name })
        assertNull(model.state.value.xError)
        assertNull("the web's /profile is not followed", app.pendingLandingPath)
    }

    @Test
    fun aDeletedAccountGetsTheRestoreQuestion() = test {
        val model = signedOut()
        model.xSignInLanded("https://loore.org/account-restore", "session=held")
        assertTrue(eventually { app.phase.value == Phase.RestoreOffer })
        assertTrue("no user load: the account is signed out", calls.isEmpty())
        assertTrue("the restore answer needs the held session", app.auth.hasAuthCookies)
    }
}
