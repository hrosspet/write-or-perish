package org.loore.core.state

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
import org.loore.core.feature.FreePeriodStartModel
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.model.FreePeriodInfo
import org.loore.core.model.FreePeriodText
import org.loore.core.net.ApiError
import org.loore.core.net.ServerErrorBody
import org.loore.core.voice.VoiceTurnController
import java.time.Instant
import java.time.ZoneOffset
import java.util.Collections

/**
 * First letters (#849) on Android: the screen that starts the free period
 * (ports of the iPhone's `FreePeriodTests` parts), and a recording in
 * progress keeping its screen when the account stops being let in (#438,
 * the iPhone's `RootView.showsNoSubscription`). Against a local stand-in.
 */
class FreePeriodStartTest {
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
                return routes[request.requestUrl?.encodedPath ?: ""]?.invoke() ?: backend.json(404, """{"error":"not found"}""")
            }
        }
    }

    private fun user(freePeriodState: String, letter: Boolean = true) =
        """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"payments_enabled":true,
           "subscription":{"status":"none","state":"none"},
           "free_period":{"state":"$freePeriodState","days":10,"ending_soon":false,"price":{"cents":900,"currency":"usd"}""" +
            (if (letter) ""","paths":{"letter":"/invitation/abc"}""" else "") + "}}}"

    private fun signIn() {
        backend.jar.set(StoredCookie("session", "s1", "127.0.0.1").toCookie(sessionOnly = true))
        backend.vault.capture(backend.jar.all())
    }

    private fun screen() = Gates.rootScreen(app.phase.value, app.user.value)

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
        ApiError.paymentsEnabled = false
    }

    @Test
    fun startingSendsAJsonBodyAndTheUserReadAgainOpensTheApp() = runBlocking {
        var started = false
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user(if (started) "running" else "not_started")) },
                "/api/free-period/start" to {
                    started = true
                    backend.json(200, """{"free_period":{"state":"running","days":10},"started":true}""")
                },
            ),
        )
        signIn()
        app.loadUser()
        assertEquals(RootScreen.FREE_PERIOD_START, screen())
        val model = FreePeriodStartModel(app)
        assertTrue("the dialog shows at once", model.state.value.dialogShown)
        model.start()
        val post = requests.single { it.requestUrl?.encodedPath == "/api/free-period/start" }
        assertEquals("POST", post.method)
        assertEquals("{}", post.body.readUtf8())
        assertTrue(post.getHeader("Content-Type").orEmpty().startsWith("application/json"))
        assertFalse(model.state.value.dialogShown)
        assertNull(model.state.value.error)
        // Running, with the account's subscription "none": the app opens (the server lets it in).
        assertFalse(app.user.value!!.freePeriodNotStarted)
    }

    /** 409: no period to start (closed, ended, access of its own): the user is read again; anything else says so. */
    @Test
    fun aRefusalReadsTheUserAgainAndAFailureSaysSo() = runBlocking {
        var answer = 409
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user("not_started")) },
                "/api/free-period/start" to { backend.json(answer, """{"error":"no_free_period"}""") },
            ),
        )
        signIn()
        app.loadUser()
        val model = FreePeriodStartModel(app)
        val before = requests.count { it.requestUrl?.encodedPath == "/api/dashboard/" }
        model.start()
        assertEquals(before + 1, requests.count { it.requestUrl?.encodedPath == "/api/dashboard/" })
        assertTrue("still not started: the dialog stays", model.state.value.dialogShown)
        assertEquals("Couldn't start your free period. Please try again.", model.state.value.error)

        answer = 500
        model.start()
        assertEquals("Couldn't start your free period. Please try again.", model.state.value.error)
        assertFalse(model.state.value.starting)
        model.notNow()
        assertFalse(model.state.value.dialogShown)
    }

    @Test
    fun theScreenSaysWhereTheReflectionStandsAndOpensOnlyTheLetter() = runBlocking {
        serve(
            mapOf(
                "/api/dashboard/" to { backend.json(200, user("not_started", letter = false)) },
                "/api/free-period" to {
                    backend.json(200, """{"free_period":{"state":"not_started"},"reflection":{"letter_path":"/invitation/xyz","usage":{"limit_reached":true}}}""")
                },
            ),
        )
        signIn()
        app.loadUser()
        val model = FreePeriodStartModel(app)
        assertEquals("Your first reflection continues at the link in your letter.", model.title)
        assertEquals("The rest of Loore opens when you start your free period: 10 days of everything, with no card.", model.body)
        assertNull("no letter yet", model.letterUrl)
        model.load()
        assertEquals("Your first reflection is complete for now.", model.title)
        assertEquals("The rest of it, and of Loore, opens when you start your free period: 10 days of everything, with no card.", model.body)
        assertEquals("\"Not now\" keeps you here. Loore asks again the next time you open the app.", model.note)
        assertEquals(app.environment.frontendUrl("/invitation/xyz"), model.letterUrl)

        val env = AppEnvironment.PRODUCTION
        assertEquals("https://loore.org/invitation/abc", FreePeriodStartModel.letterUrl("/invitation/abc", env))
        listOf(null, "/invitation/", "/node/7", "//evil.example/invitation/a", "/invitation/a//b", "/invitation/a\\b", "https://evil.example/invitation/a")
            .forEach { assertNull(it, FreePeriodStartModel.letterUrl(it, env)) }
    }

    @Test
    fun theDialogsWordsAreTheIPhonesWithoutAPrice() {
        assertEquals("Start your 14 free days", FreePeriodText.title(14))
        // The web's DIALOG_INTRO (2026-12-14): after the end the reflection is open for reading only.
        assertEquals(
            "You can read your letter and your first reflection either way. The rest of Loore opens when you start your free period: 14 days of everything, with no card.",
            FreePeriodText.INTRO_LEAD + FreePeriodText.introStrong(14),
        )
        assertEquals(
            "Loore is a paid product. Before the days end, it tells you; when they end, it offers a subscription. Nothing is charged unless you choose it then.",
            FreePeriodText.AFTERWARDS,
        )
        assertEquals("Start the 14 days", FreePeriodText.startLabel(14))
        assertEquals(
            "\"Not now\" keeps you here. Your first reflection continues at the link in your letter; Loore asks again the next time you open the app.",
            FreePeriodText.NOT_NOW_NOTE,
        )
        assertEquals("Ends December 24", FreePeriodText.endText(14, Instant.parse("2026-12-10T23:30:00Z"), ZoneOffset.UTC))
        assertEquals("the person's own day", "Ends December 25", FreePeriodText.endText(14, Instant.parse("2026-12-10T23:30:00Z"), ZoneOffset.ofHours(1)))
        FreePeriodText.all(14).forEach { s ->
            listOf("$", "€", "£", "price", "checkout", "per month", "/pricing").forEach { word ->
                assertFalse("\"$s\" says $word", s.contains(word, ignoreCase = true))
            }
        }
    }

    /**
     * Under the screen's Start button, which starts the days without the
     * dialog: the dialog's own end day and its sentence about the money.
     */
    @Test
    fun theStartScreenSaysWhenTheDaysEndAndThatNothingIsCharged() {
        val now = Instant.parse("2026-12-10T23:30:00Z")
        val prague = ZoneOffset.ofHours(1)
        assertEquals("Started today, they end on December 25. Nothing is charged unless you choose it then.", FreePeriodText.startNote(14, now, prague))
        assertEquals("Started today, they end on January 10. Nothing is charged unless you choose it then.", FreePeriodText.startNote(30, now, prague))
        assertTrue(FreePeriodText.AFTERWARDS.endsWith("Nothing is charged unless you choose it then."))
        assertTrue(FreePeriodText.startNote(14) in FreePeriodText.all(14))
    }

    @Test
    fun theServerSaysTheFreePeriodHasNotStarted() {
        val body = ServerErrorBody(error = "free_period_not_started", message = "Start your free period to continue.")
        val error = ApiError.Server(402, body)
        assertTrue(error.isFreePeriodNotStarted)
        assertFalse(error.isNoSubscription)
        assertEquals("Start your free period to continue.", error.serverMessage)
        assertEquals("free_period_not_started", ApiError.Server(402, body.copy(message = null)).serverMessage)
        assertFalse(ApiError.Server(403, body).isFreePeriodNotStarted)
        val info = FreePeriodInfo.from(LooreJson.parseObject("""{"reflection":{"letter_path":"/invitation/q"}}"""))
        assertEquals(FreePeriodInfo(letterPath = "/invitation/q"), info)
    }

    /** Not started comes before the not-let-in check; a recording in progress keeps its screen (the iPhone's RootView). */
    @Test
    fun gatesForTheFreePeriodAndARecordingInProgress() {
        fun user(json: String) = CurrentUser.from(LooreJson.parseObject(json))
        val notStarted = user("""{"id":1,"approved":true,"payments_enabled":true,"subscription":{"state":"none"},"free_period":{"state":"not_started"}}""")
        assertEquals(RootScreen.FREE_PERIOD_START, Gates.rootScreen(Phase.SignedIn, notStarted))
        assertEquals(RootScreen.WAITLIST, Gates.rootScreen(Phase.SignedIn, notStarted.copy(approved = false)))
        val ended = user("""{"id":1,"approved":true,"payments_enabled":true,"subscription":{"state":"none"},"free_period":{"state":"ended"}}""")
        assertEquals(RootScreen.NO_SUBSCRIPTION, Gates.rootScreen(Phase.SignedIn, ended))
        assertEquals(RootScreen.TABS, Gates.rootScreen(Phase.SignedIn, ended, recordingInProgress = true))

        assertTrue(Gates.recordingInProgress(null, dictationInProgress = true))
        assertFalse(Gates.recordingInProgress(null, dictationInProgress = false))
        val held = setOf(VoiceTurnController.State.RECORDING, VoiceTurnController.State.STOPPING, VoiceTurnController.State.TRANSCRIBING)
        VoiceTurnController.State.entries.forEach { state ->
            assertEquals(state.name, state in held, Gates.recordingInProgress(state, dictationInProgress = false))
        }
    }
}
