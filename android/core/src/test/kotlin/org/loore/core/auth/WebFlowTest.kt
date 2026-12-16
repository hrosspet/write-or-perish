package org.loore.core.auth

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.state.AppEnvironment
import java.time.Duration
import java.time.Instant

/** Port of `AuthTests.testWebLoginLanding`, `SignInDestinationTests` and `AccountDeletionTests` for the X sign-in's routing. */
class WebLoginRoutingTest {
    private val prod = AppEnvironment.PRODUCTION
    private val local = AppEnvironment.LOCAL

    @Test
    fun aLandingIsAFrontendPageOutsideAuthAndApi() {
        assertFalse(WebLoginRouting.isFrontendLanding("https://loore.org/auth/login?next=/profile", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("https://loore.org/auth/twitter/authorized?oauth_token=x", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("https://api.twitter.com/oauth/authenticate?oauth_token=x", prod))
        assertTrue(WebLoginRouting.isFrontendLanding("https://loore.org/profile", prod))
        assertTrue(WebLoginRouting.isFrontendLanding("https://loore.org/login?error=x_try_again", prod))
        assertEquals("x_try_again", WebLoginRouting.loginErrorCode("https://loore.org/login?error=x_try_again"))
        assertNull(WebLoginRouting.loginErrorCode("https://loore.org/profile"))
    }

    @Test
    fun theLocalFrontendIsItsOwnPortOnTheBackendsHost() {
        // The emulator's way to the Mac: backend :5010, frontend :3001 on 10.0.2.2.
        assertFalse(WebLoginRouting.isFrontendLanding("http://10.0.2.2:5010/profile", local))
        assertTrue(WebLoginRouting.isFrontendLanding("http://10.0.2.2:3001/profile", local))
        assertFalse(WebLoginRouting.isFrontendLanding("http://10.0.2.2:3001/auth/twitter/authorized?oauth_token=x", local))
        assertFalse(WebLoginRouting.isFrontendLanding("http://10.0.2.2:3001/api/external/twitter/callback?code=c", local))
        assertFalse("another host is not the frontend", WebLoginRouting.isFrontendLanding("http://localhost:3001/profile", local))
    }

    @Test
    fun portsSchemesAndLookalikeHostsAreCompared() {
        assertTrue(WebLoginRouting.isFrontendLanding("https://loore.org:443/account?x_login=linked#x", prod))
        assertTrue(WebLoginRouting.isFrontendLanding("https://LOORE.org/profile", prod))
        assertTrue(WebLoginRouting.isFrontendLanding("https://loore.org/authors", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("https://loore.org/auth", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("http://loore.org/profile", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("https://loore.org:8443/profile", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("https://loore.org.example.com/profile", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("https://staging.loore.org/profile", prod))
        assertFalse(WebLoginRouting.isFrontendLanding("about:blank", prod))
    }

    @Test
    fun backFromXWithoutASignInMatchesTheWeb() {
        assertEquals("Sign in with X was cancelled.", MagicLink.message("x_cancelled"))
        assertEquals("Sign in with X did not finish. Please try again.", MagicLink.message("x_failed"))
        assertEquals(
            "Sign in with X was started many times from this network. Please wait a few minutes, then try again.",
            MagicLink.message("x_wait"),
        )
        // The in-app X sign-in reads the code off the sign-in page it lands on.
        val cancelled = "https://loore.org/login?error=x_cancelled&returnUrl=%2Fprofile"
        assertTrue(WebLoginRouting.isFrontendLanding(cancelled, prod))
        assertEquals("x_cancelled", WebLoginRouting.loginErrorCode(cancelled))
    }

    @Test
    fun aDeletedAccountLandsOnTheRestoreQuestion() {
        assertEquals("/account-restore", WebLoginRouting.appLanding("https://loore.org/account-restore"))
        assertNull("a plain X sign-in stays on Home", WebLoginRouting.appLanding("https://loore.org/profile"))
        assertNull(WebLoginRouting.appLanding("https://loore.org/dashboard"))
    }

    @Test
    fun theSignInStartsAtTheBackendsLoginWithProfileAsNext() {
        assertEquals("https://loore.org/auth/login?next=/profile", WebLoginRouting.startUrl(prod))
        assertEquals("https://staging.loore.org/auth/login?next=/profile", WebLoginRouting.startUrl(AppEnvironment.STAGING))
    }

    @Test
    fun theWebViewsCookieHeaderGivesTheSignInCookiesOnly() {
        val cookies = WebLoginRouting.authCookies("guest_id=v1%3A1; session=.eJw-abc_DEF; remember_token=5|f00d==; theme=dark", "loore.org", secure = true)
        assertEquals(listOf("session", "remember_token"), cookies.map { it.name })
        assertEquals(".eJw-abc_DEF", cookies[0].value)
        assertEquals("a value keeps its own =", "5|f00d==", cookies[1].value)
        assertTrue(cookies.all { it.domain == "loore.org" && it.hostOnly && it.secure && it.httpOnly && !it.persistent && it.path == "/" })
        val local = WebLoginRouting.authCookies("session=s", "10.0.2.2", secure = false)
        assertEquals("10.0.2.2", local.single().domain)
        assertFalse(local.single().secure)
        assertTrue(WebLoginRouting.authCookies(null, "loore.org", true).isEmpty())
        assertTrue(WebLoginRouting.authCookies("", "loore.org", true).isEmpty())
        assertTrue(WebLoginRouting.authCookies("session=", "loore.org", true).isEmpty())
        assertTrue(WebLoginRouting.authCookies("other=1", "loore.org", true).isEmpty())
    }

    @Test
    fun theAppsCookiesGoIntoTheWebViewWithoutAnExpiry() {
        val jar = listOf(
            StoredCookie("session", "s1", "loore.org", isSecure = true).toCookie(sessionOnly = true),
            StoredCookie("remember_token", "5|abc", "loore.org", expires = Instant.now().plus(Duration.ofDays(30)), isSecure = true).toCookie(),
            StoredCookie("session", "s2", "10.0.2.2", isSecure = false, hostOnly = false).toCookie(),
        )
        assertEquals(
            listOf(
                "session=s1; Path=/; Secure; HttpOnly; SameSite=Lax",
                "remember_token=5|abc; Path=/; Secure; HttpOnly; SameSite=Lax",
                // Host-only for the backend's host, even when the server named a domain.
                "session=s2; Path=/; HttpOnly; SameSite=Lax",
            ),
            WebLoginRouting.cookieStrings(jar),
        )
    }
}

/** Port of `SessionWebViewTests`: the signed-in page stays on Loore's own host; a link to another site goes to the browser. */
class SessionWebViewTest {
    private val hosts = AppEnvironment.PRODUCTION.sessionHosts

    private fun leaves(url: String, inFrame: Boolean = false) = SessionWebView.leaves(url, inFrame, hosts)

    private fun leavesWithFlows(url: String) = SessionWebView.leaves(url, inFrame = false, hosts = hosts, flowHosts = SessionWebFlowHosts.ALL)

    @Test
    fun theSessionHostsAreTheEnvironmentsOwn() {
        assertEquals(setOf("loore.org"), AppEnvironment.PRODUCTION.sessionHosts)
        assertEquals(setOf("staging.loore.org"), AppEnvironment.STAGING.sessionHosts)
    }

    @Test
    fun looresOwnPagesStayInTheView() {
        assertFalse(leaves("https://loore.org/admin"))
        assertFalse(leaves("https://loore.org/account?tab=1#top"))
        assertFalse(leaves("https://LOORE.org/admin"))
    }

    @Test
    fun anotherSiteLeavesTheView() {
        assertTrue(leaves("https://example.com/"))
        assertTrue(leaves("http://example.com/page"))
        assertTrue("another environment's host", leaves("https://staging.loore.org/admin"))
        assertTrue(leaves("https://loore.org.example.com/admin"))
        assertTrue(leaves("https://example.com/?next=loore.org"))
        assertTrue(leaves("https://loore.org@example.com/"))
    }

    @Test
    fun theFlowHostsAreTheFourNamedOnes() {
        assertEquals(setOf("checkout.stripe.com", "billing.stripe.com", "twitter.com", "x.com"), SessionWebFlowHosts.ALL)
        assertEquals(setOf("api.twitter.com", "api.x.com", "twitter.com", "x.com"), SessionWebFlowHosts.X_OAUTH)
    }

    @Test
    fun subscribingAndManagingTheSubscriptionStayInTheView() {
        assertFalse(leavesWithFlows("https://checkout.stripe.com/c/pay/cs_test_a1"))
        assertFalse(leavesWithFlows("https://billing.stripe.com/p/session/test_1"))
        // And back.
        assertFalse(leavesWithFlows("https://loore.org/account?subscription=success"))
    }

    @Test
    fun connectingXStaysInTheView() {
        assertFalse(leavesWithFlows("https://twitter.com/i/oauth2/authorize?client_id=a&state=b"))
        assertFalse(leavesWithFlows("https://x.com/i/oauth2/authorize?client_id=a&state=b"))
        assertFalse(leavesWithFlows("https://X.com/i/flow/login"))
        assertFalse(leavesWithFlows("https://loore.org/api/external/twitter/callback?code=c&state=b"))
    }

    @Test
    fun onlyThoseExactHostsOverHttpsStay() {
        assertTrue("not https", leavesWithFlows("http://checkout.stripe.com/c/pay/cs_test_a1"))
        assertTrue("not https", leavesWithFlows("http://x.com/i/oauth2/authorize"))
        assertTrue(leavesWithFlows("https://stripe.com/"))
        assertTrue(leavesWithFlows("https://dashboard.stripe.com/"))
        assertTrue(leavesWithFlows("https://pay.checkout.stripe.com/"))
        assertTrue(leavesWithFlows("https://checkout.stripe.com.example.com/"))
        assertTrue(leavesWithFlows("https://www.x.com/"))
        assertTrue(leavesWithFlows("https://mobile.twitter.com/"))
        assertTrue(leavesWithFlows("https://notx.com/"))
        assertTrue(leavesWithFlows("https://example.com/"))
        // Without the flow hosts, as before.
        assertTrue(leaves("https://checkout.stripe.com/c/pay/cs_test_a1"))
        assertTrue(leaves("https://x.com/i/oauth2/authorize"))
    }

    @Test
    fun framesInsideAPageAndOtherSchemesAreLeftAlone() {
        assertFalse(leaves("https://www.youtube-nocookie.com/embed/abc", inFrame = true))
        assertFalse(leaves("about:blank"))
        assertFalse(leaves("blob:https://loore.org/1234"))
    }
}

/** What the web view shell does with each navigation (design §3.5). */
class WebFlowTest {
    private val prod = AppEnvironment.PRODUCTION
    private val signIn = WebFlow.xSignIn(prod)
    private val connect = WebFlow.xConnect(prod)
    private val bookmarks = WebFlow.xBookmarksConnect(prod)
    private val admin = WebFlow.sessionPage("https://loore.org/admin", "Admin")

    private fun WebFlow.next(url: String, isMainFrame: Boolean = true, environment: AppEnvironment = prod) =
        decide(url, isMainFrame, environment)

    @Test
    fun theFlowsStartWhereTheDesignSays() {
        assertEquals("https://loore.org/auth/login?next=/profile", signIn.startUrl)
        assertEquals("Sign in with X", signIn.title)
        assertEquals("https://loore.org/auth/x/connect", connect.startUrl)
        assertEquals("Connect X", connect.title)
        assertEquals("https://loore.org/api/external/twitter/connect", bookmarks.startUrl)
        assertEquals("Connect X", bookmarks.title)
        assertEquals("Admin", admin.title)
        assertFalse("fresh cookies", signIn.carriesSignIn)
        assertTrue(connect.carriesSignIn && bookmarks.carriesSignIn && admin.carriesSignIn)
        assertEquals(listOf("Cancel", "Cancel", "Cancel", "Done"), listOf(signIn, connect, bookmarks, admin).map { it.closeTitle })
        assertFalse(admin.endsOnLanding)
    }

    @Test
    fun aFlowRunsThroughTheBackendAndXAndEndsOnItsFirstFrontendPage() {
        for (flow in listOf(signIn, connect, bookmarks)) {
            assertEquals(WebFlow.Navigation.Allow, flow.next("https://loore.org/auth/twitter"))
            assertEquals(WebFlow.Navigation.Allow, flow.next("https://api.twitter.com/oauth/authenticate?oauth_token=t"))
            assertEquals(WebFlow.Navigation.Allow, flow.next("https://x.com/i/flow/login"))
            assertEquals(WebFlow.Navigation.Allow, flow.next("https://loore.org/auth/twitter/authorized?oauth_token=t&oauth_verifier=v"))
            assertEquals(WebFlow.Navigation.Allow, flow.next("https://loore.org/api/external/twitter/callback?code=c&state=s"))
            assertEquals(WebFlow.Navigation.Finish("https://loore.org/profile"), flow.next("https://loore.org/profile"))
        }
        assertEquals(
            WebFlow.Navigation.Finish("https://loore.org/account?x_login=linked#x"),
            connect.next("https://loore.org/account?x_login=linked#x"),
        )
        assertEquals(WebFlow.Navigation.Finish("https://loore.org/import?x_connect=ok"), bookmarks.next("https://loore.org/import?x_connect=ok"))
    }

    /**
     * Review of e87bbb2b: the web view shows no address, so a flow never
     * shows another site's page. Widened later to any https page of x.com,
     * twitter.com and their subdomains (X's steps cannot be tried here); not t.co.
     */
    @Test
    fun theXFlowsStayOnLooreAndXsSitesAndSendEverythingElseToTheBrowser() {
        for (flow in listOf(signIn, connect, bookmarks)) {
            for (url in listOf(
                "https://api.twitter.com/oauth/authorize?oauth_token=t",
                "https://api.x.com/oauth/authorize?oauth_token=t",
                "https://twitter.com/i/oauth2/authorize?client_id=a&state=b",
                "https://x.com/i/oauth2/authorize?client_id=a&state=b",
                "https://X.com/i/flow/login",
                "https://loore.org/auth/twitter",
                // Any subdomain of x.com or twitter.com (the coordinator's rule after the iPhone review).
                "https://help.x.com/en/rules-and-policies",
                "https://mobile.twitter.com/login",
                "https://www.x.com/",
                "https://www.twitter.com/i/flow/login",
                "https://x.com./i/flow/login",
            )) {
                assertEquals(url, WebFlow.Navigation.Allow, flow.next(url))
            }
            for (url in listOf(
                "https://example.com/",
                "https://t.co/abc",
                "https://x.co/",
                "https://twitter.co/",
                "https://mytwitter.com/",
                "https://x.com.example.com/i/flow/login",
                "https://twitter.com.example.com/",
                "https://notx.com/",
                "https://appleid.apple.com/auth/authorize",
                "https://accounts.google.com/o/oauth2/v2/auth",
                "http://x.com/i/flow/login",
                "http://api.twitter.com/oauth/authorize",
                "https://loore.org@example.com/profile",
                "https://example.com/?next=https://loore.org/profile",
                "https://staging.loore.org/profile",
                "https://checkout.stripe.com/c/pay/cs_test_a1",
            )) {
                assertEquals(url, WebFlow.Navigation.Leave(url), flow.next(url))
            }
        }
        // Locally the backend and the frontend are the emulator's way to the Mac.
        val local = AppEnvironment.LOCAL
        val localSignIn = WebFlow.xSignIn(local)
        assertEquals(WebFlow.Navigation.Allow, localSignIn.next("http://10.0.2.2:5010/auth/twitter", environment = local))
        assertEquals(WebFlow.Navigation.Allow, localSignIn.next("http://10.0.2.2:3001/auth/twitter/authorized?oauth_token=t", environment = local))
        assertEquals(WebFlow.Navigation.Finish("http://10.0.2.2:3001/profile"), localSignIn.next("http://10.0.2.2:3001/profile", environment = local))
        assertEquals(
            "the backend's FRONTEND_URL when it is not the app's",
            WebFlow.Navigation.Leave("http://localhost:3001/profile"),
            localSignIn.next("http://localhost:3001/profile", environment = local),
        )
    }

    @Test
    fun framesAreLeftAloneAndAppSchemesNeverLoad() {
        assertEquals(WebFlow.Navigation.Allow, signIn.next("https://loore.org/profile", isMainFrame = false))
        assertEquals(WebFlow.Navigation.Allow, signIn.next("about:blank"))
        assertEquals(WebFlow.Navigation.Allow, admin.next("blob:https://loore.org/1234"))
        assertEquals(WebFlow.Navigation.Block, signIn.next("twitter://login"))
        assertEquals(WebFlow.Navigation.Block, signIn.next("intent://x.com/#Intent;scheme=https;end"))
        assertEquals(WebFlow.Navigation.Block, admin.next("mailto:someone@example.com"))
        assertEquals(WebFlow.Navigation.Block, admin.next("file:///data/data/org.loore.app/files/x"))
    }

    @Test
    fun theSignedInPageStaysOnLooreAndSendsOtherSitesToTheBrowser() {
        assertEquals(WebFlow.Navigation.Allow, admin.next("https://loore.org/admin?tab=users"))
        assertEquals("a page is not a flow: it never finishes", WebFlow.Navigation.Allow, admin.next("https://loore.org/profile"))
        assertEquals(WebFlow.Navigation.Allow, admin.next("https://checkout.stripe.com/c/pay/cs_test_a1"))
        assertEquals(WebFlow.Navigation.Leave("https://example.com/a"), admin.next("https://example.com/a"))
        assertEquals(WebFlow.Navigation.Allow, admin.next("https://example.com/embed", isMainFrame = false))
    }
}

/** Sign in with X's cookies taken from the web view into the app's sign-in (§3.5). */
class WebLoginCookiesTest {
    private val backend = TestBackend()

    @After
    fun close() = backend.close()

    @Test
    fun theWebViewsSignInCookiesBecomeTheAppsSignInForThirtyDays() {
        val before = Instant.now()
        backend.auth.adoptWebLoginCookieHeader("guest_id=g; session=s1; remember_token=5|abc")
        assertEquals(setOf("session", "remember_token"), backend.auth.api.backendCookies().map { it.name }.toSet())
        assertTrue(backend.auth.hasAuthCookies)
        val record = backend.vault.load()!!
        assertEquals(listOf("remember_token", "session"), record.cookies.map { it.name })
        assertFalse("no expiry from the web view", record.cookies.any { it.expires != null })
        assertFalse(record.signedInAt.isBefore(before))
        assertEquals(record.signedInAt.plus(CookieVault.FALLBACK_LIFETIME), record.expiresAt)
        // And they are sent back to the backend.
        assertEquals("s1", backend.client.backendCookies().first { it.name == "session" }.value)
    }

    /**
     * Found on an iPhone (PR 881): the page's `session` cookie is there
     * whether or not anyone was signed in, so a session alone is no sign-in;
     * only the restore question comes with the session alone.
     */
    @Test
    fun aSessionWithoutTheRememberCookieIsNoSignInExceptOnTheRestoreLanding() {
        try {
            backend.auth.adoptWebLoginCookieHeader("guest_id=g; session=s1", "https://loore.org/")
            fail("a session alone signed nobody in")
        } catch (e: AuthFailure) {
            assertEquals("Sign in with X did not finish. Please try again.", e.message)
        }
        assertNull(backend.vault.load())
        backend.auth.adoptWebLoginCookieHeader("session=s1", "https://loore.org/account-restore?token=t")
        assertTrue("the restore question comes with the session alone", backend.auth.hasAuthCookies)
    }

    @Test
    fun theCookieHeaderHoldsASignInOnlyWithARememberCookie() {
        assertTrue(WebLoginRouting.holdsSignIn("session=s; remember_token=5|abc"))
        assertFalse(WebLoginRouting.holdsSignIn("session=s; guest_id=g"))
        assertFalse(WebLoginRouting.holdsSignIn("remember_token="))
        assertFalse(WebLoginRouting.holdsSignIn("x_remember_token=1"))
        assertFalse(WebLoginRouting.holdsSignIn(null))
    }

    @Test
    fun withoutASignInCookieTheSignInDidNotFinishAndNothingIsStored() {
        for (header in listOf(null, "", "guest_id=g", "session=", "session=s1")) {
            try {
                backend.auth.adoptWebLoginCookieHeader(header)
                fail("no sign-in without the cookies")
            } catch (e: AuthFailure) {
                assertEquals("Sign in with X did not finish. Please try again.", e.message)
            }
        }
        assertNull(backend.vault.load())
        assertFalse(backend.auth.hasAuthCookies)
    }
}
