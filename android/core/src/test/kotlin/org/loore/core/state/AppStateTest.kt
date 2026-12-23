package org.loore.core.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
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
import org.loore.core.feature.LogModel
import org.loore.core.feature.SignInModel
import org.loore.core.fixture
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.nav.Router
import org.loore.core.nav.snapshot
import org.loore.core.net.ApiError
import org.loore.core.text.SpendCap

/** The launch sequence, the gates, sign-in and sign-out, and the API events (port of the `AppState` tests). */
class AppStateTest {
    private val backend = TestBackend()
    private val prefs = InMemoryPrefs()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var platformCleared = 0
    private val app = AppState(backend.client, backend.auth, prefs, scope, deviceZone = { "Europe/Prague" },
        clearPlatformSession = { platformCleared += 1 }).apply {
        // The Updates fetch has its own test; here the requests are counted.
        skipUpdates = true
    }

    /** Answers by path; everything else is `{}`. */
    private fun serve(routes: Map<String, () -> MockResponse>) {
        backend.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl?.encodedPath ?: ""
                return routes[path]?.invoke() ?: backend.json(200, "{}")
            }
        }
    }

    private fun user(approved: Boolean = true, terms: Boolean = true, extra: String = "") =
        """{"user":{"id":5,"username":"seowriter","approved":$approved,"terms_up_to_date":$terms,"timezone":"Europe/Prague"$extra}}"""

    private fun signInCookie() {
        backend.jar.set(StoredCookie("session", "s1", "127.0.0.1").toCookie(sessionOnly = true))
        backend.vault.capture(backend.jar.all())
    }

    private suspend fun eventually(condition: () -> Boolean): Boolean {
        repeat(100) {
            if (condition()) return true
            delay(20)
        }
        return condition()
    }

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
        ApiError.paymentsEnabled = false
        SpendCap.liftsWithPayment = false
        SpendCap.liftsOn = null
        SpendCap.freePeriodMessage = null
    }

    @Test
    fun noStoredSignInMeansTheSignInScreen() = runBlocking {
        prefs.setBool(PrefKey.AGENTIC_REPLY, false) // stored before owners were recorded
        app.start()
        assertEquals(Phase.SignedOut, app.phase.value)
        assertEquals(RootScreen.SIGN_IN, Gates.rootScreen(app.phase.value, app.user.value))
        assertEquals(0, backend.server.requestCount)
        assertNull("choices without an owner are removed", prefs.bool(PrefKey.AGENTIC_REPLY))
    }

    /**
     * A new entry's last privacy and AI usage are no longer kept (Peter, 2026-12-14: a new entry
     * starts from the account's defaults). What an earlier version left goes at launch, signed in or
     * not, before the user loads (offline too); the other choices of the same account stay.
     */
    @Test
    fun theRetiredLastPrivacyAndAIUsageGoAtLaunchSignedOut() = runBlocking {
        prefs.setInt(DeviceChoices.OWNER_KEY, 5)
        prefs.setString("loore_last_privacy_level", "public")
        prefs.setString("loore_last_ai_usage", "train")
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        app.start()
        assertEquals(Phase.SignedOut, app.phase.value)
        assertEquals(listOf(null, null), DeviceChoices.retiredKeys.map(prefs::string))
        assertEquals(false, prefs.bool(PrefKey.AGENTIC_REPLY))
    }

    @Test
    fun theRetiredLastPrivacyAndAIUsageGoAtLaunchSignedInEvenWhenTheUserDoesNotLoad() = runBlocking {
        prefs.setInt(DeviceChoices.OWNER_KEY, 5)
        prefs.setString("loore_last_privacy_level", "public")
        prefs.setString("loore_last_ai_usage", "train")
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(500, "{}") }))
        app.start()
        assertTrue(app.phase.value is Phase.Unreachable)
        assertEquals(listOf(null, null), DeviceChoices.retiredKeys.map(prefs::string))
        assertEquals(false, prefs.bool(PrefKey.AGENTIC_REPLY))
    }

    @Test
    fun aStoredSignInLoadsTheUserWithoutTheProfile() = runBlocking {
        signInCookie()
        backend.jar.clear()
        serve(mapOf("/api/dashboard/" to { backend.json(200, fixture("dashboard.json")) }))
        app.start()
        assertEquals(Phase.SignedIn, app.phase.value)
        assertEquals("seowriter", app.user.value?.username)
        assertEquals(RootScreen.TABS, Gates.rootScreen(app.phase.value, app.user.value))
        val request = backend.take()
        assertEquals("/api/dashboard/?profile=0", request.path)
        assertEquals("session=s1", request.getHeader("Cookie"))
        assertEquals(false, prefs.bool(PrefKey.CRAFT_MODE))
        assertEquals(5, prefs.int(DeviceChoices.OWNER_KEY))
    }

    private fun leftOnAThread(userId: Int) = Router().apply {
        select(AppTab.LOG)
        setPath(AppTab.LOG, listOf(AppRoute.Thread(202)))
    }.snapshot(userId)

    @Test
    fun theStacksSavedBeforeTheProcessEndedComeBackForTheSameAccount() = runBlocking {
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user()) }))
        app.stacksBeforeProcessEnded = leftOnAThread(userId = 5)
        app.start()
        assertEquals(Phase.SignedIn, app.phase.value)
        assertEquals(AppTab.LOG, app.router.selectedTab.value)
        assertEquals(listOf(AppRoute.Thread(202)), app.router.path(AppTab.LOG))
        assertNull(app.stacksBeforeProcessEnded)
    }

    @Test
    fun anotherAccountAGateOrNoSignInDropsTheSavedStacks() = runBlocking {
        serve(emptyMap())
        app.stacksBeforeProcessEnded = leftOnAThread(userId = 5)
        app.start()
        assertEquals(Phase.SignedOut, app.phase.value)
        assertNull("signed out at launch: dropped", app.stacksBeforeProcessEnded)

        app.stacksBeforeProcessEnded = leftOnAThread(userId = 5)
        app.didLoad(CurrentUser(id = 6, approved = true, termsUpToDate = true))
        assertEquals(AppTab.REFLECT, app.router.selectedTab.value)
        assertTrue(app.router.path(AppTab.LOG).isEmpty())
        assertNull(app.stacksBeforeProcessEnded)

        app.stacksBeforeProcessEnded = leftOnAThread(userId = 5)
        app.didLoad(CurrentUser(id = 5, approved = true, termsUpToDate = false))
        assertTrue("the Terms screen comes first", app.router.path(AppTab.LOG).isEmpty())

        app.stacksBeforeProcessEnded = leftOnAThread(userId = 5)
        app.didLoad(CurrentUser(id = 5, approved = false, termsUpToDate = true))
        assertTrue("the waiting page comes first", app.router.path(AppTab.LOG).isEmpty())
        assertNull(app.stacksBeforeProcessEnded)
    }

    @Test
    fun aRefusedSignInSignsOutLocally() = runBlocking {
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(401, """{"error":"Unauthorized"}""") }))
        app.start()
        assertEquals(Phase.SignedOut, app.phase.value)
        assertFalse(backend.vault.hasRecord)
        assertEquals(1, platformCleared)
        assertEquals("no logout call after a 401", 1, backend.server.requestCount)
    }

    @Test
    fun anUnreachableServerSaysSoAndKeepsTheSignIn() = runBlocking {
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(502, """{"error":"Bad gateway"}""") }))
        app.start()
        assertEquals(Phase.Unreachable("Loore didn't answer as expected. Please try again in a moment."), app.phase.value)
        assertTrue(backend.vault.hasRecord)
        backend.server.shutdown()
        app.loadUser()
        assertEquals(Phase.Unreachable("Couldn't reach Loore. Check your connection."), app.phase.value)
    }

    @Test
    fun gatesFollowTheUser() {
        fun screen(json: String) = Gates.rootScreen(Phase.SignedIn, CurrentUser.from(org.loore.core.json.LooreJson.parseObject(json)))
        assertEquals(RootScreen.TABS, screen("""{"id":1,"approved":true}"""))
        assertEquals(RootScreen.WAITLIST, screen("""{"id":1,"approved":false}"""))
        assertEquals(RootScreen.ACCOUNT_NOT_ACTIVE, screen("""{"id":1,"approved":false,"account_blocked":true}"""))
        assertEquals(
            RootScreen.NO_SUBSCRIPTION,
            screen("""{"id":1,"approved":true,"payments_enabled":true,"subscription":{"status":"none","state":"none"}}"""),
        )
        val noTerms = CurrentUser(id = 1, approved = true, termsUpToDate = false)
        assertTrue(Gates.needsTerms(Phase.SignedIn, noTerms))
        assertFalse("a blocked account gets no Terms screen", Gates.needsTerms(Phase.SignedIn, noTerms.copy(accountBlocked = true)))
        assertFalse(Gates.needsTerms(Phase.SignedOut, noTerms))
        assertEquals(RootScreen.LAUNCH, Gates.rootScreen(Phase.Launching, null))
        assertEquals(RootScreen.RESTORE_OFFER, Gates.rootScreen(Phase.RestoreOffer, null))
    }

    @Test
    fun theTimeZoneIsSentWhenItDiffers() = runBlocking {
        signInCookie()
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user(extra = "").replace("Europe/Prague", "UTC")) },
                "/api/dashboard/timezone" to { backend.json(200, """{"timezone":"Europe/Prague"}""") },
            ),
        )
        app.start()
        assertTrue(eventually { app.user.value?.timezone == "Europe/Prague" })
        backend.take()
        val patch = backend.take()
        assertEquals("PATCH", patch.method)
        assertEquals("""{"timezone":"Europe/Prague"}""", patch.body.readUtf8())
    }

    private val openedRoutes get() = app.router.path(app.router.selectedTab.value)

    @Test
    fun aPastedLinkLandsOnItsEntryAndNotForAWaitingAccount() = runBlocking {
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user()) }))
        app.signInCompleted("/node/41#reply-2")
        assertEquals(listOf<AppRoute>(AppRoute.Thread(41)), openedRoutes)

        app.router.reset()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user(approved = false)) }))
        app.signInCompleted("/node/42")
        assertEquals(RootScreen.WAITLIST, Gates.rootScreen(app.phase.value, app.user.value))
        assertNull("dropped, as on the web (#704)", app.pendingLandingPath)
        assertTrue(openedRoutes.isEmpty())
    }

    /** The web's `CallPage`: a link to a call, on an account without live calls. */
    @Test
    fun aLinkToACallOpensVoiceWhereCallsAreOff() = runBlocking {
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user(extra = ""","voice_mode_enabled":true""")) }))
        app.signInCompleted("/call?node=7")
        assertEquals(listOf<AppRoute>(AppRoute.Voice(7)), openedRoutes)

        app.router.reset()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user(extra = ""","voice_mode_enabled":true,"live_call":true""")) }))
        app.signInCompleted("/call?node=7")
        assertEquals(listOf<AppRoute>(AppRoute.Call(7)), openedRoutes)
    }

    @Test
    fun aPermalinkLandingOpensItsThread() = runBlocking {
        signInCookie()
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user()) },
                "/api/commons/permalink/ana/a-first-entry" to { backend.json(200, """{"node_id":41}""") },
            ),
        )
        app.signInCompleted("/@ana/a-first-entry#reply-7")
        assertTrue(eventually { openedRoutes.lastOrNull() == AppRoute.Thread(41) })
    }

    @Test
    fun theTermsComeFirst() = runBlocking {
        signInCookie()
        var accepted = false
        var reads = 0
        serve(
            mapOf(
                "/api/dashboard/" to {
                    reads += 1
                    backend.json(200, user(terms = accepted))
                },
                "/api/terms/accept" to {
                    accepted = true
                    backend.json(200, """{"message":"ok"}""")
                },
            ),
        )
        app.signInCompleted("/node/41")
        assertTrue(app.needsTerms)
        assertTrue("the terms screen first", openedRoutes.isEmpty())
        val readsBefore = reads
        app.acceptTerms()
        assertFalse(app.needsTerms)
        assertEquals(listOf<AppRoute>(AppRoute.Thread(41)), openedRoutes)
        // PR 883: the user is read again, since the server offers a free period only once the terms are accepted.
        assertEquals("who-am-I again after the terms", readsBefore + 1, reads)
    }

    @Test
    fun theUpdatesAreFetchedOncePerLaunchAndOnlyTheChangelogBeforeTheTerms() = runBlocking {
        app.skipUpdates = false
        signInCookie()
        var fetched = 0
        var terms = false
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user(terms = terms)) },
                "/api/terms/accept" to { backend.json(200, "{}") },
                "/api/updates" to {
                    fetched += 1
                    backend.json(200, """{"notifications":[{"id":1,"type":"fix_ready","title":"Fixed"}]}""")
                },
            ),
        )
        app.start()
        delay(200)
        // A.226: before the terms one ask, for the changelog only; no section unread, nothing shown.
        assertEquals("the changelog's ask before the terms", 1, fetched)
        assertNull(app.pendingUpdates.value)
        terms = true
        app.acceptTerms()
        assertTrue(eventually { app.pendingUpdates.value != null })
        app.loadUser()
        delay(200)
        assertEquals(2, fetched)
        assertFalse(app.updatesBeforeTerms.value)
        assertEquals("Fixed", app.pendingUpdates.value?.notifications?.single()?.title)
    }

    private val betaSection =
        """{"id":"beta-starts","title":"Loore enters its Beta","date":"2026-12-21","body":"Why new terms follow."}"""

    /** The server as it is: before the terms only the changelog, after them everything still unread. */
    private fun serveUpdates(accepted: () -> Boolean, onUpdates: () -> Unit = {}, blocked: Boolean = false, approved: Boolean = true) {
        serve(
            mapOf(
                "/api/dashboard/" to {
                    backend.json(200, user(approved = approved, terms = accepted(), extra = ""","account_blocked":$blocked"""))
                },
                "/api/updates" to {
                    onUpdates()
                    if (accepted()) {
                        backend.json(
                            200,
                            """{"changelog":[$betaSection],"notifications":[{"id":1,"type":"fix_ready","title":"Fixed"}],""" +
                                """"polls":[{"id":3,"question":"A question for you"}]}""",
                        )
                    } else {
                        backend.json(200, """{"changelog":[$betaSection],"notifications":[],"polls":[]}""")
                    }
                },
            ),
        )
    }

    @Test
    fun theChangelogComesFirstOverTheTermsThenTheTerms() = runBlocking {
        app.skipUpdates = false
        signInCookie()
        var accepted = false
        var fetched = 0
        serveUpdates({ accepted }, onUpdates = { fetched += 1 })
        app.start()
        assertTrue(app.needsTerms)
        assertTrue(eventually { app.pendingUpdates.value != null })
        assertTrue(app.updatesBeforeTerms.value)
        assertEquals(listOf("beta-starts"), app.pendingUpdates.value?.changelog?.map { it.id })
        assertTrue(app.pendingUpdates.value?.notifications.orEmpty().isEmpty())
        assertTrue(app.pendingUpdates.value?.polls.orEmpty().isEmpty())

        // Closed, however: the Terms screen, still there.
        app.updatesClosed()
        assertNull(app.pendingUpdates.value)
        assertFalse(app.updatesBeforeTerms.value)
        assertTrue(app.needsTerms)
        app.loadUser()
        delay(200)
        assertEquals("asked once before the terms", 1, fetched)
        assertNull(app.pendingUpdates.value)

        // After the terms: the rest, without the section shown before them.
        accepted = true
        app.acceptTerms()
        assertFalse(app.needsTerms)
        assertTrue(eventually { app.pendingUpdates.value != null })
        assertEquals(2, fetched)
        assertFalse(app.updatesBeforeTerms.value)
        assertTrue(app.pendingUpdates.value?.changelog.orEmpty().isEmpty())
        assertEquals("Fixed", app.pendingUpdates.value?.notifications?.single()?.title)
        assertEquals("A question for you", app.pendingUpdates.value?.polls?.single()?.question)
    }

    @Test
    fun aSignOutForgetsTheAskBeforeTheTermsAndTheNextSignInAsksAgain() = runBlocking {
        app.skipUpdates = false
        signInCookie()
        var fetched = 0
        serveUpdates({ false }, onUpdates = { fetched += 1 })
        app.start()
        assertTrue(eventually { app.pendingUpdates.value != null })
        assertTrue(app.updatesBeforeTerms.value)

        // Signed out with the sheet still open: nothing of it stays.
        app.signOutLocally()
        assertNull(app.pendingUpdates.value)
        assertFalse(app.updatesBeforeTerms.value)

        // The next sign-in (perhaps another account) is asked again, and sees the section again.
        signInCookie()
        app.signInCompleted()
        assertTrue(eventually { app.pendingUpdates.value != null })
        assertEquals(2, fetched)
        assertTrue(app.updatesBeforeTerms.value)
        assertEquals(listOf("beta-starts"), app.pendingUpdates.value?.changelog?.map { it.id })
    }

    @Test
    fun aBlockedOrWaitingAccountIsNotAskedBeforeTheTerms() = runBlocking {
        app.skipUpdates = false
        signInCookie()
        var fetched = 0
        serveUpdates({ false }, onUpdates = { fetched += 1 }, blocked = true)
        app.start()
        delay(200)
        serveUpdates({ false }, onUpdates = { fetched += 1 }, approved = false)
        app.loadUser()
        delay(200)
        assertEquals(0, fetched)
        assertNull(app.pendingUpdates.value)
    }

    @Test
    fun aRestoreLandingIsNotASignIn() = runBlocking {
        app.signInCompleted("/account-restore")
        assertEquals(Phase.RestoreOffer, app.phase.value)
        assertEquals(0, backend.server.requestCount)
    }

    @Test
    fun anotherAccountSigningInDropsTheRememberedChoices() = runBlocking {
        prefs.setInt(DeviceChoices.OWNER_KEY, 9)
        prefs.setBool(PrefKey.AUTO_GENERATE, false)
        prefs.setString(PrefKey.THEME, "light")
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user()) }))
        app.start()
        assertNull(prefs.bool(PrefKey.AUTO_GENERATE))
        assertEquals("the theme says nothing about an account", "light", prefs.string(PrefKey.THEME))
        assertEquals(5, prefs.int(DeviceChoices.OWNER_KEY))
    }

    @Test
    fun eventsFromAnyAnswer() = runBlocking {
        signInCookie()
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user()) },
                "/api/capped" to { backend.json(402, """{"error":"monthly_spend_limit_reached","message":"capped"}""") },
                "/api/gone" to { backend.json(401, """{"error":"Unauthorized"}""") },
            ),
        )
        app.start()
        runCatching { backend.client.get("/api/capped") { it } }
        assertTrue(eventually { app.spendCapBannerMessage.value == "capped" })
        assertTrue(app.spendCapped.value)
        runCatching { backend.client.get("/api/gone") { it } }
        assertTrue(eventually { app.phase.value == Phase.SignedOut })
        assertNull(app.user.value)
        assertNull("banners go with the session", app.spendCapBannerMessage.value)
    }

    /**
     * The first-visit stories (2026-12-14, the iPhone's PR 912): while payments are on, the
     * banner the app raises itself names the day the server sent; the free period's ceiling
     * shows the server's sentence, never "monthly… resets at the start of next month".
     */
    @Test
    fun theBannerTheAppRaisesNamesTheServersDayOrTheFreePeriodsSentence() = runBlocking {
        val sentence = "You've reached the usage limit of your free period. Write to the person who invited you about it."
        serve(emptyMap())
        ApiError.paymentsEnabled = true
        // An entry saved with its reply skipped by the month's cap: the day it sent.
        app.notifySpendBlocked(liftsWithPayment = false, liftsOn = java.time.Instant.parse("2099-02-20T00:00:00Z"))
        assertEquals("You've reached your monthly limit on AI use. New AI requests are paused until February 20, 2099.", app.spendCapBannerMessage.value)

        // The free period's ceiling: its sentence, and a press refused later keeps it.
        app.spendCapBannerMessage.value = null
        app.notifySpendBlocked(liftsWithPayment = false, liftsOn = null, freePeriodMessage = sentence)
        assertEquals(sentence, app.spendCapBannerMessage.value)
        app.spendCapBannerMessage.value = null
        app.notifySpendBlocked()
        assertEquals(sentence, app.spendCapBannerMessage.value)
        assertEquals("You've reached the usage limit of your free period, so you can't glean.", SpendCap.toastMessage(SpendCap.Action.GLEAN))

        // The user carries both; a user who is not capped clears them.
        val capped = CurrentUser.from(
            org.loore.core.json.LooreJson.parseObject(
                """{"id":5,"approved":true,"terms_up_to_date":true,"spend_blocked":true,"spend_cap_lifts_on":"2099-03-01",
                   "spend_cap_lifts_with_founder":true,"spend_cap_message":"$sentence"}""",
            ),
        )
        assertEquals(java.time.Instant.parse("2099-03-01T00:00:00Z"), capped.spendCapLiftsOn)
        assertEquals(sentence, capped.freePeriodCapMessage)
        app.didLoad(capped)
        assertEquals(java.time.Instant.parse("2099-03-01T00:00:00Z"), SpendCap.liftsOn)
        assertEquals(sentence, SpendCap.freePeriodMessage)
        app.didLoad(CurrentUser(id = 5, approved = true, termsUpToDate = true))
        assertNull(SpendCap.liftsOn)
        assertNull(SpendCap.freePeriodMessage)

        // Another cap's message is never taken for the free period's.
        val monthly = CurrentUser(id = 5, spendBlocked = true, spendCapMessage = "m")
        assertNull(monthly.freePeriodCapMessage)

        // Sign-out forgets them.
        app.didLoad(capped)
        app.signOutLocally()
        assertNull(SpendCap.liftsOn)
        assertNull(SpendCap.freePeriodMessage)
    }

    @Test
    fun aFailedPaymentIsSaidOnLoad() = runBlocking {
        signInCookie()
        serve(
            mapOf(
                "/api/dashboard/" to {
                    backend.json(200, user(extra = ""","payments_enabled":true,"subscription":{"status":"past_due","state":"lapsed","ai_replies":false}"""))
                },
            ),
        )
        app.start()
        assertEquals(AppState.PAYMENT_FAILED_MESSAGE, app.subscriptionBannerMessage.value)
        assertTrue(app.subscriptionRequired.value)
        assertTrue(ApiError.paymentsEnabled)
    }

    @Test
    fun logoutCallsTheServerAndClearsEverything() = runBlocking {
        signInCookie()
        serve(mapOf("/api/dashboard/" to { backend.json(200, user()) }, "/auth/logout" to { MockResponse().setResponseCode(302).addHeader("Location", "/") }))
        app.start()
        var reset = 0
        app.onSessionReset = { reset += 1 }
        app.signOut()
        assertEquals(Phase.SignedOut, app.phase.value)
        assertFalse(backend.vault.hasRecord)
        assertEquals(1, reset)
        assertEquals(1, platformCleared)
        backend.take()
        assertEquals("/auth/logout", backend.take().requestUrl?.encodedPath)
    }

    @Test
    fun signInModelSendsVerifiesAndSignsIn() = runBlocking {
        serve(
            mapOf(
                "/auth/magic-link/send" to { backend.json(200, """{"message":"sent"}""") },
                "/auth/magic-link/verify" to {
                    MockResponse().setResponseCode(302).addHeader("Location", "https://loore.org/dashboard")
                        .addHeader("Set-Cookie", "session=s9; Path=/; HttpOnly")
                },
                "/api/dashboard/" to { backend.json(200, user()) },
            ),
        )
        app.start()
        val model = SignInModel(app, scope)
        model.show(SignInModel.Step.EMAIL)
        model.setEmail("  a@example.com ")
        model.sendLink()
        assertTrue(eventually { model.state.value.step == SignInModel.Step.SENT })
        model.pasteAndVerify("https://loore.org/auth/magic-link/verify?token=abcdefghijklmnop1234")
        assertTrue(eventually { app.phase.value == Phase.SignedIn })
        assertTrue(backend.vault.hasRecord)
        assertNull(model.state.value.linkError)
    }

    @Test
    fun signInModelShowsTheLinksError() = runBlocking {
        serve(mapOf("/auth/magic-link/verify" to { MockResponse().setResponseCode(302).addHeader("Location", "/login?error=invalid_or_expired") }))
        app.start()
        val model = SignInModel(app, scope)
        model.setPasted("abcdefghijklmnop1234")
        model.verify()
        assertTrue(eventually { model.state.value.linkError != null })
        assertEquals("This sign-in link is invalid or has expired. Please request a new one.", model.state.value.linkError)
        assertFalse(model.state.value.verifying)
        assertEquals(Phase.SignedOut, app.phase.value)
    }

    @Test
    fun logModelPagesDedupesAndRetries() = runBlocking {
        var pages = 0
        serve(
            mapOf(
                "/api/log" to {
                    pages += 1
                    when (pages) {
                        1 -> backend.json(200, fixture("log.json"))
                        2 -> backend.json(500, """{"error":"boom"}""")
                        else -> backend.json(200, """{"nodes":[{"id":201081},{"id":7,"thread_root_id":6}],"has_more":false}""")
                    }
                },
            ),
        )
        val model = LogModel(backend.client, scope)
        model.appear()
        assertTrue(eventually { !model.state.value.loading })
        assertEquals(5, model.state.value.cards.size)
        assertTrue(model.state.value.hasMore)
        backend.take().let { assertEquals("/api/log?per_page=20", it.path) }

        model.cardAppeared(model.state.value.cards.first().id) // not the last: nothing
        model.cardAppeared(model.state.value.cards.last().id)
        assertTrue(eventually { model.state.value.loadMoreError })
        val second = backend.take()
        assertEquals("2026-09-28T20:50:32.771218|201080", second.requestUrl?.queryParameter("cursor"))

        model.loadMore()
        assertTrue(eventually { !model.state.value.loadingMore && !model.state.value.loadMoreError && model.state.value.cards.size == 6 })
        assertEquals("the id already shown is dropped", listOf(201103, 201098, 201090, 201084, 201081, 7), model.state.value.cards.map { it.id })
        assertFalse(model.state.value.hasMore)

        model.deleted(6, emptyList())
        assertEquals(5, model.state.value.cards.size)
        model.renamed(201102, "Named")
        assertEquals("Named", model.state.value.cards.first().threadName)
    }

    @Test
    fun logModelFirstLoadError() = runBlocking {
        serve(mapOf("/api/log" to { backend.json(500, "{}") }))
        val model = LogModel(backend.client, scope)
        model.appear()
        assertTrue(eventually { model.state.value.error != null })
        assertEquals("Error loading log.", model.state.value.error)
    }
}
