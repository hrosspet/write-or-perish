package org.loore.core.feature

import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import java.io.ByteArrayInputStream
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/**
 * Import's fourth way, "Import Markdown, Word (.docx) or PDF" (the web's
 * `ImportData` and `utils/docxUpload.js`; the iPhone's #889). The stub
 * refuses what `/api/import/analyze` and `/api/import/confirm` refuse: no
 * `zip_file`, a .doc, and a PDF confirmed without `whose_writing`. One
 * document that is not an archive gets the short dialog: the number of
 * tokens, privacy and AI usage (Peter, 2026-12-15); a zip keeps the full one.
 */
class ImportDocumentsTest : StubbedAppTest() {
    @get:Rule
    val tmp = TemporaryFolder()

    private val workRoot: File get() = File(tmp.root, ImportFiles.DIR)

    private fun model() = ImportModel(app, scope, workRoot).apply { pollIntervalMillis = 20 }

    private fun zipBytes(entries: Map<String, String>): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        ZipOutputStream(out).use { z ->
            entries.forEach { (name, text) ->
                z.putNextEntry(ZipEntry(name))
                z.write(text.toByteArray())
                z.closeEntry()
            }
        }
        return out.toByteArray()
    }

    private val pdfAnalysis = """{"files":[{"name":"essay.pdf","filename_without_ext":"essay","content":"# Essay","source_format":"pdf",""" +
        """"pages":12,"chapters":3}],"total_files":1,"total_tokens":4200,"total_size":16800,"errors":[]}"""

    /** The routes as the server answers them, refusals included. */
    private fun stub(analyze: (Seen) -> Pair<Int, String> = { 200 to pdfAnalysis }) = backend.stub { r ->
        when (r.call) {
            "POST /api/import/analyze" -> when {
                !r.body.contains("name=\"zip_file\"") -> json(400, """{"error":"No zip_file provided"}""")
                Regex("filename=\"[^\"]*\\.doc\"").containsMatchIn(r.body) ->
                    json(400, """{"error":"${ImportFiles.OLD_DOC_MESSAGE}"}""")
                else -> analyze(r).let { (status, body) -> json(status, body) }
            }
            "POST /api/import/confirm" -> {
                val body = r.json
                val pdf = r.body.contains("\"source_format\":\"pdf\"")
                val whose = body?.get("whose_writing")?.jsonPrimitive?.content
                when {
                    pdf && whose !in setOf("mine", "someone_else") ->
                        json(400, """{"error":"Choose whose writing this is: yours, or someone else's."}""")
                    body?.containsKey("on_deleted") != true && r.body.contains("deleted-again") ->
                        json(409, """{"error":"deleted_content_matches","deleted_matches":1}""")
                    else -> json(201, """{"created":1,"skipped":0,"restored":0,"updated":0,"entry_id":41}""")
                }
            }
            else -> json(404, """{"error":"not found"}""")
        }
    }

    @Test
    fun theButtonAndThePickerTakeMarkdownWordAndPdf() {
        assertEquals("Import Markdown, Word (.docx) or PDF", ImportKind.MARKDOWN.buttonTitle)
        val types = ImportKind.MARKDOWN.pickerTypes.toList()
        assertTrue(types.containsAll(listOf("application/zip", "application/pdf", "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document")))
        assertFalse("the other importers keep zips", ImportKind.CLAUDE.pickerTypes.contains("application/pdf"))
        // One Markdown or text file (#897, web `NOTES_IMPORT_ACCEPT` ".zip,.md,.txt,.docx,.doc,.pdf").
        assertTrue(types.containsAll(listOf("text/markdown", "text/plain")))
        assertFalse(ImportKind.TWITTER.pickerTypes.contains("text/plain"))
    }

    private val textAnalysis = """{"files":[{"name":"walk-notes.md","filename_without_ext":"walk-notes","content":"# Walk notes",""" +
        """"size":214}],"total_files":1,"total_tokens":50,"total_size":214,"errors":[]}"""

    /** The value of a plain form field in a multipart body, or null. */
    private fun formField(body: String, name: String): String? =
        Regex("""name="$name"\r\n(?:[^\r\n]+\r\n)*\r\n([^\r\n]*)\r\n""").find(body)?.groupValues?.get(1)

    /**
     * The Beta walk of 2026-12-12 (#897): one Markdown file goes up on its
     * own, with its modification time (web `last_modified`, `File.lastModified`),
     * as a zip holding only it; it is confirmed as a zip's entries are.
     */
    @Test
    fun oneMarkdownFileGoesUpWithItsOwnTime() = test {
        stub(analyze = { 200 to textAnalysis })
        val model = model()
        model.picked({ ByteArrayInputStream("# Walk notes\n\nThe river was high.".toByteArray()) }, "walk-notes.md",
            ImportKind.MARKDOWN, lastModified = 1_765_450_800_000)
        assertNull(model.state.value.error)
        val sent = backend.seen.single { it.call == "POST /api/import/analyze" }
        assertTrue(sent.body.contains("name=\"zip_file\"; filename=\"walk-notes.md\""))
        assertTrue(sent.body.contains("Content-Type: text/markdown"))
        assertTrue(sent.body.contains("The river was high."))
        assertEquals("1765450800000", formField(sent.body, "last_modified"))
        assertTrue("the short dialog", model.state.value.singleDocument)
        model.confirm()
        val confirm = body("POST /api/import/confirm")!!
        assertNull(confirm["whose_writing"])
        assertEquals("chat", confirm["ai_usage"]?.jsonPrimitive?.content)
        assertNull(confirm["import_type"])
        assertEquals(1, model.state.value.result?.created)
    }

    @Test
    fun aTextFileIsPlainTextAndOnlyOneTextFileSendsATime() = test {
        assertEquals("text/plain", ImportFiles.documentMimeType("Diary.TXT"))
        assertEquals("text/markdown", ImportFiles.documentMimeType("a.md"))
        assertTrue(ImportFiles.isSingleTextFile("notes.txt"))
        assertTrue(ImportFiles.isSingleTextFile("NOTES.MD"))
        assertFalse(ImportFiles.isSingleTextFile("essay.pdf"))
        assertFalse(ImportFiles.isSingleTextFile("notes.zip"))
        stub(analyze = { 200 to textAnalysis.replace("walk-notes.md", "diary.txt") })
        // A .txt without a time from its provider: no field; the server dates it by the upload.
        model().picked({ ByteArrayInputStream("Dear diary".toByteArray()) }, "diary.txt", ImportKind.MARKDOWN)
        val txt = backend.seen.last { it.call == "POST /api/import/analyze" }
        assertTrue(txt.body.contains("Content-Type: text/plain"))
        assertNull(formField(txt.body, "last_modified"))
        // A PDF and a zip go up without it, whatever their time.
        stub()
        model().picked({ ByteArrayInputStream("%PDF-1.7".toByteArray()) }, "essay.pdf", ImportKind.MARKDOWN, lastModified = 1_765_450_800_000)
        assertNull(formField(backend.seen.last { it.call == "POST /api/import/analyze" }.body, "last_modified"))
        stub(analyze = { 200 to """{"files":[{"name":"a.md","content":"# a"}],"total_files":1,"total_tokens":2,"total_size":3,"errors":[]}""" })
        model().picked({ ByteArrayInputStream(zipBytes(mapOf("a.md" to "# a"))) }, "notes.zip", ImportKind.MARKDOWN, lastModified = 1_765_450_800_000)
        assertNull(formField(backend.seen.last { it.call == "POST /api/import/analyze" }.body, "last_modified"))
    }

    @Test
    fun aDocIsRefusedBeforeAnythingIsReadOrSent() = test {
        stub()
        val model = model()
        var read = false
        model.picked({ read = true; ByteArrayInputStream(ByteArray(10)) }, "Old notes.DOC", ImportKind.MARKDOWN)
        assertEquals(
            "Old Word (.doc) files can't be imported. Open it in Word or Google Docs, save it as .docx, and upload that.",
            model.state.value.error,
        )
        assertFalse(read)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun aPdfOpensTheShortDialogAndGoesInAsTheirOwnWriting() = test {
        stub()
        val model = model()
        model.picked({ ByteArrayInputStream("%PDF-1.7 test".toByteArray()) }, "essay.pdf", ImportKind.MARKDOWN)
        val sent = backend.seen.single { it.call == "POST /api/import/analyze" }
        assertTrue(sent.body.contains("name=\"zip_file\"; filename=\"essay.pdf\""))
        assertTrue(sent.body.contains("Content-Type: application/pdf"))
        assertTrue(sent.body.contains("%PDF-1.7 test"))
        // The short dialog waits for Confirm Import, at the account's AI usage.
        assertEquals(listOf("POST /api/import/analyze"), calls)
        assertTrue(model.state.value.singleDocument)
        assertEquals(org.loore.core.model.AIUsage.CHAT, model.state.value.aiUsage)
        model.confirm()
        val confirm = body("POST /api/import/confirm")!!
        assertEquals("mine", confirm["whose_writing"]?.jsonPrimitive?.content)
        assertEquals("private", confirm["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("chat", confirm["ai_usage"]?.jsonPrimitive?.content)
        assertNull("one document is one entry", confirm["import_type"])
        assertNull(confirm["date_ordering"])
        val s = model.state.value
        assertEquals(1, s.result?.created)
        assertEquals(41, s.result?.entryId)
        assertNull(s.analysis)
        assertFalse(s.singleDocument)
    }

    /** A re-import of a document already in Loore applies the AI usage picked in the dialog, not the account's. */
    @Test
    fun theAIUsagePickedIsSent() = test {
        stub()
        val model = model()
        model.picked({ ByteArrayInputStream("%PDF-1.7".toByteArray()) }, "essay.pdf", ImportKind.MARKDOWN)
        model.setAIUsage(org.loore.core.model.AIUsage.TRAIN)
        model.confirm()
        assertEquals("train", body("POST /api/import/confirm")?.get("ai_usage")?.jsonPrimitive?.content)
    }

    @Test
    fun theDeletedQuestionsRetryStillSaysMine() = test {
        stub(analyze = { 200 to pdfAnalysis.replace("# Essay", "deleted-again") })
        val model = model()
        model.picked({ ByteArrayInputStream("%PDF-1.7".toByteArray()) }, "essay.pdf", ImportKind.MARKDOWN)
        model.confirm()
        assertEquals("the question still comes up", 1, model.state.value.deletedMatches)
        assertTrue("the short dialog stays behind it", model.state.value.analysis != null)
        model.resolveDeleted("restore")
        val retry = body("POST /api/import/confirm")!!
        assertEquals("restore", retry["on_deleted"]?.jsonPrimitive?.content)
        assertEquals("mine", retry["whose_writing"]?.jsonPrimitive?.content)
        assertEquals("chat", retry["ai_usage"]?.jsonPrimitive?.content)
        assertNull(retry["import_type"])
        assertEquals(1, model.state.value.result?.created)
    }

    @Test
    fun cancellingTheDeletedQuestionReturnsToTheShortDialog() = test {
        stub(analyze = { 200 to pdfAnalysis.replace("# Essay", "deleted-again") })
        val model = model()
        model.picked({ ByteArrayInputStream("%PDF-1.7".toByteArray()) }, "essay.pdf", ImportKind.MARKDOWN)
        model.confirm()
        model.resolveDeleted(null)
        var s = model.state.value
        assertTrue(s.analysis != null && s.singleDocument)
        assertNull(s.deletedMatches)
        assertNull(s.result)
        model.cancel()
        s = model.state.value
        assertNull(s.analysis)
        assertFalse(s.singleDocument)
    }

    @Test
    fun aFailedSingleDocumentImportSaysWhyInItsDialog() = test {
        backend.stub { r ->
            when (r.call) {
                "POST /api/import/analyze" -> json(200, textAnalysis)
                else -> json(409, """{"error":"Another import is still running. Wait until it finishes, then try again.","code":"import_running"}""")
            }
        }
        val model = model()
        model.picked({ ByteArrayInputStream("# Walk".toByteArray()) }, "walk-notes.md", ImportKind.MARKDOWN)
        model.confirm()
        val s = model.state.value
        assertEquals("Another import is still running. Wait until it finishes, then try again.", s.error)
        assertTrue("the dialog stays open with the message", s.analysis != null)
        assertFalse(s.busy)
    }

    @Test
    fun whichFilesGetTheShortDialog() {
        listOf("a.md", "B.TXT", "c.docx", "d.pdf").forEach { assertTrue(it, ImportFiles.isSingleDocument(it)) }
        listOf("notes.zip", "old.doc", "x.json").forEach { assertFalse(it, ImportFiles.isSingleDocument(it)) }
    }

    @Test
    fun aZipOfMarkdownSendsNoWhoseWriting() = test {
        stub(analyze = { 200 to """{"files":[{"name":"a.md","content":"# a"}],"total_files":1,"total_tokens":2,"total_size":3,"errors":[]}""" })
        val model = model()
        model.picked({ ByteArrayInputStream(zipBytes(mapOf("a.md" to "# a"))) }, "notes.zip", ImportKind.MARKDOWN)
        assertTrue(backend.seen.single().body.contains("Content-Type: application/zip"))
        // A zip keeps the full dialog: nothing is confirmed until Confirm Import.
        assertTrue(model.state.value.analysis != null)
        assertFalse(model.state.value.singleDocument)
        assertFalse(calls.contains("POST /api/import/confirm"))
        model.confirm()
        val confirm = body("POST /api/import/confirm")!!
        assertNull(confirm["whose_writing"])
        assertEquals("chat", confirm["ai_usage"]?.jsonPrimitive?.content)
        assertEquals("separate_nodes", confirm["import_type"]?.jsonPrimitive?.content)
        assertEquals("modified", confirm["date_ordering"]?.jsonPrimitive?.content)
    }

    @Test
    fun aDocxGoesUpWithoutItsPictures() = test {
        stub(analyze = { 200 to """{"files":[{"name":"d.docx","content":"x","source_format":"docx"}],"total_files":1,"total_tokens":1,"total_size":1,"errors":[]}""" })
        val docx = zipBytes(mapOf("[Content_Types].xml" to "<Types/>", "word/document.xml" to "<w:document/>", "word/media/image1.png" to "PNGDATA"))
        val model = model()
        model.picked({ ByteArrayInputStream(docx) }, "d.docx", ImportKind.MARKDOWN)
        val sent = backend.seen.first { it.call == "POST /api/import/analyze" }.body
        assertTrue(sent.contains("filename=\"d.docx\""))
        assertTrue(sent.contains("Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document"))
        assertTrue(sent.contains("word/document.xml"))
        assertFalse("the picture is left out", sent.contains("word/media/image1.png"))
        assertTrue(workRoot.listFiles().isNullOrEmpty())
    }

    @Test
    fun aDocxWithoutPicturesOrNotAZipGoesAsItIs() {
        val dir = tmp.newFolder("docx")
        val plain = File(dir, "plain.docx").apply { writeBytes(zipBytes(mapOf("word/document.xml" to "<w:document/>"))) }
        assertNull(ImportFiles.docxWithoutMedia(plain, dir))
        val broken = File(dir, "broken.docx").apply { writeText("not a zip") }
        assertNull(ImportFiles.docxWithoutMedia(broken, dir))
        assertArrayEquals(arrayOf("broken.docx", "plain.docx"), dir.list()!!.sortedArray())
    }

    @Test
    fun aFileThatCannotBeReadSaysTheWebsSentence() = test {
        stub()
        val model = model()
        model.picked({ throw java.io.IOException("gone") }, "essay.pdf", ImportKind.MARKDOWN)
        assertEquals(ImportFiles.FILE_READ_MESSAGE, model.state.value.error)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun uploadErrorsAreTheWebsWords() = test {
        val cases = listOf(
            Triple("x.pdf", 400 to """{"error":"This PDF has no text layer."}""", "This PDF has no text layer."),
            Triple("x.pdf", 413 to "", "This file is too big to upload."),
            Triple("x.pdf", 504 to "", "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one."),
            Triple("x.docx", 504 to "", "Converting this document took too long. Try splitting it into smaller documents."),
            Triple("x.docx", 500 to "", "Something went wrong while reading this file. You can try again, or save the document again as .docx and upload that copy."),
            Triple("x.pdf", 500 to "", "Something went wrong while reading this PDF. You can try again, or save it again as a PDF (Print, then Save as PDF) and upload that copy."),
            Triple("x.zip", 502 to "", "Loore couldn't take the file just now. Please try again in a minute."),
            Triple("x.zip", 422 to "", "Error analyzing import file. Please try again."),
        )
        for ((name, answer, message) in cases) {
            stub(analyze = { answer })
            val model = model()
            model.picked({ ByteArrayInputStream("data".toByteArray()) }, name, ImportKind.MARKDOWN)
            assertEquals(name, message, model.state.value.error)
        }
    }

    @Test
    fun leftOutFilesAreOneLinePerMessage() {
        val analysis = ImportAnalysis(
            ImportKind.MARKDOWN,
            LooreJson.parseObject(
                """{"files":[],"errors":[{"name":"a.pdf","error":"PDFs inside a zip are not imported."},""" +
                    """{"name":"b.doc","error":"Old Word."},{"name":"c.pdf","error":"PDFs inside a zip are not imported."}]}""",
            ),
        )
        assertEquals(listOf("a.pdf, c.pdf: PDFs inside a zip are not imported.", "b.doc: Old Word."), analysis.leftOutLines)
    }
}
