package org.loore.app

import android.net.Uri
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isHeading
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.account.AccountScreen
import org.loore.app.feature.signin.SignInScreen
import org.loore.app.feature.web.WebFlowSession
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.auth.StoredCookie
import org.loore.core.auth.WebFlow
import org.loore.core.feature.SignInModel
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadow.api.Shadow
import org.robolectric.shadows.ShadowJsResult

/**
 * The web view shell of §3.5 under Robolectric: what goes into the web
 * view's cookie store before a flow, how a flow ends, and that nothing stays
 * behind. Robolectric's web view loads nothing, so the navigations are the
 * ones a real page would ask about.
 */
@RunWith(AndroidJUnit4::class)
class WebFlowShellTest {
    private val prod = AppEnvironment.PRODUCTION
    private val cookies: CookieManager get() = CookieManager.getInstance()
    private val landings = mutableListOf<Pair<String, String?>>()
    private val left = mutableListOf<String>()

    @Before
    fun emptyStore() = cookies.removeAllCookies(null)

    @After
    fun idle() = shadowOf(Looper.getMainLooper()).idle()

    private fun start(flow: WebFlow, appCookies: List<okhttp3.Cookie> = emptyList()): Pair<WebFlowSession, WebView> {
        val session = WebFlowSession(flow, prod, appCookies = { appCookies })
        session.onLanding = { url, header -> landings += url to header }
        session.onLeave = { left += it }
        val view = session.attach(ApplicationProvider.getApplicationContext()) as WebView
        shadowOf(Looper.getMainLooper()).idle()
        return session to view
    }

    private fun WebView.navigate(url: String, mainFrame: Boolean = true): Boolean =
        webViewClient.shouldOverrideUrlLoading(this, request(url, mainFrame))

    private fun request(url: String, mainFrame: Boolean) = object : WebResourceRequest {
        override fun getUrl(): Uri = Uri.parse(url)
        override fun isForMainFrame() = mainFrame
        override fun isRedirect() = true
        override fun hasGesture() = false
        override fun getMethod() = "GET"
        override fun getRequestHeaders(): Map<String, String> = emptyMap()
    }

    private val appSignIn = listOf(
        StoredCookie("session", "app-session", "loore.org", isSecure = true).toCookie(sessionOnly = true),
        StoredCookie("remember_token", "5|app", "loore.org", isSecure = true).toCookie(sessionOnly = true),
    )

    @Test
    fun signInWithXStartsWithoutAnyCookieAndHandsOverTheBackendsSignIn() {
        cookies.setCookie("https://loore.org", "session=left-from-before")
        val (session, view) = start(WebFlow.xSignIn(prod))
        assertNull("fresh cookies: nothing of an earlier flow", cookies.getCookie("https://loore.org"))
        assertEquals("https://loore.org/auth/login?next=/profile", shadowOf(view).lastLoadedUrl)

        assertFalse(view.navigate("https://api.twitter.com/oauth/authenticate?oauth_token=t"))
        assertFalse(view.navigate("https://loore.org/auth/twitter/authorized?oauth_token=t&oauth_verifier=v"))
        // The backend signs the web view in on its way to the frontend.
        cookies.setCookie("https://loore.org", "session=s1")
        cookies.setCookie("https://loore.org", "remember_token=5|r")
        assertTrue("the landing is not loaded", view.navigate("https://loore.org/profile"))

        val (url, header) = landings.single()
        assertEquals("https://loore.org/profile", url)
        assertTrue(header.orEmpty().contains("session=s1"))
        assertTrue(header.orEmpty().contains("remember_token=5|r"))
        assertTrue(session.ended)
        assertNull("nothing stays in the web view", cookies.getCookie("https://loore.org"))
        assertTrue("after the end nothing loads", view.navigate("https://loore.org/other"))
        assertEquals(1, landings.size)
    }

    /**
     * Found on an iPhone (PR 881): the store may show the sign-in cookies a
     * moment after the landing; it is read until `remember_token` is there.
     */
    @Test
    fun theLandingWaitsForTheRememberCookieForUpToThreeSeconds() {
        val (_, view) = start(WebFlow.xSignIn(prod))
        cookies.setCookie("https://loore.org", "session=s1")
        assertTrue(view.navigate("https://loore.org/profile"))
        assertTrue("not handed over without the remember cookie", landings.isEmpty())
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(600))
        assertTrue(landings.isEmpty())
        cookies.setCookie("https://loore.org", "remember_token=5|r")
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(200))
        val (_, header) = landings.single()
        assertTrue(header.orEmpty().contains("remember_token=5|r"))
    }

    @Test
    fun withoutTheRememberCookieTheLandingIsHandedOverAfterThreeSeconds() {
        val (_, view) = start(WebFlow.xSignIn(prod))
        cookies.setCookie("https://loore.org", "session=s1")
        assertTrue(view.navigate("https://loore.org/"))
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(2_700))
        assertTrue("still reading", landings.isEmpty())
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(400))
        // Handed over without it: the sign-in model then says it did not finish.
        assertFalse(landings.single().second.orEmpty().contains("remember_token"))
    }

    /** Found on an iPhone (PR 881): a link that asks for a new window opens in the browser; the page stays; nothing is said. */
    @Test
    fun aLinkThatAsksForANewWindowOpensInTheBrowserAndThePageStays() {
        val (session, view) = start(WebFlow.xSignIn(prod))
        val shown = shadowOf(view).lastLoadedUrl
        val chrome = view.webChromeClient!!
        val handler = android.os.Handler(Looper.getMainLooper())
        val message = android.os.Message.obtain(handler).apply { obj = view.WebViewTransport() }
        assertTrue(chrome.onCreateWindow(view, false, true, message))
        val probe = (message.obj as WebView.WebViewTransport).webView!!
        val probeClient = shadowOf(probe).webViewClient
        probeClient.onPageStarted(probe, "about:blank", null)
        assertTrue("about:blank is not the address", left.isEmpty())
        assertTrue(probeClient.shouldOverrideUrlLoading(probe, request("https://help.x.com/en/rules-and-policies", mainFrame = true)))
        assertEquals(listOf("https://help.x.com/en/rules-and-policies"), left)
        assertFalse("no notice for a tapped link", session.leftToBrowser.value)
        assertEquals("the sign-in page stays", shown, shadowOf(view).lastLoadedUrl)
        assertFalse(session.ended)
        // A window a script opens without a tap is refused.
        val untapped = android.os.Message.obtain(handler).apply { obj = view.WebViewTransport() }
        assertFalse(chrome.onCreateWindow(view, false, false, untapped))
        session.close()
    }

    @Test
    fun theNoticeShowsForAStepOfTheFlowAndGoesWhenTheNextPageStarts() {
        val (session, view) = start(WebFlow.xSignIn(prod))
        assertTrue(view.navigate("https://appleid.apple.com/auth/authorize"))
        assertTrue(session.leftToBrowser.value)
        shadowOf(view).webViewClient.onPageStarted(view, "https://x.com/i/flow/login", null)
        assertFalse("the flow goes on in the sheet", session.leftToBrowser.value)
        session.close()
    }

    /** A step of an X flow that leaves for the browser: the sheet says so; an X page stays. */
    @Test
    fun aStepThatOpensInTheBrowserIsSaidInTheSheet() {
        val (session, view) = start(WebFlow.xSignIn(prod))
        assertFalse(view.navigate("https://help.x.com/en/forms"))
        assertFalse("an X page stays in the view", session.leftToBrowser.value)
        assertTrue(view.navigate("https://appleid.apple.com/auth/authorize"))
        assertEquals(listOf("https://appleid.apple.com/auth/authorize"), left)
        assertTrue(session.leftToBrowser.value)
        assertEquals(
            "This step opened in your browser. Come back and try again, or sign in by email link.",
            WebFlow.xSignIn(prod).leftMessage,
        )
        assertEquals("This step opened in your browser. Come back and try again.", WebFlow.xConnect(prod).leftMessage)
        session.close()
    }

    /** Review 4, finding 6: an open flow leaves a marker; a launch that finds it empties the store. */
    @Test
    fun aFlowCutByTheProcessEndingIsClearedAtTheNextLaunch() {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val marker = java.io.File(context.noBackupFilesDir, "web-flow-open")
        val (session, _) = start(WebFlow.xConnect(prod), appSignIn)
        assertTrue("the flow is open", marker.exists())
        assertTrue(cookies.getCookie("https://loore.org").orEmpty().contains("session=app-session"))
        // The process ends here (no close): the next launch finds the marker.
        org.loore.app.feature.web.WebViewData.clearIfFlowWasCut(context)
        shadowOf(Looper.getMainLooper()).idle()
        assertNull(cookies.getCookie("https://loore.org"))
        assertFalse(marker.exists())
        // Without a marker a launch leaves the store alone.
        cookies.setCookie("https://loore.org", "other=1")
        org.loore.app.feature.web.WebViewData.clearIfFlowWasCut(context)
        assertTrue(cookies.getCookie("https://loore.org").orEmpty().contains("other=1"))
        session.close()
        shadowOf(Looper.getMainLooper()).idle()
        assertFalse("a flow's end removes the marker with the store", marker.exists())
    }

    @Test
    fun connectXCarriesTheAppsSignInAndEndsOnTheAccountPage() {
        val (session, view) = start(WebFlow.xConnect(prod), appSignIn)
        val seeded = cookies.getCookie("https://loore.org").orEmpty()
        assertTrue(seeded.contains("session=app-session"))
        assertTrue(seeded.contains("remember_token=5|app"))
        assertEquals("https://loore.org/auth/x/connect", shadowOf(view).lastLoadedUrl)

        assertFalse(view.navigate("https://x.com/i/flow/login"))
        assertFalse("a frame is left alone", view.navigate("https://loore.org/account", mainFrame = false))
        // Another site opens in the browser; the flow goes on.
        assertTrue(view.navigate("https://example.com/terms"))
        assertEquals(listOf("https://example.com/terms"), left)
        assertFalse(session.ended)
        assertTrue(view.navigate("https://loore.org/account?x_login=linked#x"))
        assertEquals(listOf("https://loore.org/account?x_login=linked#x" to null), landings)
        assertTrue(session.ended)
        assertNull(cookies.getCookie("https://loore.org"))
    }

    /**
     * Found on Peter's iPhone (2026-12-11): after Disconnect X, Connect X in the
     * same run showed X's login again, because each sheet made a new store. On
     * Android every flow uses the one process-wide store, emptied before each
     * attempt: the second Connect X (and the second bookmarks connect) starts
     * with the app's sign-in for the backend and nothing of the first attempt's
     * X login, whether the first one landed or was cancelled.
     */
    @Test
    fun connectXAndTheBookmarksConnectTwiceInOneRunStartCleanEachTime() {
        val flows = listOf(
            { WebFlow.xConnect(prod) } to "https://loore.org/account?x_login=linked#x",
            { WebFlow.xBookmarksConnect(prod) } to "https://loore.org/import?x_connect=ok",
        )
        for ((make, landing) in flows) {
            landings.clear()
            // First attempt: X signs the web view in on its own hosts, then the flow lands.
            val (first, firstView) = start(make(), appSignIn)
            cookies.setCookie("https://x.com", "auth_token=first-account")
            cookies.setCookie("https://api.x.com", "twid=u%3D1")
            cookies.setCookie("https://loore.org", "session=changed-by-the-flow")
            assertTrue(firstView.navigate(landing))
            assertEquals(landing, landings.single().first)
            assertTrue(first.ended)
            assertNull("nothing stays after the landing", cookies.getCookie("https://x.com"))

            // Second attempt in the same run (after Disconnect X): a new web view, the same store, emptied first.
            cookies.setCookie("https://x.com", "auth_token=left-somehow")
            val (second, secondView) = start(make(), appSignIn)
            assertTrue("a new web view", secondView !== firstView)
            assertNull("nothing of the first X login", cookies.getCookie("https://x.com"))
            assertNull(cookies.getCookie("https://api.x.com"))
            val seeded = cookies.getCookie("https://loore.org").orEmpty()
            assertTrue("the app's sign-in carried in", seeded.contains("session=app-session"))
            assertFalse(seeded.contains("changed-by-the-flow"))
            assertEquals(make().startUrl, shadowOf(secondView).lastLoadedUrl)

            // Cancelled mid-flow with X's cookies in the store: the next attempt starts clean too.
            cookies.setCookie("https://x.com", "auth_token=second-account")
            second.close()
            shadowOf(Looper.getMainLooper()).idle()
            assertNull(cookies.getCookie("https://x.com"))
            val (third, _) = start(make(), appSignIn)
            assertNull(cookies.getCookie("https://x.com"))
            assertTrue(cookies.getCookie("https://loore.org").orEmpty().contains("remember_token=5|app"))
            third.close()
            shadowOf(Looper.getMainLooper()).idle()
        }
    }

    @Test
    fun theSignedInPageStaysOnLooreSendsOtherSitesOutAndIsClosedByDone() {
        val (session, view) = start(WebFlow.sessionPage("https://loore.org/admin", "Admin"), appSignIn)
        assertEquals("https://loore.org/admin", shadowOf(view).lastLoadedUrl)
        assertFalse(view.navigate("https://loore.org/profile"))
        assertTrue(view.navigate("https://example.com/a"))
        assertEquals(listOf("https://example.com/a"), left)
        assertTrue("an app's scheme never loads", view.navigate("intent://example#Intent;end"))
        assertTrue(landings.isEmpty())
        assertFalse(session.ended)
        session.close()
        assertTrue(session.ended)
        assertNull(cookies.getCookie("https://loore.org"))
    }

    /** Only the backend's host gets the app's sign-in, even for a cookie the server set for a domain. */
    @Test
    fun theAppsSignInGoesToTheBackendsHostOnly() {
        val domainCookie = StoredCookie("session", "app-session", "loore.org", isSecure = true, hostOnly = false).toCookie(sessionOnly = true)
        val (session, _) = start(WebFlow.xConnect(prod), listOf(domainCookie))
        assertEquals("session=app-session", cookies.getCookie("https://loore.org"))
        assertNull(cookies.getCookie("https://staging.loore.org"))
        assertNull(cookies.getCookie("https://x.com"))
        assertNull(cookies.getCookie("https://api.twitter.com"))
        session.close()
    }

    /** As on the iPhone: a page's dialogs show nothing and confirm() answers false; leaving a page goes ahead. */
    @Test
    fun aPagesDialogsShowNothingAndConfirmAnswersFalse() {
        val (session, view) = start(WebFlow.sessionPage("https://loore.org/admin", "Admin"), appSignIn)
        val chrome = view.webChromeClient!!
        // Handled (true): the web view shows no dialog of its own. Cancelled: confirm() answers false.
        val confirm = jsResult()
        assertTrue(chrome.onJsConfirm(view, "https://loore.org/admin", "Delete?", confirm.first))
        assertTrue(Shadow.extract<ShadowJsResult>(confirm.first).wasCancelled())
        val alert = jsResult()
        assertTrue(chrome.onJsAlert(view, "https://loore.org/admin", "Done", alert.first))
        assertTrue(Shadow.extract<ShadowJsResult>(alert.first).wasCancelled())
        val unload = jsResult()
        assertTrue(chrome.onJsBeforeUnload(view, "https://loore.org/admin", "Leave?", unload.first))
        assertFalse(Shadow.extract<ShadowJsResult>(unload.first).wasCancelled())
        assertEquals("leaving the page goes ahead", true, unload.second())
        session.close()
    }

    /** A `JsResult` (its constructor is the system's) and what the page was answered. */
    private fun jsResult(): Pair<android.webkit.JsResult, () -> Boolean?> {
        val receiverType = Class.forName("android.webkit.JsResult\$ResultReceiver")
        var answer: Boolean? = null
        val receiver = java.lang.reflect.Proxy.newProxyInstance(receiverType.classLoader, arrayOf(receiverType)) { _, method, args ->
            if (method.name == "onJsResultComplete") answer = args[0].javaClass.getMethod("getResult").invoke(args[0]) as Boolean
            null
        }
        val result = android.webkit.JsResult::class.java.getConstructor(receiverType).newInstance(receiver)
        return result to { answer }
    }

    @Test
    fun aRotationReattachesTheSameWebView() {
        val (session, view) = start(WebFlow.xBookmarksConnect(prod), appSignIn)
        val again = session.attach(ApplicationProvider.getApplicationContext())
        assertTrue("the page is not started again", again === view)
        session.close()
    }

    @Test
    fun theSignInScreensXButtonOpensTheWebViewAndCancelClosesIt() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(prod, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), prod)), InMemoryPrefs(), scope)
        val model = SignInModel(app, scope)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { SignInScreen(model, openRoute = {}) } }
        compose.onNodeWithText("Sign in with X").assertIsDisplayed()
        // The new-account note is in the card "Trouble signing in?" opens (2026-12-15; ScreensTest opens it).
        compose.onNodeWithText("Trouble signing in?").assertIsDisplayed()
        compose.onNodeWithText(
            "Sign in with X makes a new account unless your X is already connected to one. To add X to an email " +
                "account, sign in with email, then use Connect X under Account.",
        ).assertDoesNotExist()
        compose.onNodeWithTag("signin.x").performClick()
        assertTrue(model.state.value.xSignInOpen)
        compose.onNodeWithTag("webflow").assertIsDisplayed()
        compose.onNodeWithTag("webflow.close").assertIsDisplayed().performClick()
        assertFalse(model.state.value.xSignInOpen)

        model.xSignInLanded("https://loore.org/login?error=x_failed", null)
        compose.onNodeWithText("Sign in with X did not finish. Please try again.").assertIsDisplayed()
    }

    @Test
    fun theAccountsXRowConnectsAndAsksBeforeDisconnectingAnAccountWithBookmarkSync() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // A closed port: the bookmarks connection cannot be read again, so the loaded user decides.
        val api = ApiClient(prod, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), prod)), InMemoryPrefs(), scope)
        val emailOnly = CurrentUser(id = 5, username = "seowriter", approved = true, termsUpToDate = true, email = "a@example.com")
        app.useForTesting(emailOnly)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { AccountScreen(app, onSwitchEnvironment = null) } }
        compose.onNodeWithTag("account.connectX").performScrollTo().performClick()
        compose.onNodeWithTag("webflow").assertExists()
        compose.onNode(hasText("Connect X") and isHeading()).assertExists()
        compose.onNodeWithTag("webflow.close").performClick()
        compose.onNodeWithTag("webflow").assertDoesNotExist()

        app.useForTesting(
            emailOnly.copy(
                twitterLogin = true, twitterHandle = "sw",
                dataDeletion = LooreJson.parseObject("""{"status":null,"x_connected":true}"""),
            ),
        )
        compose.onNodeWithText("Connected as @sw").assertExists()
        compose.onNodeWithTag("account.connectX").assertDoesNotExist()
        compose.onNodeWithTag("account.disconnectX").performScrollTo().performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("disconnectX").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("Disconnect X and stop bookmark sync").assertExists()
        compose.onNodeWithText("Disconnect X, keep bookmark sync").assertExists()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("disconnectX").assertDoesNotExist()
        assertEquals("nothing was disconnected", true, app.user.value?.twitterLogin)
    }

    @get:Rule
    val compose = createComposeRule()
}
