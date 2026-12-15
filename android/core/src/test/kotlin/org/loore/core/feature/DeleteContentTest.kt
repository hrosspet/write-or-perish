package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.time.Instant
import java.util.Collections

/**
 * "Delete all my content" (#268) on Android, as the iPhone's PR 904 after its
 * review. The requests are answered inside the client: no server, and the
 * deletion route never reaches one.
 */
class DeleteContentTest {
    private data class Sent(val method: String, val path: String, val body: String)

    private val sent: MutableList<Sent> = Collections.synchronizedList(mutableListOf())

    /** "METHOD /path" → (status, body); anything else 404. */
    private var answers: Map<String, Pair<Int, String>> = emptyMap()

    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val body = request.body?.let { b -> Buffer().also { b.writeTo(it) }.readUtf8() } ?: ""
        sent += Sent(request.method, request.url.encodedPath, body)
        val (status, text) = answers["${request.method} ${request.url.encodedPath}"] ?: (404 to """{"error":"not found"}""")
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(status).message("stand-in")
            .header("Content-Type", "application/json")
            .body(text.toResponseBody("application/json".toMediaType())).build()
    }.build()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
    private val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)

    private val now = Instant.parse("2026-12-13T10:00:00Z")
    private val purge = Instant.parse("2027-01-12T10:00:00Z")

    private fun signedIn(deletion: String?) {
        app.useForTesting(
            CurrentUser.from(
                LooreJson.parseObject(
                    """{"id":5,"username":"SeoWriter","approved":true,"terms_up_to_date":true""" +
                        (deletion?.let { ""","data_deletion":$it""" } ?: "") + "}",
                ),
            ),
        )
    }

    private fun model(at: Instant = now) = DeleteContentModel(app) { at }

    private val nothing = """{"status":null,"grace_days":30,"x_connected":false}"""
    private val waiting = """{"status":"scheduled","purge_at":"2027-01-12T10:00:00Z","restorable":true,"grace_days":30}"""

    @After
    fun tearDown() = scope.cancel()

    @Test
    fun theSectionFollowsTheStateAndNeverOffersRestorePastTheDate() {
        signedIn(nothing)
        assertEquals(DeleteContentModel.Section.Available, model().section)
        assertTrue(model().descriptionText.endsWith("You can restore your content safely within 30 days. After that it is deleted forever."))
        signedIn(waiting)
        assertEquals(DeleteContentModel.Section.Restorable(purge, newWriting = false), model().section)
        assertEquals(
            "You can restore it safely until January 12, 2027. After that it is deleted forever. What you write from now on stays.",
            DeleteContentModel.restorableText(purge),
        )
        // Past its date: due, being deleted; no restore, here or in the bar.
        val later = purge.plusSeconds(60)
        assertEquals(DeleteContentModel.Section.Running, model(later).section)
        val status = DataDeletionStatus.from(app.user.value?.dataDeletion)!!
        assertFalse(DataDeletionNotice.offersRestore(status, later))
        assertEquals("DELETING YOUR CONTENT", DataDeletionNotice.label(status, later))
        assertEquals("Your content is being deleted forever now.", DataDeletionNotice.text(status, later))
        assertTrue(DataDeletionNotice.readsAgain(status, later))
        assertTrue(DataDeletionNotice.offersRestore(status, now))
        assertEquals("CONTENT DELETED", DataDeletionNotice.label(status, now))
        assertEquals("You can restore your content safely until January 12, 2027. After that it is deleted forever.", DataDeletionNotice.text(status, now))
        assertTrue(DataDeletionNotice.shows(status, onAccount = false))
        assertFalse("not on Account", DataDeletionNotice.shows(status, onAccount = true))

        signedIn("""{"status":"scheduled","purge_at":"2027-01-12T10:00:00Z","source":"admin"}""")
        assertEquals(DeleteContentModel.Section.Scheduled(purge), model().section)
        signedIn("""{"status":"failed"}""")
        assertEquals(DeleteContentModel.Section.Failed, model().section)
        signedIn("""{"status":"done","finished_at":"2026-12-01T10:00:00Z","x_connection_removed":true,"grace_days":14}""")
        assertEquals(DeleteContentModel.Section.Available, model().section)
        assertTrue(model().doneText!!.startsWith("Your content was deleted forever on December 1, 2026. Loore no longer keeps your X connection"))
        assertEquals(14, model().days)
        assertFalse(DataDeletionNotice.shows(DataDeletionStatus.from(app.user.value?.dataDeletion), onAccount = false))
    }

    @Test
    fun theDialogSaysTheWebsSentencesAndNeedsTheTypedUsername() {
        signedIn("""{"status":null,"grace_days":30,"x_connected":true}""")
        val m = model()
        assertEquals("January 12, 2027", m.deletionDate)
        val p = m.dialogParagraphs
        assertEquals(4, p.size)
        assertTrue(p[0].startsWith("Loore will delete all the content in your account: your entries and recordings"))
        assertEquals(
            "It disappears at once, for you and for everyone else. If you change your mind, you can restore your content safely within 30 days, until January 12, 2027, on the Account page. After that it is deleted forever. What you write from now on stays.",
            p[2],
        )
        assertTrue(p[3].startsWith("Loore also forgets your X connection for bookmarks"))
        assertEquals("You can restore it until January 12, 2027.", m.confirmSubtitle)
        // The web's comparison: trimmed, case aside.
        assertFalse(m.matches)
        m.setTyped("  seowriter ")
        assertTrue(m.matches)
        m.setTyped("seowrite")
        assertFalse(m.canConfirm)
        assertFalse("an empty username never matches", DeleteContentModel.matches("", ""))

        // Asked again while a deletion waits: what was written since, on one new date.
        signedIn("""{"status":"scheduled","purge_at":"2026-12-20T10:00:00Z","restorable":true,"new_writing":true}""")
        val again = model()
        assertTrue(again.again)
        assertTrue(again.dialogParagraphs[0].startsWith("Loore will also delete all the content added to your account since"))
        assertTrue(again.dialogParagraphs[2].contains("everything is then deleted forever on January 12, 2027, instead of December 20, 2026."))
        assertEquals("You can restore all of it until January 12, 2027.", again.confirmSubtitle)
        assertEquals(DeleteContentModel.Section.Restorable(Instant.parse("2026-12-20T10:00:00Z"), newWriting = true), again.section)
    }

    @Test
    fun oneRequestOnlyWhenTheUsernameMatchesAndAFailureDeletesNothing() = runBlocking {
        signedIn(nothing)
        val m = model()
        m.setTyped("someone")
        assertFalse(m.requestDeletion())
        assertTrue("nothing is sent before the username matches", sent.none { it.method == "DELETE" })

        answers = mapOf("DELETE /api/account/data" to (500 to "{}"))
        m.setTyped(" seowriter ")
        assertFalse(m.requestDeletion())
        assertEquals("Could not delete your content. Please try again.", m.state.value.error)
        assertEquals(1, sent.count { it.method == "DELETE" })
        assertEquals("""{"confirm":"seowriter"}""", sent.single { it.method == "DELETE" }.body)
        assertEquals("the state is unchanged", null, DataDeletionStatus.from(app.user.value?.dataDeletion)?.status)

        answers = mapOf("DELETE /api/account/data" to (409 to """{"error":"Your earlier deletion has started.","code":"already_running"}"""))
        assertFalse(m.requestDeletion())
        assertEquals("Your earlier deletion has started.", m.state.value.error)

        // Accepted: the server's state shows, and thread pages open behind the page in front close.
        app.router.setPath(AppTab.LOG, listOf(AppRoute.Thread(7), AppRoute.Reference(3)))
        app.router.select(AppTab.MORE)
        app.router.setPath(AppTab.MORE, listOf(AppRoute.Thread(9), AppRoute.Account()))
        answers = mapOf("DELETE /api/account/data" to (200 to waiting))
        assertTrue(m.requestDeletion())
        assertEquals("one request per confirmation", 3, sent.count { it.method == "DELETE" })
        assertEquals(DeleteContentModel.Section.Restorable(purge, false), m.section)
        assertEquals(emptyList<AppRoute>(), app.router.path(AppTab.LOG))
        assertEquals(listOf<AppRoute>(AppRoute.Account()), app.router.path(AppTab.MORE))
    }

    @Test
    fun aRefusedRestoreReadsTheStateAgainAndSaysTheServersWords() = runBlocking {
        signedIn(waiting)
        val m = model()
        answers = mapOf(
            "POST /api/account/data/restore" to (409 to """{"error":"Your content is already being deleted.","code":"already_running"}"""),
            "GET /api/account/data" to (200 to """{"status":"running"}"""),
        )
        m.restore()
        assertEquals("Your content is already being deleted.", m.state.value.message?.text)
        assertEquals("running", DataDeletionStatus.from(app.user.value?.dataDeletion)?.status)
        assertTrue(sent.any { it.method == "GET" && it.path == "/api/account/data" })

        assertEquals("There is nothing to restore.", ContentDeletion.failureText(org.loore.core.net.ApiError.Server(409, org.loore.core.net.ServerErrorBody(code = "not_scheduled"))))
        assertEquals("Could not restore your content. Please try again.", ContentDeletion.failureText(IllegalStateException()))

        signedIn(waiting)
        app.router.setPath(AppTab.LOG, listOf(AppRoute.Thread(7)))
        answers = mapOf("POST /api/account/data/restore" to (200 to nothing))
        m.restore()
        assertEquals("Your content is restored.", m.state.value.message?.text)
        assertEquals(DeleteContentModel.Section.Available, m.section)
        assertEquals(emptyList<AppRoute>(), app.router.path(AppTab.LOG))

        // Nothing closes while a recording runs.
        app.recordingInProgress = { true }
        app.router.setPath(AppTab.LOG, listOf(AppRoute.Thread(7)))
        app.contentChanged()
        assertEquals(listOf<AppRoute>(AppRoute.Thread(7)), app.router.path(AppTab.LOG))
        assertNull(m.state.value.error)
    }
}
