package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import okhttp3.RequestBody
import okio.Buffer
import okio.BufferedSink
import okio.ForwardingSink
import okio.buffer
import org.loore.core.json.bool
import org.loore.core.json.flexibleInt
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.io.File
import java.io.InputStream
import java.util.Locale

/**
 * "Save a reference", the sheet the References plus opens (Peter,
 * 2026-12-11; web `SaveReferenceModal`, `SaveLinkField`, `PdfReferenceUpload`;
 * iPhone `SaveLink.swift`): a link Loore opens and keeps as a reference
 * (`POST /api/external/save-link`), or a PDF someone else wrote (`POST
 * /api/import/analyze`, then `POST /api/import/confirm` with `whose_writing`
 * `someone_else`). The words are the web's. The PDF part is inside the
 * sheet's "Add from other sources", before the source cards (Peter,
 * 2026-12-16: "The choose a pdf should be part of the collapsed menu").
 *
 * Each opening of the sheet has its own number: an answer that arrives after
 * its sheet was closed (or closed and opened again) still puts a new card on
 * the list and its toast on screen, but closes no sheet opened since and opens
 * no page; a late refusal is a toast.
 */
object SaveLinkCopy {
    const val TITLE = "Save a reference"
    const val PLACEHOLDER = "Paste a link"
    const val SAVED = "Saved"
    const val ALREADY_SAVED = "Already in your references"
    const val TEXT_FILLED_IN = "Saved. The text is in now."
    const val UNREACHABLE = "Loore could not be reached. Try again."
    const val X_BOOKMARKS_NOTE = "For tweets, bookmarking on X also works: bookmarks come in every night."
    const val PDF_LINE = "Or save a PDF someone else wrote, such as a paper or a book. A PDF you wrote belongs on the Import page."
    const val PDF_LINE_LINK = "Import page"

    /**
     * An empty References list (web `references-empty`). The sources are in
     * this sheet now, not below the line (Peter, 2026-12-16), so the second
     * part is a link too; both open the sheet with "Add from other sources"
     * open.
     */
    const val EMPTY = "Nothing saved yet. Save a link or a PDF, or add references from other sources."
    /** Follows [EMPTY] only while the user payload's `clipper_web_store_url` is not empty; plain text on a phone. */
    const val EMPTY_CLIPPER = "On a computer, the Loore Clipper for Chrome saves the page you are reading with one key press."
    const val EMPTY_SAVE_LINK = "Save a link or a PDF"
    const val EMPTY_SOURCES_LINK = "add references from other sources"

    /**
     * With the account's External references switch off (web
     * `REFERENCES_OFF_*`, the first-visit stories, 2026-12-14): what is saved
     * is kept, and nothing else said that Loore leaves it out of its searches
     * until the switch is on. "Account" opens Account.
     */
    const val REFERENCES_OFF_BEFORE = "External references are off. What you save here is kept, and Loore " +
        "searches and quotes it only after you turn them on in "
    const val REFERENCES_OFF_LINK = "Account"
    const val REFERENCES_OFF_AFTER = "."

    /** Only where the switch exists (`external_content_available`) and is off (web `referencesOff`). */
    fun referencesOff(user: CurrentUser?): Boolean =
        user != null && user.externalContentAvailable && !user.externalContentEnabled

    private val TWEET_SOURCES = setOf("twitter_bookmark", "twitter_like", "community_archive")

    fun isTweet(source: String?) = source in TWEET_SOURCES
    private fun what(tweet: Boolean) = if (tweet) "tweet" else "page"
    fun savedWithoutText(tweet: Boolean) = "Saved the link. Loore could not read this ${what(tweet)}; open it to paste the text."
    fun stillWithoutText(tweet: Boolean) =
        "Already in your references. Loore still could not read this ${what(tweet)}; open it to paste the text."

    /** A refusal that arrived after the sheet was closed (web `linkNotSavedMessage`). */
    fun linkNotSaved(reason: String) = "Could not save the link. $reason"

    /** The server's words as a sentence. */
    fun sentence(text: String): String {
        val t = JsText.trim(text)
        return if (t.isNotEmpty() && t.last() in ".!?") t else "$t."
    }
}

/** The References page's words (web `ReferencesPage`, #870 and the plus). */
object ReferencesCopy {
    /**
     * What a reference is, and where the person's own writing goes (Peter,
     * 2026-12-10). On a phone the search icon is named. Shown by the "?"
     * beside the References heading, not on the page (Peter, 2026-12-16).
     */
    const val INTRO_LEAD = "A reference is something written by someone else that you save here, such as a web page, a tweet " +
        "or a PDF. You can read and search it next to your own writing (the search icon above), and it stays out of your " +
        "profile. For your own writing, use the "
    const val INTRO_LINK = "Import page"
    const val INTRO_TAIL = "."

    /** The "?" beside the References heading that shows the intro (its accessible name). */
    const val INFO = "What is a reference?"

    /** The disclosure in "Save a reference" that holds the PDF part and the source cards (Peter, 2026-12-16). */
    const val SOURCES = "Add from other sources"
    const val SEARCH = "Search your references"

    /** The anchors that open "Add from other sources" at one of its parts (web `SOURCE_ANCHORS`). */
    val SOURCE_ANCHORS = setOf("sources", "x-bookmarks", "clipper")

    /** `/references#pdf` (Import's PDF sentence, web `PDF_ANCHOR`): the PDF part, inside "Add from other sources". */
    const val PDF_ANCHOR = "pdf"

    /** An address that opens "Save a reference" with "Add from other sources" open, at the part it names. */
    fun opensSources(anchor: String?): Boolean = anchor == PDF_ANCHOR || anchor in SOURCE_ANCHORS

    /**
     * How this phone saves a web page to References, in place of the Chrome
     * clipper's install card (the iPhone's "Save from Safari or another app",
     * the Beta walk of 2026-12-12): Loore in Android's share sheet (the web's
     * share target, A.162), which opens "Save a reference" with the link filled
     * in and saves nothing before Save. The iPhone's first and last sentences,
     * with Chrome for Safari; the middle one says what Android's share does.
     */
    const val SHARE_SHEET_TITLE = "Save from Chrome or another app"
    const val SHARE_SHEET_TEXT = "In Chrome or any app that shares a link, tap Share, then Loore. References opens with " +
        "“Save a reference” and the link filled in; nothing is saved before you press Save. Saved pages are references, " +
        "not your writing: they are searchable and quotable, and never enter your profile."
    /** Tokens made for the Chrome clipper on a computer stay revocable here (the iPhone's label). */
    const val CLIPPER_TOKENS_LABEL = "Chrome clipper tokens"

    /** The Import page's intro (web `ImportPage`, Peter, 2026-12-10): the person's own writing only. */
    const val IMPORT_INTRO_LEAD = "Bring in what you wrote elsewhere: notes, journals, documents you wrote, your tweets and " +
        "your conversations with ChatGPT or Claude. Everything imported here becomes your entries, and Loore treats it as " +
        "written by you (in imported conversations, the AI's replies stay AI replies). For things written by someone else, use "
    const val IMPORT_INTRO_LINK = "References"
    const val IMPORT_INTRO_TAIL = "."
}

object PdfReferenceCopy {
    const val CHOOSE = "Choose a PDF"
    const val READING = "Reading the PDF…"
    const val SAVE = "Save as a reference"
    const val NOT_A_PDF = "Choose a PDF file."
    const val NO_PDF_TEXT = "Loore could not read a PDF from this file."
    const val TRUNCATED_SAVED = "Saved. The PDF was longer than a reference holds, so only its beginning was saved."
    const val SAVE_FAILED = "Could not save the PDF. Please try again."
    const val FILE_READ = ImportFiles.FILE_READ_MESSAGE
    const val TOO_BIG = "This file is too big to upload."

    fun uploading(percent: Int?) = if (percent != null) "Uploading… $percent %" else "Uploading…"

    /** A refusal that arrived after the sheet was closed (web `pdfNotSavedMessage`). */
    fun notSaved(reason: String): String = if (reason == SAVE_FAILED) reason else "Could not save the PDF. ${SaveLinkCopy.sentence(reason)}"

    /** The web's `describeAnalyzeError` for a PDF: the server's own text wins. */
    fun analyzeError(error: ApiError): String = ImportFiles.documentAnalyzeMessage(error, pdf = true)
}

/** `POST /api/external/save-link`'s answer: 201 new, 200 already saved. */
data class SaveLinkAnswer(
    val created: Boolean,
    val updated: Boolean,
    val id: Int?,
    val source: String?,
    /** The saved reference has no text: Loore could not read the page. */
    val textMissing: Boolean,
    val item: ExternalItem?,
) {
    companion object {
        fun from(o: JsonObject) = SaveLinkAnswer(
            created = o.bool("created", false),
            updated = o.bool("updated", false),
            id = o.flexibleInt("id"),
            source = o.string("source"),
            textMissing = o.bool("text_missing", false),
            item = o.obj("item")?.let { runCatching { ExternalItem.from(it) }.getOrNull() },
        )
    }

    /** The toast and its seconds (web `saveToast`). */
    val toast: Pair<String, Double>
        get() {
            val tweet = SaveLinkCopy.isTweet(source)
            return when {
                created && textMissing -> SaveLinkCopy.savedWithoutText(tweet) to 6.0
                created -> SaveLinkCopy.SAVED to 3.0
                textMissing -> SaveLinkCopy.stillWithoutText(tweet) to 6.0
                updated -> SaveLinkCopy.TEXT_FILLED_IN to 3.0
                else -> SaveLinkCopy.ALREADY_SAVED to 3.0
            }
        }
}

/** What `/api/import/analyze` read of a PDF: the summary line and the entry the confirm sends back. */
data class PdfAnalysis(
    val entry: JsonObject,
    val title: String,
    val author: String?,
    val pages: Int,
    val chapters: Int,
    val truncated: Boolean,
    val charCap: Int,
) {
    /** "“Title” by Author, 12 pages, 3 chapters from its bookmarks." (web `PdfReferenceUpload`). */
    val summary: String
        get() = buildString {
            append("“$title”")
            if (!author.isNullOrEmpty()) append(" by $author")
            append(", $pages page${if (pages == 1) "" else "s"}")
            if (chapters > 0) append(", $chapters chapters from its bookmarks")
            append(".")
            if (truncated) append(" This PDF is longer than a reference holds: only the first ${JsText.localeNumber(charCap)} characters are saved.")
        }

    companion object {
        /** The first PDF entry of an analyze answer, or null. */
        fun from(answer: JsonObject): PdfAnalysis? {
            val entry = answer.objects("files").firstOrNull { it.string("source_format") == "pdf" } ?: return null
            val ref = entry.obj("reference")
            return PdfAnalysis(
                entry = entry,
                title = ref?.string("title")?.takeIf { it.isNotEmpty() } ?: entry.string("filename_without_ext", ""),
                author = ref?.string("author"),
                pages = entry.int("pages", 0),
                chapters = entry.int("chapters", 0),
                truncated = ref?.bool("truncated", false) ?: false,
                charCap = ref?.int("char_cap", 0) ?: 0,
            )
        }
    }
}

/** The References list's step after a save, taken by the screen once. */
sealed interface SaveFollowUp {
    /** A new card on top: brought into view. */
    data class Reveal(val id: Int) : SaveFollowUp

    /** A listed card saved before: scrolled to. */
    data class ScrollTo(val id: Int) : SaveFollowUp

    /** Saved before and not in the loaded pages: its page opens. */
    data class Open(val id: Int) : SaveFollowUp
}

/**
 * The sheet's state and its two saves. Kept for the sign-in session with the
 * References list's model ([references]), so a rotation keeps the typed link,
 * a refusal and a PDF read, and a save answers into the same list.
 */
class SaveReferenceModel(
    private val app: AppState,
    private val scope: CoroutineScope,
    private val references: ReferencesModel,
    /** `cacheDir/import`: the picked PDF's copy, deleted when its upload ends (and at launch and sign-out). */
    private val workRoot: File,
) {
    enum class PdfStage { UPLOADING, READING, SAVING }

    data class State(
        /** The open sheet's number; null while closed. */
        val sheet: Int? = null,
        val link: String = "",
        val linkSaving: Boolean = false,
        /** Why the last link was not saved; shown until the link changes. */
        val linkRefusal: String? = null,
        /** X bookmarks connected: the note under the field. */
        val xConnected: Boolean = false,
        val pdfStage: PdfStage? = null,
        val pdfPercent: Int? = null,
        val pdf: PdfAnalysis? = null,
        val pdfError: String? = null,
        val followUp: SaveFollowUp? = null,
        /** "Add from other sources" (the PDF part and the source cards) is open. */
        val sourcesOpen: Boolean = false,
        /**
         * The part of "Add from other sources" an arrival asked for (`sources`,
         * `pdf`, `x-bookmarks`, `clipper`): brought into view once, then null.
         */
        val sourcesTarget: String? = null,
    ) {
        val canSaveLink: Boolean get() = !linkSaving && JsText.trim(link).isNotEmpty()
        val pdfBusy: Boolean get() = pdfStage != null
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    private var openings = 0
    private var pdfJob: Job? = null

    /**
     * The plus, or a link shared into the app: the sheet with "Add from other
     * sources" closed, every time, and a link typed earlier and not saved
     * still in it ([link] replaces it).
     */
    fun open(link: String? = null) = show(link, sources = false, target = null)

    /**
     * An arrival to use a source (an address with [ReferencesCopy.opensSources],
     * the empty list's links): the sheet with "Add from other sources" open
     * and [target] brought into view; null shows the sheet's top.
     */
    fun openSources(target: String? = null) = show(null, sources = true, target = target)

    /** The disclosure row: "Add from other sources" opens or closes. */
    fun toggleSources() = _state.update { it.copy(sourcesOpen = !it.sourcesOpen, sourcesTarget = null) }

    /** The sheet brought [State.sourcesTarget] into view. */
    fun sourcesTargetShown() = _state.update { it.copy(sourcesTarget = null) }

    private fun show(link: String?, sources: Boolean, target: String?) {
        openings += 1
        _state.update { s ->
            s.copy(
                sheet = openings, link = link ?: s.link, linkRefusal = if (link != null) null else s.linkRefusal,
                sourcesOpen = sources, sourcesTarget = target,
            )
        }
        scope.launch {
            val x = try {
                app.api.get(ApiPath.TWITTER_STATUS, read = TwitterSyncStatus::from)
            } catch (e: ApiError) {
                null
            }
            _state.update { it.copy(xConnected = x?.connected == true && !x.revoked) }
        }
    }

    /** Close, Back or a swipe: a PDF read but not saved goes with it; a typed link stays. */
    fun close() {
        pdfJob?.cancel()
        pdfJob = null
        _state.update {
            it.copy(sheet = null, pdf = null, pdfError = null, pdfStage = null, pdfPercent = null, sourcesOpen = false, sourcesTarget = null)
        }
    }

    fun linkChanged(value: String) = _state.update { if (it.linkSaving) it else it.copy(link = value, linkRefusal = null) }

    /** The screen took the follow-up. */
    fun followUpTaken() = _state.update { it.copy(followUp = null) }

    /** True when sheet [id] is the one open: it closes. */
    private fun closeIfOpen(id: Int?): Boolean {
        if (id == null || _state.value.sheet != id) return false
        close()
        return true
    }

    // The link

    fun saveLink(): Job? {
        val s = _state.value
        if (!s.canSaveLink) return null
        val id = s.sheet
        val url = JsText.trim(s.link)
        _state.update { it.copy(linkSaving = true, linkRefusal = null) }
        return scope.launch {
            try {
                val answer = app.api.post(ApiPath.SAVE_LINK, buildJsonObject { put("url", url) }, SaveLinkAnswer::from)
                _state.update { it.copy(link = "", linkSaving = false) }
                linkSaved(answer, id)
            } catch (e: CancellationException) {
                _state.update { it.copy(linkSaving = false) }
                throw e
            } catch (e: ApiError) {
                val reason = SaveLinkCopy.sentence(e.serverMessage ?: SaveLinkCopy.UNREACHABLE)
                if (id != null && _state.value.sheet == id) {
                    _state.update { it.copy(linkSaving = false, linkRefusal = reason) }
                } else {
                    _state.update { it.copy(linkSaving = false) }
                    app.toasts.show(SaveLinkCopy.linkNotSaved(reason), 6.0)
                }
            }
        }
    }

    private fun linkSaved(answer: SaveLinkAnswer, id: Int?) {
        val (toast, seconds) = answer.toast
        app.toasts.show(toast, seconds)
        val item = answer.item
        if (answer.created) {
            val closed = closeIfOpen(id)
            if (item != null) {
                references.putOnTop(item)
                if (closed) _state.update { it.copy(followUp = SaveFollowUp.Reveal(item.id)) }
            } else {
                references.refresh()
            }
            app.signals.postReferencesChanged()
            return
        }
        val savedId = answer.id ?: item?.id
        if (closeIfOpen(id) && savedId != null) {
            alreadySaved(savedId, item)
        } else if (item != null) {
            references.replace(item)
        }
    }

    /** Saved before: its card takes the answer's copy and is scrolled to when listed, else its page opens. */
    private fun alreadySaved(id: Int, item: ExternalItem?) {
        val listed = references.state.value.items.any { it.id == id }
        if (listed) {
            item?.let(references::replace)
            _state.update { it.copy(followUp = SaveFollowUp.ScrollTo(id)) }
        } else {
            _state.update { it.copy(followUp = SaveFollowUp.Open(id)) }
        }
    }

    // A PDF someone else wrote

    /** The system picker answered with a file ([open] reads it). Only a `.pdf` is sent. */
    fun pdfPicked(open: () -> InputStream, displayName: String?): Job? {
        if (_state.value.pdfBusy) return null
        val id = _state.value.sheet
        _state.update { it.copy(pdfError = null, pdf = null) }
        val name = ImportFiles.safeName(displayName, fallback = "document.pdf")
        if (!name.lowercase(Locale.ROOT).endsWith(".pdf")) {
            _state.update { it.copy(pdfError = PdfReferenceCopy.NOT_A_PDF) }
            return null
        }
        _state.update { it.copy(pdfStage = PdfStage.UPLOADING, pdfPercent = 0) }
        return scope.launch {
            val directory = try {
                withContext(Dispatchers.IO) { ImportFiles.workDirectory(workRoot) }
            } catch (e: java.io.IOException) {
                pdfFailed(id, PdfReferenceCopy.FILE_READ)
                return@launch
            }
            try {
                analyze(open, name, directory, id)
            } finally {
                withContext(Dispatchers.IO + NonCancellable) { directory.deleteRecursively() }
            }
        }.also { pdfJob = it }
    }

    private suspend fun analyze(open: () -> InputStream, name: String, directory: File, id: Int?) {
        val copy = try {
            withContext(Dispatchers.IO) {
                val job = coroutineContext[Job]
                ImportFiles.copyPicked(open(), directory, name, ImportFiles.UPLOAD_LIMIT) { job?.ensureActive() }
            }
        } catch (e: ImportFiles.FailureException) {
            pdfFailed(id, PdfReferenceCopy.TOO_BIG)
            return
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            pdfFailed(id, PdfReferenceCopy.FILE_READ)
            return
        }
        val body = ProgressRequestBody(ImportFiles.multipartBody("zip_file", "application/pdf", listOf(name to copy))) { sent, total ->
            if (total <= 0) return@ProgressRequestBody
            val percent = (sent * 100 / total).toInt().coerceIn(0, 100)
            _state.update { s ->
                if (s.pdfStage == PdfStage.UPLOADING) {
                    s.copy(pdfPercent = percent, pdfStage = if (sent >= total) PdfStage.READING else PdfStage.UPLOADING)
                } else {
                    s
                }
            }
        }
        try {
            val response = app.api.upload(ApiRequest("POST", ApiPath.IMPORT_MARKDOWN_ANALYZE, timeoutSeconds = ANALYZE_TIMEOUT), body)
            val answer = app.api.decode(response.body, ApiPath.IMPORT_MARKDOWN_ANALYZE) { it }
            if (id != null && _state.value.sheet != id) return
            val analysis = PdfAnalysis.from(answer)
            _state.update {
                if (analysis != null) {
                    it.copy(pdf = analysis, pdfStage = null, pdfPercent = null)
                } else {
                    it.copy(pdfError = PdfReferenceCopy.NO_PDF_TEXT, pdfStage = null, pdfPercent = null)
                }
            }
        } catch (e: ApiError) {
            pdfFailed(id, PdfReferenceCopy.analyzeError(e))
        }
    }

    private fun pdfFailed(id: Int?, message: String) {
        // A sheet closed meanwhile shows nothing of a read it no longer holds.
        if (id != null && _state.value.sheet != id) return
        _state.update { it.copy(pdfError = message, pdfStage = null, pdfPercent = null) }
    }

    /** "Cancel" under the summary: the PDF read is dropped, nothing is saved. */
    fun cancelPdf() = _state.update { if (it.pdfBusy) it else it.copy(pdf = null, pdfError = null) }

    /** "Save as a reference": `POST /api/import/confirm` with `whose_writing` `someone_else`, never as the person's entries. */
    fun savePdf(): Job? {
        val s = _state.value
        val pdf = s.pdf ?: return null
        if (s.pdfBusy) return null
        val id = s.sheet
        _state.update { it.copy(pdfStage = PdfStage.SAVING, pdfError = null) }
        return scope.launch {
            val body = buildJsonObject {
                put("files", JsonArray(listOf(pdf.entry)))
                put("import_type", "separate_nodes")
                put("date_ordering", "modified")
                put("privacy_level", "private")
                put("whose_writing", "someone_else")
            }
            try {
                val answer = app.api.send(
                    ApiRequest.json("POST", ApiPath.IMPORT_MARKDOWN_CONFIRM, body).copy(timeoutSeconds = CONFIRM_TIMEOUT),
                ) { it }
                _state.update { it.copy(pdf = null, pdfStage = null) }
                pdfSaved(answer, id)
            } catch (e: CancellationException) {
                _state.update { it.copy(pdfStage = null) }
                throw e
            } catch (e: ApiError) {
                val reason = e.serverMessage ?: PdfReferenceCopy.SAVE_FAILED
                if (id != null && _state.value.sheet == id) {
                    _state.update { it.copy(pdfStage = null, pdfError = reason) }
                } else {
                    _state.update { it.copy(pdfStage = null) }
                    app.toasts.show(PdfReferenceCopy.notSaved(reason), 6.0)
                }
            }
        }
    }

    private fun pdfSaved(answer: JsonObject, id: Int?) {
        val created = when (val c = answer["created"]) {
            is JsonPrimitive -> c.booleanOrNull ?: ((c.intOrNull ?: 0) > 0)
            else -> false
        }
        val referenceId = answer.flexibleInt("reference_id")
        if (created) {
            val truncated = answer.bool("truncated", false)
            app.toasts.show(if (truncated) PdfReferenceCopy.TRUNCATED_SAVED else SaveLinkCopy.SAVED, if (truncated) 6.0 else 3.0)
            closeIfOpen(id)
            // A new PDF's card comes with the newest page.
            references.refresh()
            app.signals.postReferencesChanged()
            return
        }
        app.toasts.show(SaveLinkCopy.ALREADY_SAVED, 3.0)
        if (closeIfOpen(id) && referenceId != null) alreadySaved(referenceId, null)
    }

    companion object {
        const val ANALYZE_TIMEOUT: Long = 300
        const val CONFIRM_TIMEOUT: Long = 90
    }
}

/** A request body that reports the bytes written so far (the PDF's "Uploading… N %"). */
class ProgressRequestBody(private val inner: RequestBody, private val onProgress: (sent: Long, total: Long) -> Unit) : RequestBody() {
    override fun contentType() = inner.contentType()
    override fun contentLength() = inner.contentLength()

    override fun writeTo(sink: BufferedSink) {
        val total = contentLength()
        val counting = object : ForwardingSink(sink) {
            var sent = 0L
            override fun write(source: Buffer, byteCount: Long) {
                super.write(source, byteCount)
                sent += byteCount
                onProgress(sent, total)
            }
        }
        val buffered = counting.buffer()
        inner.writeTo(buffered)
        buffered.flush()
    }
}
