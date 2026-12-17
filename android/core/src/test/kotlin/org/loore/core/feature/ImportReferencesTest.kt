package org.loore.core.feature

import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.StubbedAppTest
import java.io.ByteArrayInputStream
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

/** "Import References" (the iPhone's `ExternalImportSection`): counts, Community Archive, X, bookmarks JSON, clipper tokens. */
class ImportReferencesTest : StubbedAppTest() {
    @get:Rule
    val tmp = TemporaryFolder()

    private val workRoot: File get() = File(tmp.root, ImportFiles.DIR)

    private fun model() = ImportReferencesModel(app, scope, workRoot).apply {
        archivePollMillis = 20
        syncPollMillis = 20
    }

    private val counts = """{"items":[],"total":5,"has_more":false,"counts":{"community_archive":12,"twitter_bookmark":3,"web_clip":0}}"""

    @Test
    fun countsAndTheXStatusAreReadTogether() = test {
        backend.stub { r ->
            when (r.path) {
                "/api/external/items" -> json(200, counts)
                else -> json(200, """{"configured":true,"connected":true,"handle":"someone","last_synced_at":"2026-12-01T23:30:00Z","last_sync_created":"2"}""")
            }
        }
        val model = model()
        model.refresh()
        val s = model.state.value
        assertEquals("12 archive tweets · 3 bookmarks", s.countsLine)
        assertEquals("per_page=1", backend.seen.first { it.path == "/api/external/items" }.query)
        assertEquals(2, s.xStatus?.lastSyncCreated)
        // Month first in the person's own time (the first-visit stories, 2026-12-14): 23:30 UTC is the next day in Prague.
        assertEquals("Connected as @someone · last synced Dec 1, 2026", ImportReferencesModel.connectedLine(s.xStatus!!, ZoneOffset.UTC))
        assertEquals(
            "Connected as @someone · last synced Dec 2, 2026",
            ImportReferencesModel.connectedLine(s.xStatus!!, ZoneId.of("Europe/Prague")),
        )
        assertEquals("Dec 1, 2026", ImportReferencesModel.day(s.xStatus!!.lastSyncedAt, ZoneId.of("America/New_York")))
        assertNull(ImportReferencesModel.day(null))
        assertNull(ImportReferencesModel.State().countsLine)
        assertEquals(
            "X disconnected (@someone) — access was revoked or expired. Reconnect to resume nightly bookmark sync.",
            ImportReferencesModel.revokedLine(TwitterSyncStatus(revoked = true, handle = "someone")),
        )
    }

    @Test
    fun aCommunityArchiveFetchSendsTheTrimmedHandleThenFollowsTheCounts() = test {
        backend.stub { r -> if (r.method == "POST") json(202, """{"status":"queued"}""") else json(200, counts) }
        val model = model()
        model.fetchCommunityArchive()
        assertTrue("an empty handle sends nothing", calls.isEmpty())
        model.setCAUsername("  someone ")
        val references = app.signals.referencesChanged.value
        model.fetchCommunityArchive()
        assertTrue(eventually { model.state.value.caStatus != null })
        assertEquals("someone", body("POST /api/external/community-archive/fetch")?.get("username")?.jsonPrimitive?.content)
        // "below" left out (2026-12-16): the list is not below the card in the sheet.
        assertEquals("Fetching in the background. The tweets appear in your references as they arrive.", model.state.value.caStatus)
        assertTrue(eventually { app.signals.referencesChanged.value == references + 1 })
        assertEquals(12, calls.count { it == "GET /api/external/items" })
        assertEquals("12 archive tweets · 3 bookmarks", model.state.value.countsLine)
    }

    @Test
    fun aRefusedFetchShowsTheServersWords() = test {
        backend.stub { json(404, """{"error":"No archive for that handle."}""") }
        val model = model()
        model.setCAUsername("nobody")
        model.fetchCommunityArchive()
        assertTrue(eventually { !model.state.value.busy && model.state.value.caStatus != null })
        assertEquals("No archive for that handle.", model.state.value.caStatus)
    }

    @Test
    fun aSyncWaitsForANewSyncTime() = test {
        var statusReads = 0
        backend.stub { r ->
            when (r.call) {
                "POST /api/external/twitter/sync" -> json(202, """{"task_id":"s1"}""")
                "GET /api/external/items" -> json(200, counts)
                else -> {
                    statusReads += 1
                    val synced = if (statusReads < 3) "2026-12-01T00:00:00Z" else "2026-12-02T00:00:00Z"
                    json(200, """{"configured":true,"connected":true,"handle":"h","last_synced_at":"$synced","last_sync_created":1}""")
                }
            }
        }
        val model = model()
        model.refresh()
        model.syncX()
        assertTrue(model.state.value.syncing)
        assertTrue(eventually { !model.state.value.syncing })
        assertEquals("Synced — 1 new bookmark.", model.state.value.xSyncMessage)
        assertFalse(model.state.value.busy)
        assertEquals(Instant.parse("2026-12-02T00:00:00Z"), model.state.value.xStatus?.lastSyncedAt)
    }

    @Test
    fun aRevokedConnectionStopsTheSync() = test {
        backend.stub { r ->
            when (r.call) {
                "POST /api/external/twitter/sync" -> json(202, "{}")
                "GET /api/external/items" -> json(200, counts)
                else -> json(200, """{"configured":true,"connected":false,"revoked":true,"handle":"h"}""")
            }
        }
        val model = model()
        model.cardsShown()
        model.syncX()
        assertTrue(eventually { !model.state.value.syncing })
        assertEquals("X access was revoked — reconnect below.", model.state.value.xSyncMessage)
        assertTrue("the card shows it: no toast", app.toasts.toasts.value.isEmpty())

        // Sheet closed: the card keeps its line, and the toast says where reconnecting is.
        model.cardsHidden()
        model.syncX()
        assertTrue(eventually { app.toasts.toasts.value.isNotEmpty() })
        assertTrue(eventually { !model.state.value.syncing })
        assertEquals("X access was revoked — reconnect below.", model.state.value.xSyncMessage)
        assertEquals(
            listOf("X access was revoked. To reconnect, press the plus and open Add from other sources."),
            app.toasts.toasts.value.map { it.message },
        )
    }

    /**
     * Peter, 2026-12-16: the cards are in "Save a reference", and the sheet
     * may close while a fetch or a sync runs. Nothing stops; a line that
     * arrives while no card is on screen is a toast too, in the card's words,
     * and stays in its card.
     */
    @Test
    fun aLineThatArrivesWhileNoCardIsShownIsAToastToo() = test {
        val syncPosted = java.util.concurrent.atomic.AtomicBoolean(false)
        backend.stub { r ->
            when (r.call) {
                "POST /api/external/community-archive/fetch" -> json(202, """{"status":"queued"}""")
                "POST /api/external/twitter/sync" -> {
                    syncPosted.set(true)
                    json(202, """{"task_id":"s1"}""")
                }
                "GET /api/external/items" -> json(200, counts)
                else -> {
                    val synced = if (syncPosted.get()) "2026-12-02T00:00:00Z" else "2026-12-01T00:00:00Z"
                    json(200, """{"configured":true,"connected":true,"handle":"h","last_synced_at":"$synced","last_sync_created":3}""")
                }
            }
        }
        val model = model()
        model.refresh()
        // Shown: the line, no toast.
        model.cardsShown()
        model.setCAUsername("someone")
        model.fetchCommunityArchive()
        assertTrue(eventually { model.state.value.caStatus != null })
        assertTrue(app.toasts.toasts.value.isEmpty())

        // The sheet closes while the sync runs: the poll goes on, and its result is a toast too.
        assertTrue(eventually { !model.state.value.busy })
        model.syncX()
        model.cardsHidden()
        assertTrue(model.state.value.syncing)
        assertTrue(eventually { !model.state.value.syncing })
        assertEquals("Synced — 3 new bookmarks.", model.state.value.xSyncMessage)
        assertEquals(listOf("Synced — 3 new bookmarks."), app.toasts.toasts.value.map { it.message })

        // A fetch started with no card shown: its line as a toast, without "below".
        app.toasts.clear()
        assertTrue(eventually { !model.state.value.busy })
        model.fetchCommunityArchive()
        assertTrue(eventually { app.toasts.toasts.value.isNotEmpty() })
        assertEquals(listOf(ImportReferencesModel.FETCHING), app.toasts.toasts.value.map { it.message })
        assertEquals(ImportReferencesModel.FETCHING, model.state.value.caStatus)

        // A bookmarks file's answer with the sheet closed.
        app.toasts.clear()
        assertTrue(eventually { !model.state.value.busy })
        model.importBookmarks({ ByteArrayInputStream("not json".toByteArray()) }, "x.json")
        assertTrue(eventually { app.toasts.toasts.value.isNotEmpty() })
        assertEquals(listOf(ImportReferencesModel.IMPORT_FAILED), app.toasts.toasts.value.map { it.message })
        assertEquals(ImportReferencesModel.IMPORT_FAILED, model.state.value.importMessage)

        // Two places, one leaves: still shown; hidden more often than shown stays at none.
        app.toasts.clear()
        model.cardsShown()
        model.cardsShown()
        model.cardsHidden()
        assertTrue(eventually { !model.state.value.busy })
        model.importBookmarks({ ByteArrayInputStream("not json".toByteArray()) }, "x.json")
        assertTrue(eventually { !model.state.value.busy && model.state.value.importMessage != null })
        assertTrue(app.toasts.toasts.value.isEmpty())
    }

    @Test
    fun aBookmarksFileIsSentFromDiskAsTheFormsFileAndTheCopyIsGone() = test {
        backend.stub { r -> if (r.method == "POST") json(200, """{"created":2,"skipped":1}""") else json(200, counts) }
        val model = model()
        val file = """[{"id":"1","text":"a"},{"id":"2","text":"b"}]""".toByteArray()
        model.importBookmarks({ ByteArrayInputStream(file) }, "bookmarks.json")
        // The message shows before the counts are read again; busy ends after that (found flaky in CI).
        assertTrue(eventually { model.state.value.importMessage != null && !model.state.value.busy })
        assertEquals("Imported 2 bookmarks (1 already known).", model.state.value.importMessage)
        // Review 4, finding 7: the file as the form's `file` part (the server reads it as the JSON body), not parsed here.
        val sent = backend.seen.last { it.call == "POST /api/external/bookmarks/import" }.body
        assertTrue(sent.contains("name=\"file\"; filename=\"bookmarks.json\""))
        assertTrue(sent.contains(String(file)))
        assertTrue(workRoot.listFiles().isNullOrEmpty())
        assertFalse(model.state.value.busy)
    }

    @Test
    fun aFileThatIsNotJsonSendsNothing() = test {
        backend.stub { json(200, "{}") }
        val model = model()
        model.importBookmarks({ ByteArrayInputStream("not json".toByteArray()) }, "x.json")
        assertTrue(eventually { model.state.value.importMessage != null })
        assertEquals(ImportReferencesModel.IMPORT_FAILED, model.state.value.importMessage)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun aFileOverTheUploadLimitIsNotSent() = test {
        backend.stub { json(200, "{}") }
        val model = model()
        // A file one byte over the limit (the live limit is 200 MB; a small one here).
        val limit = 4L * 1024 * 1024
        val file = ByteArray(limit.toInt() + 1) { '['.code.toByte() }
        model.importBookmarks({ ByteArrayInputStream(file) }, "big.json", limit)
        assertTrue(eventually { model.state.value.importMessage != null && !model.state.value.busy })
        assertEquals(ImportReferencesModel.TOO_LARGE_MESSAGE, model.state.value.importMessage)
        assertTrue(calls.isEmpty())
        assertTrue(workRoot.listFiles().isNullOrEmpty())
    }

    @Test
    fun aTokenShowsOnceAndCanBeRevoked() = test {
        var listed = """{"tokens":[]}"""
        backend.stub { r ->
            when (r.call) {
                "POST /api/external/tokens" -> {
                    listed = """{"tokens":[{"id":4,"name":"Chrome clipper","prefix":"ab12","created_at":"2026-12-10T08:00:00Z","last_used_at":null}]}"""
                    json(201, """{"id":4,"name":"Chrome clipper","prefix":"ab12","token":"loore_ab12secret"}""")
                }
                "DELETE /api/external/tokens/4" -> json(200, """{"ok":true}""")
                else -> json(200, listed)
            }
        }
        val model = model()
        model.refreshTokens()
        assertTrue(model.state.value.tokens.isEmpty())
        model.createToken()
        assertTrue(eventually { model.state.value.tokens.isNotEmpty() })
        assertEquals("Chrome clipper", body("POST /api/external/tokens")?.get("name")?.jsonPrimitive?.content)
        assertEquals("loore_ab12secret", model.state.value.newToken)
        // Month first, in the person's own time (2026-12-14).
        assertEquals("Dec 10, 2026", ImportReferencesModel.day(model.state.value.tokens.single().createdAt, ZoneOffset.UTC))
        model.closeNewToken()
        assertNull(model.state.value.newToken)
        assertTrue(eventually { !model.state.value.busy })
        model.revoke(4)
        assertTrue(eventually { model.state.value.tokens.isEmpty() })
        assertTrue(calls.contains("DELETE /api/external/tokens/4"))
    }

    @Test
    fun aRefusedTokenSaysSo() = test {
        backend.stub { json(500, "oops") }
        val model = model()
        model.createToken()
        assertTrue(eventually { model.state.value.tokenMessage != null })
        assertEquals("Could not create a token.", model.state.value.tokenMessage)
        assertNull(model.state.value.newToken)
    }

    @Test
    fun theCopiedLineSaysWhenTheCopyEnds() {
        assertEquals(5, ClipperTokenCopy.MINUTES_ON_CLIPBOARD)
        assertEquals("Copied. Loore takes it off the clipboard after 5 minutes.", ClipperTokenCopy.COPIED_TEXT)
    }
}
