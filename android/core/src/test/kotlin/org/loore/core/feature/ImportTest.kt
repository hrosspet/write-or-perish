package org.loore.core.feature

import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.mockwebserver.MockResponse
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.StubbedAppTest
import org.loore.core.model.AIUsage
import org.loore.core.net.ApiError
import org.loore.core.net.ServerErrorBody
import java.io.ByteArrayInputStream
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** Import: archive reading, bodies, results (port of the iPhone's `ImportTests` and `ImportPrivacyTests`, map E §7.1). */
class ImportTest : StubbedAppTest() {
    @get:Rule
    val tmp = TemporaryFolder()

    private val dir: File get() = tmp.root
    private val workRoot: File get() = File(tmp.root, ImportFiles.DIR)

    private fun zip(name: String, entries: Map<String, String>): File {
        val file = File(dir, name)
        ZipOutputStream(file.outputStream()).use { z ->
            entries.toSortedMap().forEach { (path, text) ->
                z.putNextEntry(ZipEntry(path))
                z.write(text.toByteArray())
                z.closeEntry()
            }
        }
        return file
    }

    private fun out(name: String) = File(dir, name).apply { mkdirs() }

    private fun model() = ImportModel(app, scope, workRoot).apply { pollIntervalMillis = 50 }

    private fun analysis(kind: ImportKind, raw: String) = ImportAnalysis(kind, org.loore.core.json.LooreJson.parseObject(raw))

    // The picker

    /** Review M3 (iPhone): the picker's answer must still find the importer it was opened for. */
    @Test
    fun thePickedFileKeepsItsImporterAfterThePickerCloses() {
        val model = model()
        model.openPicker(ImportKind.CHATGPT)
        assertEquals(ImportKind.CHATGPT, model.pickerFinished(picked = true))
        assertNull("used once", model.pickerFinished(picked = true))
        model.openPicker(ImportKind.TWITTER)
        assertNull("nothing picked", model.pickerFinished(picked = false))
        assertNull(model.pickerFinished(picked = true))
    }

    // Archives

    @Test
    fun theNamedConversationsFileWins() {
        val url = zip("a.zip", mapOf("export/conversations.json" to "[{\"a\":1}]", "export/big.json" to "[" + "1,".repeat(500) + "1]"))
        val files = ImportFiles.extractConversations(url, out("o"))
        assertEquals(1, files.size)
        assertEquals("[{\"a\":1}]", files[0].readText())
    }

    @Test
    fun aShardedExportYieldsTheShardsInOrder() {
        val url = zip(
            "s.zip",
            mapOf(
                "sectioned_conversations.json" to "[]", "shared_conversations.json" to "[{\"s\":1}]",
                "__MACOSX/._conversations.json" to "junk",
                "conversations-001.json" to "[{\"b\":2}]", "conversations-000.json" to "[{\"a\":1}]",
            ),
        )
        val files = ImportFiles.extractConversations(url, out("o"))
        assertEquals(listOf("conversations-000.json", "conversations-001.json"), files.map { it.name })
        assertEquals(listOf("[{\"a\":1}]", "[{\"b\":2}]"), files.map { it.readText() })
    }

    @Test
    fun otherwiseTheLargestJsonArray() {
        val url = zip("b.zip", mapOf("x/settings.json" to "{\"big\":\"" + "z".repeat(900) + "\"}", "x/chats.json" to "[ {\"t\":1} ]\n", "x/small.json" to "[]"))
        val files = ImportFiles.extractConversations(url, out("o"))
        assertEquals(1, files.size)
        assertEquals("conversations.json", files[0].name)
        assertEquals("[ {\"t\":1} ]\n", files[0].readText())
    }

    @Test
    fun zipErrorsUseTheWebsWords() {
        val notZip = File(dir, "n.zip").apply { writeText("not a zip") }
        assertFailure(ImportFiles.Failure.UNREADABLE_ZIP) { ImportFiles.extractConversations(notZip, out("o")) }
        val noJson = zip("c.zip", mapOf("notes/a.md" to "# hi"))
        assertFailure(ImportFiles.Failure.NO_CONVERSATIONS) { ImportFiles.extractConversations(noJson, out("o")) }
        assertEquals("Could not read the zip file. Please make sure it's a valid data export.",
            ImportFiles.message(ImportFiles.Failure.UNREADABLE_ZIP, ImportKind.CLAUDE))
        assertEquals("Could not find conversations.json in the zip archive. Please upload the original data export.",
            ImportFiles.message(ImportFiles.Failure.NO_CONVERSATIONS, ImportKind.CHATGPT))
    }

    @Test
    fun extrasAreIncludedOnlyWhenAsked() {
        val url = zip(
            "e.zip",
            mapOf(
                "conversations-000.json" to "[{\"a\":1}]", "sectioned_conversations.json" to "[]",
                "group_chats.json" to "{\"chats\":[]}", "shared_conversations.json" to "[{\"s\":1}]",
            ),
        )
        assertEquals(listOf("conversations-000.json"), ImportFiles.extractConversations(url, out("plain")).map { it.name })
        assertEquals(
            listOf("conversations-000.json", "group_chats.json", "sectioned_conversations.json"),
            ImportFiles.extractConversations(url, out("extras"), includeExtras = true).map { it.name },
        )
    }

    /** Android: extraction stops as soon as everything extracted together passes the limit, before the phone fills. */
    @Test
    fun extractionStopsPastTheLimit() {
        val url = zip("l.zip", mapOf("conversations-000.json" to "[" + "1,".repeat(40) + "1]", "conversations-001.json" to "[" + "2,".repeat(40) + "2]"))
        assertFailure(ImportFiles.Failure.TOO_LARGE) { ImportFiles.extractConversations(url, out("o"), limit = 100) }
        assertEquals(2, ImportFiles.extractConversations(url, out("o2"), limit = 200).size)
        // The fallback: a too-large array is "too large", not "not found".
        val big = zip("f.zip", mapOf("x/chats.json" to "[" + "1,".repeat(200) + "1]"))
        assertFailure(ImportFiles.Failure.TOO_LARGE) { ImportFiles.extractConversations(big, out("o3"), limit = 100) }
    }

    /** Android: the picked file is copied in chunks; a copy of what is uploaded as it is stops past the limit. */
    @Test
    fun theCopyStopsPastItsLimit() {
        val bytes = ByteArray(3_000) { it.toByte() }
        val copy = ImportFiles.copyPicked(ByteArrayInputStream(bytes), out("c"), "a.zip")
        assertTrue(copy.readBytes().contentEquals(bytes))
        assertFailure(ImportFiles.Failure.TOO_LARGE) { ImportFiles.copyPicked(ByteArrayInputStream(bytes), out("d"), "b.zip", limit = 1_000) }
        assertEquals("export.zip", ImportFiles.safeName("folder/export.zip"))
        assertEquals("import.zip", ImportFiles.safeName(null))
        assertEquals("import.zip", ImportFiles.safeName(".."))
        assertEquals("ab.zip", ImportFiles.safeName("a\nb.zip"))
    }

    @Test
    fun topLevelArrayIsReadFromBothEnds() {
        fun file(text: String) = File(dir, "t-${text.hashCode()}.json").apply { writeText(text) }
        assertTrue(ImportFiles.topLevelIsArray(file("  \n[1, 2]\n ")))
        assertFalse(ImportFiles.topLevelIsArray(file("{\"a\":[1]}")))
        assertFalse(ImportFiles.topLevelIsArray(file("[1, 2")))
        assertTrue(ImportFiles.topLevelIsArray(file("[" + "1,".repeat(5_000) + "1]")))
        assertFalse(ImportFiles.topLevelIsArray(file("")))
    }

    // Upload bodies

    @Test
    fun theMultipartBodyStreamsTheFile() {
        val source = File(dir, "s.json").apply { writeText("[1,2]") }
        val body = ImportFiles.multipartBody("conversations_file", "application/json", listOf("conversations.json" to source))
        val text = Buffer().also { body.writeTo(it) }.readUtf8()
        val boundary = body.boundary
        assertTrue(body.contentType().toString().startsWith("multipart/form-data; boundary=$boundary"))
        assertTrue(text.startsWith("--$boundary\r\nContent-Disposition: form-data; name=\"conversations_file\"; filename=\"conversations.json\"\r\n"))
        assertTrue(text.contains("Content-Type: application/json\r\n"))
        assertTrue(text.contains("\r\n\r\n[1,2]\r\n--$boundary--\r\n"))
    }

    @Test
    fun theMultipartBodyWritesOnePartPerShard() {
        val a = File(dir, "a.json").apply { writeText("[1]") }
        val b = File(dir, "b.json").apply { writeText("[2]") }
        val body = ImportFiles.multipartBody("conversations_file", "application/json", listOf("conversations-000.json" to a, "conversations-001.json" to b))
        val text = Buffer().also { body.writeTo(it) }.readUtf8()
        val head = "Content-Disposition: form-data; name=\"conversations_file\"; filename="
        val first = text.indexOf("$head\"conversations-000.json\"")
        val second = text.indexOf("$head\"conversations-001.json\"")
        assertTrue(first in 0 until second)
        assertTrue(text.indexOf("[1]") in first until second)
        assertTrue(text.indexOf("[2]") > second)
        assertEquals(2, body.size)
    }

    /** A Claude zip: the conversations go up as `conversations_file`, not the zip; the copies are gone afterwards. */
    @Test
    fun aClaudeExportUploadsItsConversationsAndLeavesNoFiles() = test {
        val url = zip("claude.zip", mapOf("conversations.json" to "[{\"uuid\":\"c1\"}]", "users.json" to "[]"))
        backend.stub { json(200, """{"import_token":"ctok","total_conversations":1,"total_messages":2,"total_tokens":9}""") }
        val model = model()
        model.picked({ url.inputStream() }, "claude.zip", ImportKind.CLAUDE)
        val s = model.state.value
        assertNull(s.error)
        assertFalse(s.busy)
        assertEquals("ctok", s.analysis?.importToken)
        assertEquals(listOf("POST /api/import/claude/analyze"), calls)
        val sent = backend.seen.single().body
        assertTrue(sent.contains("name=\"conversations_file\"; filename=\"conversations.json\""))
        assertTrue(sent.contains("[{\"uuid\":\"c1\"}]"))
        assertFalse("the zip itself is not sent", sent.contains("users.json"))
        assertTrue("the work folder is gone", workRoot.listFiles().isNullOrEmpty())
    }

    /** Markdown and Tweets: the zip goes up as it is (`zip_file`, with its name). */
    @Test
    fun aMarkdownZipIsUploadedAsItIs() = test {
        val url = zip("notes.zip", mapOf("a.md" to "# a"))
        backend.stub { json(200, """{"files":[{"name":"a.md"}],"total_files":1,"total_tokens":2,"total_size":3}""") }
        val model = model()
        model.picked({ url.inputStream() }, "notes.zip", ImportKind.MARKDOWN)
        assertEquals(1, model.state.value.analysis?.totalFiles)
        val sent = backend.seen.single()
        assertEquals("POST /api/import/analyze", sent.call)
        assertTrue(sent.body.contains("name=\"zip_file\"; filename=\"notes.zip\""))
        assertTrue(sent.body.contains("Content-Type: application/zip"))
        assertTrue(workRoot.listFiles().isNullOrEmpty())
    }

    @Test
    fun anUnreadableClaudeZipSaysSoAndSendsNothing() = test {
        val model = model()
        model.picked({ ByteArrayInputStream("not a zip".toByteArray()) }, "x.zip", ImportKind.CLAUDE)
        assertEquals(ImportFiles.message(ImportFiles.Failure.UNREADABLE_ZIP, ImportKind.CLAUDE), model.state.value.error)
        assertTrue(calls.isEmpty())
        val failing = model()
        failing.picked({ throw java.io.IOException("gone") }, "x.zip", ImportKind.TWITTER)
        assertEquals("a picked file that cannot be read", ImportKind.TWITTER.analyzeError, failing.state.value.error)
        assertFalse(failing.state.value.busy)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun analysisNoticesAreRead() {
        assertEquals(
            listOf("Group chats aren't imported yet (2 in your export)."),
            analysis(ImportKind.CHATGPT, """{"notices":["Group chats aren't imported yet (2 in your export)."]}""").notices,
        )
        assertEquals(emptyList<String>(), analysis(ImportKind.CHATGPT, "{}").notices)
    }

    // The confirm dialog

    /** #593 (2026-11-10): the dialog starts at the account's AI usage setting, again each time a dialog opens, and sends it untouched. */
    @Test
    fun theDialogOpensAtTheAccountsAIUsage() = test {
        val model = model()
        assertEquals("the test account is set to Chat", AIUsage.CHAT, model.state.value.aiUsage)
        model.setAIUsage(AIUsage.TRAIN) // picked in an earlier dialog
        backend.stub { json(200, """{"files":[{"name":"a.md"}],"total_files":1,"total_tokens":2,"total_size":6,"errors":[]}""") }
        // A zip of notes: one document is imported without the dialog.
        model.picked({ ByteArrayInputStream("# a".toByteArray()) }, "a.zip", ImportKind.MARKDOWN)
        val analysis = model.state.value.analysis!!
        assertEquals(AIUsage.CHAT, model.state.value.aiUsage)
        assertEquals("chat", model.confirmBody(analysis, null)["ai_usage"]?.jsonPrimitive?.content)
        assertEquals("private", model.confirmBody(analysis, null)["privacy_level"]?.jsonPrimitive?.content)

        app.useForTesting(USER.copy(defaultAIUsage = AIUsage.OFF))
        assertEquals(AIUsage.OFF, model().state.value.aiUsage)
        app.useForTesting(USER.copy(defaultAIUsage = AIUsage.TRAIN))
        assertEquals(AIUsage.TRAIN, model().state.value.aiUsage)
        app.useForTesting(null)
        assertEquals("None while the account isn't known", AIUsage.OFF, model().state.value.aiUsage)
    }

    @Test
    fun confirmBodiesPerImporter() {
        val model = model()
        val markdown = analysis(ImportKind.MARKDOWN, """{"files":[{"name":"a.md"}],"total_files":1}""")
        var body = model.confirmBody(markdown, null)
        assertEquals("import defaults: private", "private", body["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("import defaults: the account's AI usage (#593)", "chat", body["ai_usage"]?.jsonPrimitive?.content)
        assertEquals("separate_nodes", body["import_type"]?.jsonPrimitive?.content)
        assertEquals("modified", body["date_ordering"]?.jsonPrimitive?.content)
        assertEquals("a.md", (body["files"] as JsonArray)[0].let { (it as kotlinx.serialization.json.JsonObject)["name"]?.jsonPrimitive?.content })
        assertNull(body["on_deleted"])
        val twitter = analysis(ImportKind.TWITTER, """{"import_token":"tok"}""")
        model.setIncludeReplies(true)
        body = model.confirmBody(twitter, "skip")
        assertEquals("tok", body["import_token"]?.jsonPrimitive?.content)
        assertEquals(true, body["include_replies"]?.jsonPrimitive?.boolean)
        assertEquals("skip", body["on_deleted"]?.jsonPrimitive?.content)
        // Claude/ChatGPT: the analyzed conversations stay on the server.
        val claude = analysis(ImportKind.CLAUDE, """{"import_token":"ctok","total_conversations":1}""")
        body = model.confirmBody(claude, null)
        assertEquals("ctok", body["import_token"]?.jsonPrimitive?.content)
        assertNull(body["conversations"])
        assertNull(body["import_type"])
    }

    // Background imports (Twitter, Claude, ChatGPT)

    private fun twitterModel(status: String): ImportModel {
        backend.stub { r ->
            when (r.call) {
                "POST /api/import/twitter/confirm" -> json(200, """{"task_id":"t1","total":5}""")
                else -> json(200, status)
            }
        }
        return model()
    }

    /** The confirm dialog of an analysis already made (the iPhone's tests set `model.analysis`). */
    private fun ImportModel.open(kind: ImportKind, raw: String): ImportModel = apply { opened(analysis(kind, raw)) }

    @Test
    fun aStalledTwitterImportStopsWithTheCheckYourLogMessage() = test {
        val model = twitterModel("""{"status":"running","done":1,"total":5}""").open(ImportKind.TWITTER, """{"import_token":"tok"}""")
        model.stallLimitMillis = 300
        model.confirm()
        assertEquals(ImportModel.LOST_TRACK_MESSAGE, model.state.value.error)
        assertFalse(model.state.value.busy)
        assertFalse(model.state.value.pollingTask)
    }

    @Test
    fun theDialogClosesWhileATwitterImportIsPolled() = test {
        val model = twitterModel("""{"status":"queued"}""").open(ImportKind.TWITTER, """{"import_token":"tok"}""")
        val running = launch { model.confirm() }
        assertTrue(eventually { model.state.value.pollingTask })
        assertTrue(model.state.value.busy)
        model.closeWhilePolling()
        running.join()
        assertNull(model.state.value.analysis)
        assertFalse(model.state.value.busy)
        assertNull(model.state.value.error)
        assertEquals(ImportModel.CONTINUES_MESSAGE, app.toasts.toasts.value.last().message)
        val polls = calls.count { it.startsWith("GET /api/import/status/") }
        kotlinx.coroutines.delay(200)
        assertEquals("polling stopped", polls, calls.count { it.startsWith("GET /api/import/status/") })
    }

    @Test
    fun aChatGPTImportIsPolledUntilItsResult() = test {
        var polls = 0
        backend.stub { r ->
            if (r.call == "POST /api/import/chatgpt/confirm") {
                json(202, """{"task_id":"c1","status":"queued","total":6}""")
            } else {
                polls += 1
                if (polls == 1) {
                    json(200, """{"status":"running","done":3,"total":6}""")
                } else {
                    json(200, """{"status":"completed","done":6,"total":6,"result":{"created":6,"skipped":0,"restored":0,"updated":0}}""")
                }
            }
        }
        val model = model().open(ImportKind.CHATGPT, """{"import_token":"tok","total_messages":6}""")
        model.confirm()
        assertEquals("tok", body("POST /api/import/chatgpt/confirm")?.get("import_token")?.jsonPrimitive?.content)
        assertNull(body("POST /api/import/chatgpt/confirm")?.get("conversations"))
        assertTrue(calls.contains("GET /api/import/status/c1"))
        assertEquals(6, model.state.value.result?.created)
        assertNull(model.state.value.error)
        assertFalse(model.state.value.busy)
        assertTrue("the confirm's file is gone", workRoot.listFiles().isNullOrEmpty())
    }

    @Test
    fun anotherRunningImportShowsTheServersMessage() = test {
        backend.stub {
            json(409, """{"error":"Another import is still running. Wait until it finishes, then try again.","code":"import_running","task_id":"c0"}""")
        }
        val model = model().open(ImportKind.CLAUDE, """{"import_token":"tok"}""")
        model.confirm()
        assertEquals("Another import is still running. Wait until it finishes, then try again.", model.state.value.error)
        assertNull(model.state.value.deletedMatches)
        assertFalse(model.state.value.busy)
    }

    @Test
    fun aFailedClaudeJobSaysWhy() = test {
        backend.stub { r ->
            if (r.call == "POST /api/import/claude/confirm") json(202, """{"task_id":"c2","total":2}""")
            else json(200, """{"status":"failed","error":"Import data expired — please upload the export again."}""")
        }
        val model = model().open(ImportKind.CLAUDE, """{"import_token":"tok"}""")
        model.confirm()
        assertEquals("Import data expired — please upload the export again.", model.state.value.error)
        assertNull(model.state.value.result)
    }

    /** 502, 504: the import may still finish on the server. */
    @Test
    fun aConfirmThatOutlivesTheConnectionSaysCheckYourLog() = test {
        backend.stub { MockResponse().setResponseCode(504).setBody("<html>Gateway Time-out</html>") }
        val model = model().open(ImportKind.MARKDOWN, """{"files":[]}""")
        model.confirm()
        assertEquals(ImportModel.TIMEOUT_MESSAGE, model.state.value.error)
        backend.stub { json(500, """{"error":"Database is down"}""") }
        model.confirm()
        assertEquals("Database is down", model.state.value.error)
        backend.stub { MockResponse().setResponseCode(500).setBody("oops") }
        model.confirm()
        assertEquals(ImportKind.MARKDOWN.confirmError, model.state.value.error)
    }

    // The rebuild question after Chat → None (#625)

    private suspend fun importAskingToRebuild(answer: MockResponse = json(202, """{"profile_update_task_id":null}""")): ImportModel {
        backend.stub { r ->
            if (r.call == "POST /api/import/profile-rebuild") answer
            else json(201, """{"created":0,"skipped":0,"restored":0,"updated":4,"ask_profile_rebuild":{"token":"signed","entries":4}}""")
        }
        val model = model().open(ImportKind.MARKDOWN, """{"files":[]}""")
        model.confirm()
        return model
    }

    @Test
    fun theResultAsksWhetherToRebuildTheProfile() = test {
        val model = importAskingToRebuild()
        val question = model.state.value.result?.rebuildQuestion
        assertNotNull(question)
        assertEquals(4, question!!.entries)
        assertEquals("This import set 4 entries that were already in Loore to None, so AI no longer reads them.", question.lines.first())
        assertTrue(question.lines[1].contains("It may also not"))
        model.answerRebuild(true)
        assertEquals("signed", body("POST /api/import/profile-rebuild")?.get("token")?.jsonPrimitive?.content)
        assertEquals(ImportModel.RebuildAnswer.Rebuilding, model.state.value.rebuildAnswer)
    }

    @Test
    fun keepingTheProfileSendsNothing() = test {
        val model = importAskingToRebuild()
        model.answerRebuild(false)
        assertEquals(ImportModel.RebuildAnswer.Kept, model.state.value.rebuildAnswer)
        assertFalse(calls.contains("POST /api/import/profile-rebuild"))
    }

    @Test
    fun aYesThatStartedNothingSaysWhy() = test {
        val model = importAskingToRebuild(json(200, """{"status":"skipped","message":"This question has been answered already, so no rebuild was started."}"""))
        model.answerRebuild(true)
        assertEquals(
            ImportModel.RebuildAnswer.Skipped("This question has been answered already, so no rebuild was started."),
            model.state.value.rebuildAnswer,
        )
    }

    @Test
    fun aRefusedRebuildShowsTheServersReason() = test {
        val model = importAskingToRebuild(json(400, """{"error":"This question has expired. Your profile stays as it is."}"""))
        model.answerRebuild(true)
        assertEquals(ImportModel.RebuildAnswer.Failed("This question has expired. Your profile stays as it is."), model.state.value.rebuildAnswer)
    }

    @Test
    fun aResultWithoutTheQuestionHasNone() {
        assertNull(ImportResult.from(obj("""{"created":2,"ask_profile_rebuild":null}""")).rebuildQuestion)
        assertNull(ImportResult.from(obj("""{"created":2}""")).rebuildQuestion)
        assertEquals("Your profile will be rebuilt without this entry.", ProfileRebuildQuestion.from(obj("""{"token":"t","entries":1}"""))?.savedYes)
        assertNull(ProfileRebuildQuestion.from(obj("""{"token":"","entries":1}""")))
    }

    @Test
    fun deletedContentConflictAsksThenRetriesWithTheChoice() = test {
        var attempt = 0
        backend.stub {
            attempt += 1
            if (attempt == 1) json(409, """{"error":"deleted_content_matches","deleted_matches":2}""")
            else json(201, """{"created":0,"skipped":2,"restored":0,"updated":0}""")
        }
        val model = model().open(ImportKind.MARKDOWN, """{"files":[]}""")
        model.confirm()
        assertEquals(2, model.state.value.deletedMatches)
        assertNull(model.state.value.result)
        model.resolveDeleted("skip")
        assertEquals("skip", body("POST /api/import/confirm")?.get("on_deleted")?.jsonPrimitive?.content)
        assertEquals(2, model.state.value.result?.skipped)
        assertEquals(listOf("Everything in this archive was already imported — nothing new was added."), model.state.value.result?.notes)
    }

    @Test
    fun cancelOnTheDeletedQuestionSendsNothingMore() = test {
        backend.stub { json(409, """{"error":"deleted_content_matches","deleted_matches":1}""") }
        val model = model().open(ImportKind.MARKDOWN, """{"files":[]}""")
        model.confirm()
        model.resolveDeleted(null)
        assertNull(model.state.value.deletedMatches)
        assertEquals(1, calls.size)
        assertNotNull("the confirm dialog is still there", model.state.value.analysis)
    }

    @Test
    fun chatGPTAnalyzeErrors() {
        val model = model()
        assertEquals("Bad file: line 3", model.analyzeMessage(ApiError.Server(400, ServerErrorBody(error = "Bad file", details = "line 3")), ImportKind.CHATGPT))
        assertEquals("conversations.json is too large to upload. Please contact support.", model.analyzeMessage(ApiError.Server(413, null), ImportKind.CHATGPT))
        assertEquals("Error analyzing ChatGPT export (HTTP 500). Please try again.", model.analyzeMessage(ApiError.Server(500, null), ImportKind.CHATGPT))
        assertEquals(
            "Error analyzing ChatGPT export. The request did not reach the server — check your connection.",
            model.analyzeMessage(ApiError.Transport(ApiError.TransportKind.OFFLINE, ""), ImportKind.CHATGPT),
        )
        assertEquals("Error analyzing import file. Please try again.", model.analyzeMessage(ApiError.Server(500, null), ImportKind.MARKDOWN))
    }

    @Test
    fun resultStatsAndNotes() {
        val result = ImportResult.from(obj("""{"created":3,"skipped":1,"updated":2,"empty":1}"""))
        assertEquals(listOf("Imported", "Updated", "Skipped", "No text"), result.stats.map { it.label })
        assertEquals(3, result.notes.size)
        assertEquals(listOf("Imported"), ImportResult.from(obj("""{"created":0}""")).stats.map { it.label })

        val conversations = ImportResult.from(obj("""{"created":6,"skipped":2}"""))
            .copy(countsMessages = true, archiveSummary = "These numbers count messages. Your archive has 2 conversations with 8 messages.")
        assertEquals(listOf("Messages imported", "Messages skipped"), conversations.stats.map { it.label })
        assertEquals(conversations.archiveSummary, conversations.notes.first())
    }

    /** A Claude or ChatGPT result names both counts: the dialog counted conversations, the result counts messages. */
    @Test
    fun aConversationArchivesResultSaysWhatItCounts() = test {
        backend.stub { json(201, """{"created":8,"skipped":0}""") }
        val model = model().open(ImportKind.CLAUDE, """{"import_token":"t","total_conversations":2,"total_messages":8}""")
        model.confirm()
        assertEquals("These numbers count messages. Your archive has 2 conversations with 8 messages.", model.state.value.result?.notes?.first())
        assertEquals("Messages imported", model.state.value.result?.stats?.first()?.label)
    }

    /** #638: a re-import that could set its settings only on the last entry of some older items says so, in the web app's words. */
    @Test
    fun partlyUpdatedNote() {
        val one = ImportResult.from(obj("""{"created":0,"updated":1,"partly_updated":1}"""))
        assertEquals(1, one.partlyUpdated)
        assertEquals(
            "1 item could be updated only in part: its last entry now has these settings, but Loore could " +
                "not confirm which entries before it belong to the same document or message, so those kept " +
                "their own. You can change them on each entry.",
            one.notes.last(),
        )
        val many = ImportResult.from(obj("""{"created":0,"updated":3,"partly_updated":2}"""))
        assertTrue(many.notes.last().startsWith("2 items could be updated only in part: the last entry of each"))
        assertFalse(ImportResult.from(obj("""{"created":0,"updated":1}""")).notes.any { it.contains("only in part") })
    }

    @Test
    fun xPostsKeptAtChatAreNamed() {
        assertEquals(
            "1 post that Loore fetched from X stays at Chat. Posts fetched from X can't be used for training, under X's rules for developers.",
            ImportResult.from(obj("""{"created":1,"kept_from_train":1}""")).notes.first(),
        )
        assertNull(ImportResult.keptFromTrainNote(0))
        assertEquals(true, ImportResult.keptFromTrainNote(1_200)?.startsWith("1,200 posts that Loore fetched from X stay at Chat."))
    }

    /** OK reads the user again and tells the Log; a handed-off profile build is watched. */
    @Test
    fun okReloadsTheUserAndTellsTheLog() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/dashboard/" -> json(200, """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true}}""")
                else -> json(201, """{"created":1,"skipped":0}""")
            }
        }
        val model = model().open(ImportKind.MARKDOWN, """{"files":[]}""")
        model.confirm()
        val log = app.signals.logChanged.value
        model.acknowledgeResult()
        assertNull(model.state.value.result)
        assertEquals(log + 1, app.signals.logChanged.value)
        assertTrue(calls.contains("GET /api/dashboard/"))
    }

    // Imports are always private (#677): the import screens show a line instead of the privacy choice, and the app keeps sending "private".

    @Test
    fun importsShowTheNoteInPlaceOfTheChoice() {
        assertEquals("Imported entries are private. You can share or publish the ones you choose afterwards.", ImportModel.PRIVACY_NOTE)
    }

    @Test
    fun aResultImportedPrivateAfterAnOlderRequestSaysSo() {
        val result = ImportResult.from(buildJsonObject {
            put("created", 2)
            put("private_note", ImportModel.PRIVACY_NOTE)
        })
        assertEquals(ImportModel.PRIVACY_NOTE, result.notes.first())
        assertNull(ImportResult.from(obj("""{"created":2}""")).privateNote)
    }

    private fun obj(text: String) = org.loore.core.json.LooreJson.parseObject(text)

    private fun assertFailure(expected: ImportFiles.Failure, block: () -> Unit) {
        try {
            block()
            fail("expected $expected")
        } catch (e: ImportFiles.FailureException) {
            assertEquals(expected, e.failure)
        }
    }
}
