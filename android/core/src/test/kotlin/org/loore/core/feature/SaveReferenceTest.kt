package org.loore.core.feature

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import java.io.ByteArrayInputStream

/**
 * Save a reference (Peter, 2026-12-11): the link (`POST
 * /api/external/save-link`) and the PDF someone else wrote (`/api/import/analyze`,
 * then `/api/import/confirm` with `whose_writing` `someone_else`). The stub
 * answers as the routes do, refusals included (backend/routes/external.py
 * `save_link` and import_data.py on train/2026-12-11-clipper-free-period).
 */
class SaveReferenceTest : StubbedAppTest() {
    @get:Rule
    val tmp = TemporaryFolder()

    private fun item(id: Int, source: String = "web_clip", preview: String = "Text") =
        """{"id":$id,"source":"$source","title":"Page $id","preview":"$preview","url":"https://example.com/$id"}"""

    private val listed = """{"items":[${item(1)},${item(2)}],"has_more":false}"""

    /** What the save-link route answers for a link, as the server does. */
    private var linkAnswer: (String) -> Pair<Int, String> = { _ ->
        201 to """{"created":true,"updated":false,"id":10,"source":"web_clip","text_missing":false,"item":${item(10)}}"""
    }

    private val pdfEntry =
        """{"name":"paper.pdf","filename_without_ext":"paper","content":"# Paper\n\nText","source_format":"pdf","pages":12,"chapters":3,""" +
            """"reference":{"title":"A Paper","author":"Ada","date":null,"truncated":false,"char_cap":99000}}"""
    private var analyzeAnswer: () -> Pair<Int, String> = { 200 to """{"files":[$pdfEntry],"total_files":1,"errors":[]}""" }
    private var confirmAnswer: () -> Pair<Int, String> =
        { 201 to """{"saved_as":"reference","reference_id":30,"created":1,"skipped":0,"truncated":false}""" }

    private fun stub() = backend.stub { r: Seen ->
        when (r.call) {
            "GET /api/external/items" -> json(200, listed)
            "GET /api/external/twitter/status" -> json(200, """{"configured":true,"connected":true,"revoked":false}""")
            "POST /api/external/save-link" -> {
                val url = r.json?.get("url")?.jsonPrimitive?.content.orEmpty()
                val (status, body) = linkAnswer(url)
                json(status, body)
            }
            "POST /api/import/analyze" -> {
                if (!r.body.contains("name=\"zip_file\"")) json(400, """{"error":"No zip_file provided"}""")
                else analyzeAnswer().let { (status, body) -> json(status, body) }
            }
            "POST /api/import/confirm" -> {
                val body = r.json
                val files = body?.get("files")?.jsonArray
                when {
                    body?.get("whose_writing")?.jsonPrimitive?.content !in setOf("mine", "someone_else") ->
                        json(400, """{"error":"Choose whose writing this is: yours, or someone else's."}""")
                    files?.size != 1 -> json(400, """{"error":"Save one PDF at a time as a reference."}""")
                    else -> confirmAnswer().let { (status, b) -> json(status, b) }
                }
            }
            else -> json(404, """{"error":"not found"}""")
        }
    }

    private suspend fun models(): Pair<ReferencesModel, SaveReferenceModel> {
        stub()
        val references = ReferencesModel(app, scope)
        references.fetch(1)
        return references to SaveReferenceModel(app, scope, references, tmp.newFolder("import"))
    }

    private fun lastToast() = app.toasts.toasts.value.lastOrNull()?.message

    // The link

    @Test
    fun aNewLinkIsSavedClosesTheSheetAndGoesOnTop() = test {
        val (references, save) = models()
        save.open()
        assertTrue(eventually { save.state.value.xConnected })
        save.linkChanged("  https://example.com/a  ")
        save.saveLink()!!.join()
        assertEquals("https://example.com/a", body("POST /api/external/save-link")?.get("url")?.jsonPrimitive?.content)
        assertNull("the sheet closed", save.state.value.sheet)
        assertEquals("", save.state.value.link)
        assertEquals(listOf(10, 1, 2), references.state.value.items.map { it.id })
        assertEquals(SaveFollowUp.Reveal(10), save.state.value.followUp)
        assertEquals("Saved", lastToast())
    }

    @Test
    fun theToastsSayWhatTheSaveCameTo() = test {
        val (_, save) = models()
        val cases = listOf(
            """{"created":true,"source":"twitter_bookmark","text_missing":true,"id":11,"item":${item(11, "twitter_bookmark", "")}}""" to
                "Saved the link. Loore could not read this tweet; open it to paste the text.",
            """{"created":true,"source":"web_clip","text_missing":true,"id":12,"item":${item(12, preview = "")}}""" to
                "Saved the link. Loore could not read this page; open it to paste the text.",
            """{"created":false,"updated":true,"id":1,"source":"web_clip","item":${item(1)}}""" to "Saved. The text is in now.",
            """{"created":false,"id":1,"source":"web_clip","text_missing":true,"item":${item(1, preview = "")}}""" to
                "Already in your references. Loore still could not read this page; open it to paste the text.",
            """{"created":false,"id":1,"source":"web_clip","item":${item(1)}}""" to "Already in your references",
        )
        for ((answer, toast) in cases) {
            linkAnswer = { (if (answer.contains("\"created\":true")) 201 else 200) to answer }
            save.open()
            save.linkChanged("https://example.com/x")
            save.saveLink()!!.join()
            assertEquals(toast, lastToast())
            save.followUpTaken()
        }
    }

    @Test
    fun aLinkSavedBeforeIsScrolledToWhenListedElseItsPageOpens() = test {
        val (references, save) = models()
        linkAnswer = { 200 to """{"created":false,"updated":true,"id":2,"source":"web_clip","item":${item(2, preview = "Now read")}}""" }
        save.open()
        save.linkChanged("https://example.com/2")
        save.saveLink()!!.join()
        assertEquals(SaveFollowUp.ScrollTo(2), save.state.value.followUp)
        assertEquals("Now read", references.state.value.items.first { it.id == 2 }.preview)
        save.followUpTaken()

        linkAnswer = { 200 to """{"created":false,"id":99,"source":"web_clip","item":${item(99)}}""" }
        save.open()
        save.linkChanged("https://example.com/99")
        save.saveLink()!!.join()
        assertEquals(SaveFollowUp.Open(99), save.state.value.followUp)
        assertEquals(listOf(1, 2), references.state.value.items.map { it.id })
    }

    /** A refusal stays under the field with the server's sentence, until the link changes; the sheet stays open. */
    @Test
    fun aRefusalStaysInTheSheet() = test {
        val (references, save) = models()
        val refusals = listOf(
            400 to """{"error":"This is not a link","code":"not_a_link"}""" to "This is not a link.",
            429 to """{"error":"You saved many links in the last hour. Try again later.","code":"too_many_saves"}""" to
                "You saved many links in the last hour. Try again later.",
            429 to """{"error":"A link is still being saved. Try again in a moment.","code":"save_in_progress"}""" to
                "A link is still being saved. Try again in a moment.",
        )
        save.open()
        val opened = save.state.value.sheet
        for ((answer, sentence) in refusals) {
            linkAnswer = { answer }
            save.linkChanged("not a link")
            save.saveLink()!!.join()
            assertEquals(sentence, save.state.value.linkRefusal)
            assertEquals(opened, save.state.value.sheet)
            assertEquals("not a link", save.state.value.link)
        }
        save.linkChanged("not a link!")
        assertNull("a changed link clears the refusal", save.state.value.linkRefusal)
        assertEquals(listOf(1, 2), references.state.value.items.map { it.id })
        assertNull(save.state.value.followUp)
    }

    @Test
    fun noAnswerSaysLooreCouldNotBeReached() = test {
        val (_, save) = models()
        backend.server.shutdown()
        save.open()
        save.linkChanged("https://example.com/a")
        save.saveLink()!!.join()
        assertEquals("Loore could not be reached. Try again.", save.state.value.linkRefusal)
    }

    /** An answer after its sheet was closed (and another opened): the card and the toast, no closing, no page; a refusal as a toast. */
    @Test
    fun aLateAnswerClosesNoSheetOpenedSince() = test {
        val (references, save) = models()
        save.open()
        save.linkChanged("https://example.com/a")
        val job = save.saveLink()!!
        save.close()
        save.open()
        val reopened = save.state.value.sheet
        job.join()
        assertEquals(reopened, save.state.value.sheet)
        assertEquals(10, references.state.value.items.first().id)
        assertEquals("Saved", lastToast())

        linkAnswer = { 200 to """{"created":false,"id":2,"source":"web_clip","item":${item(2)}}""" }
        save.linkChanged("https://example.com/2")
        val second = save.saveLink()!!
        save.close()
        second.join()
        assertNull("no page opens for a late answer", save.state.value.followUp)

        linkAnswer = { 400 to """{"error":"Loore saves only public addresses","code":"not_public"}""" }
        save.open()
        save.linkChanged("http://10.0.0.1/")
        val third = save.saveLink()!!
        save.close()
        third.join()
        assertNull(save.state.value.linkRefusal)
        assertEquals("Could not save the link. Loore saves only public addresses.", lastToast())
    }

    // A PDF someone else wrote

    private fun pdf(bytes: ByteArray = "%PDF-1.7 test".toByteArray()) = { ByteArrayInputStream(bytes) }

    @Test
    fun onlyAPdfIsSent() = test {
        val (_, save) = models()
        save.open()
        assertNull(save.pdfPicked(pdf(), "notes.docx"))
        assertEquals("Choose a PDF file.", save.state.value.pdfError)
        assertFalse(calls.contains("POST /api/import/analyze"))
    }

    @Test
    fun aPdfIsReadThenSavedAsAReference() = test {
        val (references, save) = models()
        save.open()
        save.pdfPicked(pdf(), "paper.PDF")!!.join()
        val sent = backend.seen.last { it.call == "POST /api/import/analyze" }.body
        assertTrue(sent.contains("name=\"zip_file\"; filename=\"paper.PDF\""))
        assertTrue(sent.contains("Content-Type: application/pdf"))
        val analysis = save.state.value.pdf!!
        assertEquals("“A Paper” by Ada, 12 pages, 3 chapters from its bookmarks.", analysis.summary)
        assertNull(save.state.value.pdfStage)

        save.savePdf()!!.join()
        val confirm = body("POST /api/import/confirm")!!
        assertEquals("someone_else", confirm["whose_writing"]?.jsonPrimitive?.content)
        assertEquals("private", confirm["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("separate_nodes", confirm["import_type"]?.jsonPrimitive?.content)
        assertEquals("modified", confirm["date_ordering"]?.jsonPrimitive?.content)
        assertEquals("pdf", (confirm["files"]!!.jsonArray.single() as JsonObject)["source_format"]?.jsonPrimitive?.content)
        assertEquals("Saved", lastToast())
        assertNull("the sheet closed", save.state.value.sheet)
        // The list reads its newest page again, where the new reference is.
        assertTrue(eventually { calls.count { it == "GET /api/external/items" } == 2 })
        assertEquals(listOf(1, 2), references.state.value.items.map { it.id })
    }

    @Test
    fun aLongPdfSaysOnlyItsBeginningWasSaved() = test {
        val (_, save) = models()
        analyzeAnswer = {
            200 to """{"files":[${pdfEntry.replace("\"truncated\":false", "\"truncated\":true")}]}"""
        }
        confirmAnswer = { 201 to """{"reference_id":31,"created":1,"truncated":true}""" }
        save.open()
        save.pdfPicked(pdf(), "book.pdf")!!.join()
        assertTrue(save.state.value.pdf!!.summary.endsWith(
            "This PDF is longer than a reference holds: only the first 99,000 characters are saved.",
        ))
        save.savePdf()!!.join()
        assertEquals("Saved. The PDF was longer than a reference holds, so only its beginning was saved.", lastToast())
    }

    @Test
    fun aPdfSavedBeforeIsScrolledToOrOpened() = test {
        val (_, save) = models()
        confirmAnswer = { 200 to """{"reference_id":2,"created":0,"skipped":1,"truncated":false}""" }
        save.open()
        save.pdfPicked(pdf(), "paper.pdf")!!.join()
        save.savePdf()!!.join()
        assertEquals("Already in your references", lastToast())
        assertEquals(SaveFollowUp.ScrollTo(2), save.state.value.followUp)
    }

    @Test
    fun analyzeRefusalsSayWhy() = test {
        val (_, save) = models()
        save.open()
        val cases = listOf(
            (400 to """{"error":"This PDF has no text layer."}""") to "This PDF has no text layer.",
            (413 to "") to "This file is too big to upload.",
            (504 to "") to "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one.",
            (200 to """{"files":[],"errors":[]}""") to "Loore could not read a PDF from this file.",
        )
        for ((answer, message) in cases) {
            analyzeAnswer = { answer }
            save.pdfPicked(pdf(), "paper.pdf")!!.join()
            assertEquals(message, save.state.value.pdfError)
            assertNull(save.state.value.pdf)
        }
    }

    /** A confirm refusal stays in the sheet; one after the sheet was closed is a toast. */
    @Test
    fun aPdfRefusalStaysOrIsAToastAfterTheSheetClosed() = test {
        val (_, save) = models()
        confirmAnswer = { 400 to """{"error":"This PDF has no text to save."}""" }
        save.open()
        save.pdfPicked(pdf(), "paper.pdf")!!.join()
        save.savePdf()!!.join()
        assertEquals("This PDF has no text to save.", save.state.value.pdfError)
        assertNotNull(save.state.value.sheet)

        save.cancelPdf()
        assertNull(save.state.value.pdfError)
        save.pdfPicked(pdf(), "paper.pdf")!!.join()
        val late = save.savePdf()!!
        save.close()
        late.join()
        assertEquals("Could not save the PDF. This PDF has no text to save.", lastToast())
    }

    @Test
    fun aPdfReadButNotSavedGoesWithTheSheetTheLinkStays() = test {
        val (_, save) = models()
        save.open()
        save.linkChanged("https://example.com/typed")
        save.pdfPicked(pdf(), "paper.pdf")!!.join()
        save.close()
        save.open()
        assertNull(save.state.value.pdf)
        assertEquals("https://example.com/typed", save.state.value.link)
        assertFalse(calls.contains("POST /api/import/confirm"))
    }

    /**
     * Peter, 2026-12-16: "The dialog should open with the menu collapsed. The
     * choose a pdf should be part of the collapsed menu". The plus and a shared
     * link open "Add from other sources" closed every time; an arrival for a
     * source or the PDF part opens it at that part, which is brought into view once.
     */
    @Test
    fun thePlusOpensTheSourcesClosedAndAnArrivalOpensThemAtItsPart() = test {
        val (_, save) = models()
        save.open()
        assertFalse(save.state.value.sourcesOpen)
        save.toggleSources()
        assertTrue(save.state.value.sourcesOpen)
        save.close()
        assertFalse(save.state.value.sourcesOpen)
        save.open()
        assertFalse("closed again at the next plus", save.state.value.sourcesOpen)
        save.toggleSources()
        save.open("https://example.com/shared")
        assertFalse("a shared link: closed, field filled", save.state.value.sourcesOpen)
        assertEquals("https://example.com/shared", save.state.value.link)
        save.close()

        save.openSources("x-bookmarks")
        assertNotNull(save.state.value.sheet)
        assertTrue(save.state.value.sourcesOpen)
        assertEquals("x-bookmarks", save.state.value.sourcesTarget)
        assertEquals("the typed link stays", "https://example.com/shared", save.state.value.link)
        save.sourcesTargetShown()
        assertNull(save.state.value.sourcesTarget)
        assertTrue(save.state.value.sourcesOpen)
        save.toggleSources()
        assertFalse(save.state.value.sourcesOpen)
        save.close()

        // The empty list's first link: open, at the sheet's top.
        save.openSources()
        assertTrue(save.state.value.sourcesOpen)
        assertNull(save.state.value.sourcesTarget)
        save.close()
        assertNull(save.state.value.sourcesTarget)

        // Which addresses open it.
        for (anchor in listOf("sources", "x-bookmarks", "clipper", "pdf")) assertTrue(anchor, ReferencesCopy.opensSources(anchor))
        for (anchor in listOf(null, "", "own-tweets", "references")) assertFalse("$anchor", ReferencesCopy.opensSources(anchor))
    }
}
