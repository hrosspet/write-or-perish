package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.encodeToStream
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.asRequestBody
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.intValue
import org.loore.core.json.obj
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.model.AIUsage
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.io.File
import java.io.IOException
import java.io.InputStream

/**
 * The four archive importers (web `ImportData`, port of `ImportKind`), and
 * the person's own tweets from the Community Archive (A.184), which needs no
 * file: the server reads the account's own X account.
 */
enum class ImportKind(val raw: String) {
    CLAUDE("claude"),
    CHATGPT("chatgpt"),
    MARKDOWN("markdown"),
    TWITTER("twitter"),
    COMMUNITY_ARCHIVE("community_archive");

    /**
     * What the system picker offers: zips, and for the Markdown importer also
     * one Markdown or text file, a Word document (.docx, and a .doc to say it
     * can't be imported) and a PDF, as the web's
     * `accept=".zip,.md,.txt,.docx,.doc,.pdf"` (`NOTES_IMPORT_ACCEPT`).
     */
    val pickerTypes: Array<String>
        get() = if (this == MARKDOWN) ZIP_TYPES + TEXT_TYPES + DOCUMENT_TYPES else ZIP_TYPES

    /** Tweets: the X archive's dialog (Include replies, one node per tweet). */
    val isTweets: Boolean get() = this == TWITTER || this == COMMUNITY_ARCHIVE

    val buttonTitle: String
        get() = when (this) {
            CLAUDE -> "Import Claude"
            CHATGPT -> "Import ChatGPT"
            // A .zip of Markdown, one Markdown or text file, a Word document or a
            // PDF (web, 2026-12-11; one .md or .txt since the Beta walk).
            MARKDOWN -> "Import Markdown, Word (.docx) or PDF"
            TWITTER -> "Import Tweets"
            COMMUNITY_ARCHIVE -> OwnTweets.BUTTON
        }

    val analyzePath: String
        get() = when (this) {
            CLAUDE -> ApiPath.IMPORT_CLAUDE_ANALYZE
            CHATGPT -> ApiPath.IMPORT_CHATGPT_ANALYZE
            MARKDOWN -> ApiPath.IMPORT_MARKDOWN_ANALYZE
            TWITTER -> ApiPath.IMPORT_TWITTER_ANALYZE
            COMMUNITY_ARCHIVE -> ApiPath.IMPORT_COMMUNITY_ARCHIVE_ANALYZE
        }

    val confirmPath: String
        get() = when (this) {
            CLAUDE -> ApiPath.IMPORT_CLAUDE_CONFIRM
            CHATGPT -> ApiPath.IMPORT_CHATGPT_CONFIRM
            MARKDOWN -> ApiPath.IMPORT_MARKDOWN_CONFIRM
            TWITTER -> ApiPath.IMPORT_TWITTER_CONFIRM
            COMMUNITY_ARCHIVE -> ApiPath.IMPORT_COMMUNITY_ARCHIVE_CONFIRM
        }

    /** The web's fallback analyze error per importer. */
    val analyzeError: String
        get() = when (this) {
            CLAUDE -> "Error analyzing Claude export. Please try again."
            CHATGPT -> "Error analyzing ChatGPT export. Please try again."
            MARKDOWN -> "Error analyzing import file. Please try again."
            TWITTER -> "Error analyzing Twitter export. Please try again."
            COMMUNITY_ARCHIVE -> OwnTweets.FETCH_FAILED
        }

    val confirmError: String
        get() = when (this) {
            CLAUDE -> "Error importing Claude data. Please try again."
            CHATGPT -> "Error importing ChatGPT data. Please try again."
            MARKDOWN -> "Error importing data. Please try again."
            TWITTER, COMMUNITY_ARCHIVE -> "Error importing Twitter data. Please try again."
        }

    /** Claude and ChatGPT: the app extracts the conversations and uploads those, not the zip. */
    val extractsConversations: Boolean get() = this == CLAUDE || this == CHATGPT

    /** "Confirm Import" / "Confirm Claude Import" / … */
    val confirmTitle: String
        get() = when (this) {
            MARKDOWN -> "Confirm Import"
            CLAUDE -> "Confirm Claude Import"
            CHATGPT -> "Confirm ChatGPT Import"
            TWITTER, COMMUNITY_ARCHIVE -> "Confirm Twitter Import"
        }

    companion object {
        /** Zip types (providers name zips in these three ways). */
        val ZIP_TYPES = arrayOf("application/zip", "application/x-zip-compressed", "application/x-zip")
        /** One Markdown or text file (providers name Markdown in these two ways; a .txt is plain text). */
        val TEXT_TYPES = arrayOf("text/markdown", "text/x-markdown", "text/plain")
        val DOCUMENT_TYPES = arrayOf(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
            "application/pdf",
        )

        /** The importers that open a file picker, in the page's order. */
        val fileKinds: List<ImportKind> = listOf(CLAUDE, CHATGPT, MARKDOWN, TWITTER)

        fun from(raw: String?): ImportKind? = entries.firstOrNull { it.raw == raw }
    }
}

/**
 * What an analyze call found, kept for the confirm as the web keeps it:
 * Markdown's `files` are posted back; Twitter, Claude and ChatGPT answer with
 * an `import_token` (the archive stays on the server and the confirm starts
 * a background job).
 */
class ImportAnalysis(val kind: ImportKind, val raw: JsonObject) {
    private fun count(key: String) = raw.int(key) ?: 0

    val totalFiles: Int get() = count("total_files")
    val totalSize: Int get() = count("total_size")
    val totalTokens: Int get() = count("total_tokens")
    val totalConversations: Int get() = count("total_conversations")
    val totalMessages: Int get() = count("total_messages")

    /** Server-written lines about parts of the export that were not imported. */
    val notices: List<String>
        get() = (raw["notices"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
    val importToken: String? get() = raw.string("import_token")

    /** The analyzed PDF (always a single upload): everything imported here is the person's own writing. */
    val pdfFile: JsonObject? get() = raw.objects("files").firstOrNull { it.string("source_format") == "pdf" }

    /** The files the server left out, one line per message ("a.pdf, c.pdf: …"), as the web groups them. */
    val leftOutLines: List<String>
        get() = raw.objects("errors")
            .mapNotNull { e -> e.string("error")?.let { it to (e.string("name") ?: "") } }
            .groupBy({ it.first }, { it.second })
            .map { (message, names) -> "${names.joinToString(", ")}: $message" }
    val totalTweets: Int get() = count("total_tweets")
    val originalCount: Int get() = count("original_count")
    val replyCount: Int get() = count("reply_count")
    val skippedRetweets: Int get() = count("skipped_retweets")
    val originalTokens: Int get() = count("original_tokens")

    // Own tweets from the Community Archive (A.184): the X handle read, how many
    // tweets are not entries yet, how the read ended, and what the confirm does
    // to tweets already in Loore. The lines are the web's (`ImportData.js`).

    val handle: String get() = raw.string("handle") ?: ""
    val newCount: Int get() = count("new_count")
    val newOriginalCount: Int get() = count("new_original_count")
    val inLooreCount: Int get() = count("in_loore_count")
    val inLooreOriginalCount: Int get() = count("in_loore_original_count")
    val withheldCount: Int get() = count("withheld_count")
    val capped: Boolean get() = raw.bool("capped", false)
    val maxTweets: Int get() = count("max_tweets")

    /** How the read ended: "end", "known_page" or "cap". */
    val stopped: String get() = raw.string("stopped") ?: "end"
    val repliesComplete: Boolean get() = raw.bool("replies_complete", true)

    /** The first line (web `ownTweetsReadLine`): "Found" at the end of the timeline, "Read the N newest" when it stopped earlier. */
    val readLine: String
        get() {
            val counts = "($originalCount original, $replyCount replies)"
            val n = JsText.localeNumber(totalTweets)
            if (stopped == "end") return "Found $n tweets of @$handle in the Community Archive $counts"
            return "Read the $n newest tweets of @$handle in the Community Archive $counts." +
                if (stopped == "known_page") " The older ones are already in Loore." else ""
        }

    /** "N of them are not in Loore yet." for the replies choice (web `ownTweetsNewLine`). */
    fun newLine(includeReplies: Boolean): String {
        val fresh = if (includeReplies) newCount else newOriginalCount
        if (fresh == 0) return "None of them are new to Loore."
        return "${JsText.localeNumber(fresh)} of them ${if (fresh == 1) "is" else "are"} not in Loore yet."
    }

    /** What the confirm does to tweets already in Loore (web `ownTweetsInLooreLine`); null: none. */
    fun inLooreLine(includeReplies: Boolean): String? {
        val m = if (includeReplies) inLooreCount else inLooreOriginalCount
        return when (m) {
            0 -> null
            1 -> "1 tweet already in Loore becomes part of this import and takes the AI usage chosen here."
            else -> "${JsText.localeNumber(m)} tweets already in Loore become part of this import and take the AI usage chosen here."
        }
    }

    /** After a no to "Start from your tweets" (web `ownTweetsWithheldLine`); null: none. */
    val withheldLine: String?
        get() = when (val w = withheldCount) {
            0 -> null
            1 -> "You said no to “Start from your tweets”, so the AI has not read the tweet Loore prepared for you. " +
                "After this import it reads it, unless AI usage is None."
            else -> "You said no to “Start from your tweets”, so the AI has not read the ${JsText.localeNumber(w)} tweets " +
                "Loore prepared for you. After this import it reads them, unless AI usage is None."
        }

    /** With replies included, when the read stopped before older replies could be shown to be in Loore (web `ownTweetsRepliesLine`). */
    fun repliesLine(includeReplies: Boolean): String? {
        if (!includeReplies || stopped != "known_page" || repliesComplete) return null
        return "Loore did not read older pages, so older replies may be missing. To bring in all your replies, use Import Tweets with your X archive file."
    }

    /** Web `ownTweetsCapLine`; shown when [capped]. */
    val capLine: String
        get() = "These are your newest ${JsText.localeNumber(maxTweets)} tweets, the most Loore reads from the archive at once. " +
            "For older ones, use Import Tweets with your X archive file."
}

/**
 * The rebuild question after a re-import set entries already in Loore to
 * None (#625): the profile may include them, not necessarily. The server
 * asks it (`ask_profile_rebuild`) only when the profile in use may hold them;
 * the texts are the web's (`ProfileRebuildQuestion.js`). Two equal answers;
 * "Rebuild" sends the token back, "Keep" and OK without an answer send nothing.
 */
data class ProfileRebuildQuestion(val token: String, val entries: Int) {
    private val many: Boolean get() = entries != 1
    private val them: String get() = if (many) "them" else "it"

    val lines: List<String>
        get() {
            val count = "${JsText.localeNumber(entries)} ${if (many) "entries" else "entry"}"
            return listOf(
                "This import set $count that ${if (many) "were" else "was"} already in Loore to None, so AI no longer reads $them.",
                "Your current profile may still include what ${if (many) "they say" else "it says"}, if it was built while AI could read $them. " +
                    "It may also not: for example, if you set $them to None soon after you first imported $them.",
                "A rebuild reads your writing again from the oldest of ${if (many) "these entries" else "this entry"} on, without $them. " +
                    "The part of your profile from before $them stays as it is.",
            )
        }

    val savedYes: String get() = "Your profile will be rebuilt without ${if (many) "these entries" else "this entry"}."

    companion object {
        const val TITLE = "Rebuild your profile?"
        const val YES = "Rebuild my profile"
        const val NO = "Keep my profile as it is"
        const val SAVED_NO = "Your profile stays as it is."

        fun from(element: JsonElement?): ProfileRebuildQuestion? {
            val o = element as? JsonObject ?: return null
            val token = o.string("token")?.takeIf { it.isNotEmpty() } ?: return null
            return ProfileRebuildQuestion(token, o.int("entries") ?: 0)
        }
    }
}

/** The "Import Finished" numbers (`created`, `skipped`, `restored`, `updated`, `empty`). */
data class ImportResult(
    val created: Int = 0,
    val skipped: Int = 0,
    val restored: Int = 0,
    val updated: Int = 0,
    val empty: Int = 0,
    /** Items whose settings only their last entry took (#638), told in a note. */
    val partlyUpdated: Int = 0,
    /** Set when a job queued by an older app asked for Public or Circles and was imported as private (#677). */
    val privateNote: String? = null,
    val profileUpdateTaskId: String? = null,
    /** ChatGPT/Claude: the numbers count messages, while the confirm dialog counted conversations. */
    val countsMessages: Boolean = false,
    val archiveSummary: String? = null,
    /** `ask_profile_rebuild` (#625), or null. */
    val rebuildQuestion: ProfileRebuildQuestion? = null,
    /** Tweets Loore fetched through the X API that stay at Chat although the import asked for Train (#689). */
    val keptFromTrain: Int = 0,
    /** A one-file import's entry (`entry_id`): "Open the entry" opens it. */
    val entryId: Int? = null,
) {
    data class Stat(val label: String, val value: Int, val highlight: Boolean)

    /** Imported always; Restored, Updated, Skipped and "No text" when > 0. */
    val stats: List<Stat>
        get() = listOf(
            Stat("Imported", created, created > 0), Stat("Restored", restored, restored > 0), Stat("Updated", updated, updated > 0),
            Stat("Skipped", skipped, false), Stat("No text", empty, false),
        ).filter { it.label == "Imported" || it.value > 0 }
            .map { if (countsMessages && it.label != "No text") it.copy(label = "Messages ${it.label.lowercase()}") else it }

    val notes: List<String>
        get() {
            val summary = listOfNotNull(archiveSummary, keptFromTrainNote(keptFromTrain), privateNote)
            if (created == 0 && restored == 0 && updated == 0) {
                return summary + "Everything in this archive was already imported — nothing new was added."
            }
            val out = summary.toMutableList()
            if (updated > 0) out += "Updated items were already imported; their AI-usage setting now matches this import."
            if (partlyUpdated > 0) {
                val one = partlyUpdated == 1
                out += "$partlyUpdated ${if (one) "item" else "items"} could be updated only in part: " +
                    "${if (one) "its last entry" else "the last entry of each"} now has these settings, but Loore could not " +
                    "confirm which entries before it belong to the same document or message, so those kept their own. " +
                    "You can change them on each entry."
            }
            if (skipped > 0) out += "Skipped items were already imported and left untouched."
            if (empty > 0) out += "Posts with no text — usually media-only tweets — were not imported. There was nothing to write."
            return out
        }

    companion object {
        fun from(o: JsonObject) = ImportResult(
            created = o.int("created") ?: 0,
            skipped = o.int("skipped") ?: 0,
            restored = o.int("restored") ?: 0,
            updated = o.int("updated") ?: 0,
            empty = o.int("empty") ?: 0,
            partlyUpdated = o.int("partly_updated") ?: 0,
            keptFromTrain = o.int("kept_from_train") ?: 0,
            privateNote = o.string("private_note"),
            profileUpdateTaskId = o.string("profile_update_task_id"),
            rebuildQuestion = ProfileRebuildQuestion.from(o["ask_profile_rebuild"]),
            entryId = o.int("entry_id"),
        )

        /** The line for the X posts kept at Chat (web `keptFromTrainNote`). */
        fun keptFromTrainNote(count: Int): String? {
            if (count <= 0) return null
            val posts = if (count == 1) "1 post that Loore fetched from X stays" else "${JsText.localeNumber(count)} posts that Loore fetched from X stay"
            return "$posts at Chat. ${ThreadModel.TRAIN_REFUSED_MESSAGE}"
        }
    }
}

/**
 * The import flow (port of `ImportModel.swift`): pick → copy to the cache →
 * (extract) → analyze → confirm dialog → confirm (→ task polling for Twitter,
 * Claude and ChatGPT) → 409 restore-or-skip → "Import Finished". One document
 * that is not an archive skips the confirm dialog ([State.direct]). Kept for the
 * sign-in session, so a rotation or a tab switch keeps the dialog and its
 * choices, and an upload on its way runs in the session's [scope]. Calls are
 * expected on one thread. [workRoot] is `cacheDir/import`: every import's
 * files live in a folder there and are deleted when it ends.
 */
class ImportModel(private val app: AppState, private val scope: CoroutineScope, private val workRoot: File) {
    enum class Stage(val label: String) {
        /** The picked file is copied into the cache (Android only). */
        READING("Reading…"),
        EXTRACTING("Extracting…"),
        ANALYZING("Analyzing…"),
        IMPORTING("Importing…"),
    }

    data class Progress(val done: Int, val total: Int)

    /** The answer to the result's rebuild question (#625). */
    sealed interface RebuildAnswer {
        data object Sending : RebuildAnswer
        data object Rebuilding : RebuildAnswer
        data object Kept : RebuildAnswer
        /** The server started nothing (answered already, or the profile is being updated or changed since) and says why. */
        data class Skipped(val message: String) : RebuildAnswer
        data class Failed(val message: String) : RebuildAnswer
    }

    data class State(
        val stage: Stage? = null,
        val error: String? = null,
        val analysis: ImportAnalysis? = null,
        val importType: String = "separate_nodes",
        val dateOrdering: String = "modified",
        val includeReplies: Boolean = false,
        /** Starts at the account's AI usage setting (#593), again each time a dialog opens; the value shown is the value sent. */
        val aiUsage: AIUsage = AIUsage.OFF,
        val progress: Progress? = null,
        /** `409 deleted_content_matches`: the count to show; the retry repeats the confirm. */
        val deletedMatches: Int? = null,
        val result: ImportResult? = null,
        val rebuildAnswer: RebuildAnswer? = null,
        /** A queued background import is being polled: the dialog can be closed meanwhile. */
        val pollingTask: Boolean = false,
        /**
         * One document (Markdown, text, Word, PDF) imported as soon as it was analyzed, with no confirm
         * dialog (Peter, 2026-12-15): private, at the account's AI usage, which the server applies (no
         * choice is sent). The analysis stays for the deleted-content question's retry.
         */
        val direct: Boolean = false,
        /** "Fetch my tweets" (A.184): under way, the tweets read so far, and the card's sentence when it fails. */
        val fetchingOwnTweets: Boolean = false,
        val ownTweetsRead: Int = 0,
        val ownTweetsMessage: String? = null,
    ) {
        val busy: Boolean get() = stage != null

        /** The confirm dialog shows: an analysis waits for Confirm Import (not a direct import's). */
        val confirmDialogOpen: Boolean get() = analysis != null && !direct

        /**
         * The file importers wait while "Fetch my tweets" runs (as on the web):
         * a finished fetch must not replace an open dialog, nor a picked
         * archive's analyze drop the fetch's stash on the server.
         */
        val fileImportersEnabled: Boolean get() = !fetchingOwnTweets
    }

    private val _state = MutableStateFlow(State(aiUsage = accountAIUsage))
    val state: StateFlow<State> = _state.asStateFlow()

    /** The importer whose file picker is open; read once when the picker answers. */
    var picking: ImportKind? = null
        private set

    /** Polling cadence and the stall limit (tests shorten them). */
    var pollIntervalMillis: Long = 1_500
    var stallLimitMillis: Long = TASK_STALL_LIMIT_MILLIS
    private var pollGeneration = 0

    /** The account's AI usage setting; None while the account isn't known. */
    private val accountAIUsage: AIUsage get() = app.user.value?.defaultAIUsage ?: AIUsage.OFF

    /** Runs [block] in the session's scope (an upload is not cut off when the page goes). */
    fun launch(block: suspend ImportModel.() -> Unit): Job = scope.launch { block() }

    // Pick and analyze

    /** False (and no picker) while "Fetch my tweets" runs. */
    fun openPicker(kind: ImportKind): Boolean {
        if (!_state.value.fileImportersEnabled) return false
        picking = kind
        return true
    }

    /** The picker answered: the importer it was opened for, once; null when nothing was picked. */
    fun pickerFinished(picked: Boolean): ImportKind? {
        val kind = picking
        picking = null
        return if (picked) kind else null
    }

    /**
     * The picked file ([open] reads it, [displayName] is its name): copied
     * to the cache, then for Claude and ChatGPT the conversations extracted,
     * then `POST …/analyze` (multipart, 300 s). The work folder goes when
     * this ends, however it ends. [lastModified]: the file's modification
     * time in milliseconds since 1970 UTC, when its provider gives one.
     */
    suspend fun picked(open: () -> InputStream, displayName: String?, kind: ImportKind, lastModified: Long? = null) {
        if (_state.value.busy || !_state.value.fileImportersEnabled) return
        _state.update { it.copy(error = null, stage = Stage.READING) }
        val directory = try {
            withContext(Dispatchers.IO) { ImportFiles.workDirectory(workRoot) }
        } catch (e: IOException) {
            fail(kind.analyzeError)
            return
        }
        try {
            analyze(open, displayName, kind, directory, lastModified)
        } finally {
            withContext(Dispatchers.IO + kotlinx.coroutines.NonCancellable) { directory.deleteRecursively() }
        }
    }

    private suspend fun analyze(open: () -> InputStream, displayName: String?, kind: ImportKind, directory: File, lastModified: Long?) {
        val name = ImportFiles.safeName(displayName)
        // A .doc is refused before anything is read or sent (web `localFileError`).
        if (kind == ImportKind.MARKDOWN) {
            ImportFiles.localFileError(name)?.let {
                fail(it)
                return
            }
        }
        val copy = try {
            withContext(Dispatchers.IO) {
                val job = coroutineContext[Job]
                // What is uploaded as it is stops copying past the limit.
                ImportFiles.copyPicked(open(), directory, name, if (kind.extractsConversations) null else ImportFiles.UPLOAD_LIMIT) { job?.ensureActive() }
            }
        } catch (e: ImportFiles.FailureException) {
            fail(ImportFiles.message(e.failure, kind))
            return
        } catch (e: Exception) {
            if (e is kotlinx.coroutines.CancellationException) throw e
            fail(if (kind == ImportKind.MARKDOWN) ImportFiles.FILE_READ_MESSAGE else kind.analyzeError)
            return
        }
        // One file as it is: a .zip of Markdown, one Markdown or text file, a Word document (without its
        // pictures, which the server never reads; the original when that fails) or a PDF, under its own
        // name and type.
        val upload = if (kind == ImportKind.MARKDOWN && name.lowercase().endsWith(".docx")) {
            withContext(Dispatchers.IO) { ImportFiles.docxWithoutMedia(copy, directory) } ?: copy
        } else {
            copy
        }
        var parts: List<Pair<String, File>> = listOf(name to upload)
        var field = "zip_file"
        var mime = if (kind == ImportKind.MARKDOWN) ImportFiles.documentMimeType(name) else "application/zip"
        // One Markdown or text file goes with its own time (web `last_modified`), as a zip entry's time
        // dates a file in a zip; the copy in the cache has the time it was made.
        val fields = if (kind == ImportKind.MARKDOWN && ImportFiles.isSingleTextFile(name) && lastModified != null && lastModified > 0) {
            listOf("last_modified" to lastModified.toString())
        } else {
            emptyList()
        }
        if (kind.extractsConversations) {
            _state.update { it.copy(stage = Stage.EXTRACTING) }
            val extracted = try {
                withContext(Dispatchers.IO) {
                    val job = coroutineContext[Job]
                    val out = File(directory, "extracted").apply { mkdirs() }
                    ImportFiles.extractConversations(copy, out, includeExtras = kind == ImportKind.CHATGPT, onChunk = { job?.ensureActive() })
                        .also { copy.delete() }
                }
            } catch (e: ImportFiles.FailureException) {
                fail(ImportFiles.message(e.failure, kind))
                return
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                fail(ImportFiles.message(ImportFiles.Failure.UNREADABLE_ZIP, kind))
                return
            }
            parts = extracted.map { it.name to it }
            field = "conversations_file"
            mime = "application/json"
        }
        // The limit applies to the whole request: all shards together.
        if (ImportFiles.totalSize(parts.map { it.second }) > ImportFiles.UPLOAD_LIMIT) {
            fail(ImportFiles.message(ImportFiles.Failure.TOO_LARGE, kind))
            return
        }
        _state.update { it.copy(stage = Stage.ANALYZING) }
        val analysis = try {
            val body = ImportFiles.multipartBody(field, mime, parts, fields)
            val response = app.api.upload(ApiRequest("POST", kind.analyzePath, timeoutSeconds = ANALYZE_TIMEOUT), body)
            val raw = app.api.decode(response.body, kind.analyzePath) { it }
            ImportAnalysis(kind, raw)
        } catch (e: ApiError) {
            fail(if (kind == ImportKind.MARKDOWN) ImportFiles.documentAnalyzeMessage(e, ImportFiles.isPdf(name)) else analyzeMessage(e, kind))
            return
        }
        // One document, not an archive: imported now, no dialog.
        if (kind == ImportKind.MARKDOWN && ImportFiles.isSingleDocument(name)) {
            _state.update { it.copy(analysis = analysis, direct = true, stage = null) }
            confirm()
        } else {
            opened(analysis)
        }
    }

    // Own tweets from the Community Archive (A.184)

    /**
     * "Fetch my tweets": `POST /api/import/community-archive/analyze` (no body:
     * the server reads the account's X account), then `GET
     * /api/import/status/<task>` every [pollIntervalMillis] until the read
     * ends. Completed, its result opens the X archive's confirm dialog with
     * Include replies off; failed, the server's sentence shows on the card.
     * Five failed polls in a row, or no change for [stallLimitMillis]: "Lost
     * track of the fetch. Please try again."
     */
    suspend fun fetchOwnTweets() {
        val s = _state.value
        if (s.fetchingOwnTweets || s.busy || s.analysis != null) return
        _state.update { it.copy(fetchingOwnTweets = true, ownTweetsRead = 0, ownTweetsMessage = null, error = null) }
        var message: String? = null
        try {
            message = runOwnTweetsFetch()
        } finally {
            _state.update { it.copy(fetchingOwnTweets = false, ownTweetsMessage = message) }
        }
    }

    /** The fetch and its polls; the card's sentence when it did not open the dialog, else null. */
    private suspend fun runOwnTweetsFetch(): String? {
        val taskId = try {
            app.api.post(ApiPath.IMPORT_COMMUNITY_ARCHIVE_ANALYZE, null) { it.string("task_id") }
        } catch (e: ApiError) {
            return e.serverMessage ?: OwnTweets.FETCH_FAILED
        } ?: return OwnTweets.FETCH_FAILED
        var lastChange = System.currentTimeMillis()
        var lastSeen: String? = null
        var failures = 0
        while (true) {
            val status = try {
                app.api.get(ApiPath.importStatus(taskId), poll = true) { it }
            } catch (e: ApiError) {
                // The web's POLL_MAX_FAILURES: a phone briefly offline keeps the fetch.
                failures += 1
                if (failures >= OWN_TWEETS_MAX_FAILED_POLLS) return OwnTweets.LOST
                delay(pollIntervalMillis)
                continue
            }
            failures = 0
            when (status.string("status")) {
                "completed" -> {
                    // A dialog open meanwhile (none can open from the file importers while this runs) is not replaced.
                    if (_state.value.analysis != null) return OwnTweets.FETCH_FAILED
                    val result = status.obj("result") ?: JsonObject(emptyMap())
                    val raw = JsonObject(result + ("source" to JsonPrimitive(ImportKind.COMMUNITY_ARCHIVE.raw)))
                    _state.update {
                        it.copy(
                            analysis = ImportAnalysis(ImportKind.COMMUNITY_ARCHIVE, raw), importType = "separate_nodes",
                            includeReplies = false, aiUsage = accountAIUsage, error = null,
                        )
                    }
                    return null
                }
                "failed" -> return status.string("error") ?: OwnTweets.FETCH_FAILED
                "running" -> _state.update { it.copy(ownTweetsRead = status.int("done") ?: it.ownTweetsRead) }
            }
            val seen = "${status.string("status") ?: ""}|${status.int("done") ?: -1}"
            if (seen != lastSeen) {
                lastSeen = seen
                lastChange = System.currentTimeMillis()
            } else if (System.currentTimeMillis() - lastChange >= stallLimitMillis) {
                return OwnTweets.LOST
            }
            delay(pollIntervalMillis)
        }
    }

    /** The confirm dialog opens on [analysis]: separate entries, and the account's AI usage again (#593). */
    internal fun opened(analysis: ImportAnalysis) =
        _state.update { it.copy(analysis = analysis, importType = "separate_nodes", aiUsage = accountAIUsage, stage = null) }

    /** ChatGPT's richer analyze errors; the others use the server text or a fallback. */
    fun analyzeMessage(error: ApiError, kind: ImportKind): String {
        val body = error.body
        if (kind == ImportKind.CHATGPT) {
            val main = body?.error
            val details = body?.details
            if (main != null && details != null) return "$main: $details"
            (main ?: details)?.let { return it }
            val status = error.status
            if (status != null) {
                if (status == 413) return "conversations.json is too large to upload. Please contact support."
                return "Error analyzing ChatGPT export (HTTP $status). Please try again."
            }
            return "Error analyzing ChatGPT export. The request did not reach the server — check your connection."
        }
        return error.serverMessage ?: kind.analyzeError
    }

    // The confirm dialog's choices

    fun setImportType(value: String) = _state.update { if (it.busy) it else it.copy(importType = value) }
    fun setDateOrdering(value: String) = _state.update { if (it.busy) it else it.copy(dateOrdering = value) }
    fun setIncludeReplies(value: Boolean) = _state.update { if (it.busy) it else it.copy(includeReplies = value) }
    fun setAIUsage(value: AIUsage) = _state.update { if (it.busy) it else it.copy(aiUsage = value) }

    fun cancel() = _state.update { if (it.busy) it else it.copy(analysis = null, direct = false) }

    /**
     * The confirm body the web sends for this importer. Privacy is always private (#677). A direct import
     * (one document, no dialog) sends no choices: the server gives the entry the account's AI usage, so an
     * account at None sends nothing to a model.
     */
    fun confirmBody(analysis: ImportAnalysis, onDeleted: String?): JsonObject {
        val s = _state.value
        return buildJsonObject {
            put("privacy_level", "private")
            if (!s.direct) put("ai_usage", s.aiUsage.raw)
            when (analysis.kind) {
                ImportKind.CLAUDE, ImportKind.CHATGPT -> put("import_token", analysis.importToken ?: "")
                ImportKind.MARKDOWN -> {
                    put("files", analysis.raw["files"] ?: JsonArray(emptyList()))
                    if (!s.direct) {
                        put("import_type", s.importType)
                        put("date_ordering", s.dateOrdering)
                    }
                    // The server asks every PDF whose writing it is; here it is the person's own (also on a 409 retry).
                    if (analysis.pdfFile != null) put("whose_writing", "mine")
                }
                ImportKind.TWITTER, ImportKind.COMMUNITY_ARCHIVE -> {
                    put("import_token", analysis.importToken ?: "")
                    put("import_type", s.importType)
                    put("include_replies", s.includeReplies)
                }
            }
            if (onDeleted != null) put("on_deleted", onDeleted)
        }
    }

    /**
     * "Confirm Import": `POST …/confirm` (90 s). The body goes through a file
     * (Markdown's files come back in it) and is uploaded from it.
     */
    suspend fun confirm(onDeleted: String? = null) {
        val analysis = _state.value.analysis ?: return
        if (_state.value.busy) return
        _state.update { it.copy(stage = Stage.IMPORTING, progress = null, error = null) }
        val body = confirmBody(analysis, onDeleted)
        val request = ApiRequest("POST", analysis.kind.confirmPath, contentType = "application/json", timeoutSeconds = CONFIRM_TIMEOUT)
        try {
            val response = send(request, body)
            val answer = runCatching { LooreJson.parseObject(response.body) }.getOrDefault(JsonObject(emptyMap()))
            val taskId = answer.string("task_id")
            if (analysis.kind != ImportKind.MARKDOWN && taskId != null) {
                // Twitter, Claude, ChatGPT: the confirm queued a job (a second
                // confirm of a running Claude/ChatGPT import answers with its id).
                _state.update { it.copy(progress = Progress(0, answer.int("total") ?: 0)) }
                pollTask(taskId, analysis.kind)
            } else {
                finish(ImportResult.from(answer))
            }
        } catch (e: ApiError) {
            if (e.status == 409 && e.body?.error == "deleted_content_matches") {
                _state.update { it.copy(deletedMatches = e.body?.extra?.get("deleted_matches")?.intValue ?: 0, stage = null) }
                return
            }
            if (e.status == 504 || e.status == 502 || isTimeout(e)) {
                fail(TIMEOUT_MESSAGE)
            } else {
                fail(e.serverMessage ?: analysis.kind.confirmError)
            }
        } catch (e: IOException) {
            fail(analysis.kind.confirmError)
        }
    }

    /** The confirm's body written to a file in its own work folder and uploaded from it; the folder goes with the answer. */
    private suspend fun send(request: ApiRequest, body: JsonObject): org.loore.core.net.ApiResponse {
        val directory = runCatching { withContext(Dispatchers.IO) { ImportFiles.workDirectory(workRoot) } }.getOrNull()
            ?: return app.api.execute(request.copy(body = body.toString().toByteArray(Charsets.UTF_8)))
        try {
            val file = File(directory, "confirm.json")
            withContext(Dispatchers.IO) { writeJson(body, file) }
            return app.api.upload(request, file.asRequestBody("application/json".toMediaType()))
        } finally {
            withContext(Dispatchers.IO + kotlinx.coroutines.NonCancellable) { directory.deleteRecursively() }
        }
    }

    @OptIn(ExperimentalSerializationApi::class)
    private fun writeJson(body: JsonObject, file: File) {
        file.outputStream().buffered().use { LooreJson.parser.encodeToStream(JsonElement.serializer(), body, it) }
    }

    /** A confirm that outlived the connection's window: OkHttp's timeouts, as `NSURLErrorTimedOut` on the iPhone. */
    private fun isTimeout(e: ApiError): Boolean {
        if (e !is ApiError.Transport) return false
        val text = e.description.lowercase()
        return text.contains("timeout") || text.contains("timed out")
    }

    /**
     * `GET /api/import/status/<task>` every 1.5 s, until the task ends, the
     * person closes the dialog ([closeWhilePolling]), or nothing changes for
     * [stallLimitMillis].
     */
    private suspend fun pollTask(taskId: String, kind: ImportKind) {
        pollGeneration += 1
        val generation = pollGeneration
        _state.update { it.copy(pollingTask = true) }
        try {
            var lastChange = System.currentTimeMillis()
            var lastSeen: String? = null
            while (true) {
                val status = try {
                    app.api.get(ApiPath.importStatus(taskId), poll = true) { it }
                } catch (e: ApiError) {
                    if (generation == pollGeneration) fail(LOST_TRACK_MESSAGE)
                    return
                }
                if (generation != pollGeneration) return
                when (status.string("status")) {
                    "completed" -> {
                        finish(ImportResult.from(status.obj("result") ?: JsonObject(emptyMap())))
                        return
                    }
                    "failed" -> {
                        fail(status.string("error") ?: kind.confirmError)
                        return
                    }
                    "running" -> _state.update {
                        it.copy(progress = Progress(status.int("done") ?: 0, status.int("total") ?: it.progress?.total ?: 0))
                    }
                }
                val seen = "${status.string("status") ?: ""}|${status.int("done") ?: -1}"
                if (seen != lastSeen) {
                    lastSeen = seen
                    lastChange = System.currentTimeMillis()
                } else if (System.currentTimeMillis() - lastChange >= stallLimitMillis) {
                    fail(LOST_TRACK_MESSAGE)
                    return
                }
                delay(pollIntervalMillis)
                if (generation != pollGeneration) return
            }
        } finally {
            if (generation == pollGeneration) _state.update { it.copy(pollingTask = false) }
        }
    }

    /**
     * Close on the confirm dialog while a background import is polled: the
     * import keeps running on the server; the app stops watching it.
     */
    fun closeWhilePolling() {
        if (!_state.value.pollingTask) return
        pollGeneration += 1
        _state.update { it.copy(pollingTask = false, analysis = null, stage = null, progress = null, error = null) }
        app.toasts.show(CONTINUES_MESSAGE)
    }

    /**
     * "Restore deleted content" / "Keep it deleted": retry with `on_deleted`; null cancels (a direct
     * import is dropped then: there is no dialog to go back to).
     */
    suspend fun resolveDeleted(choice: String?) {
        _state.update {
            if (choice == null && it.direct) {
                it.copy(deletedMatches = null, analysis = null, direct = false)
            } else {
                it.copy(deletedMatches = null)
            }
        }
        if (choice == null) return
        confirm(onDeleted = choice)
    }

    /** The rebuild question's answer (#625): a yes posts the token, a no sends nothing. */
    suspend fun answerRebuild(rebuild: Boolean) {
        val question = _state.value.result?.rebuildQuestion ?: return
        if (_state.value.rebuildAnswer == RebuildAnswer.Sending) return
        if (!rebuild) {
            _state.update { it.copy(rebuildAnswer = RebuildAnswer.Kept) }
            return
        }
        _state.update { it.copy(rebuildAnswer = RebuildAnswer.Sending) }
        val answer = try {
            val o = app.api.post(ApiPath.IMPORT_PROFILE_REBUILD, buildJsonObject { put("token", question.token) }) { it }
            val message = o.string("message")
            if (o.string("status") == "skipped" && message != null) RebuildAnswer.Skipped(message) else RebuildAnswer.Rebuilding
        } catch (e: ApiError) {
            RebuildAnswer.Failed(e.serverMessage ?: "Couldn't start the rebuild. Please try again.")
        }
        _state.update { it.copy(rebuildAnswer = answer) }
    }

    private fun finish(outcome: ImportResult) {
        var result = outcome
        val analysis = _state.value.analysis
        if (analysis != null && analysis.kind.extractsConversations && analysis.totalConversations > 0) {
            val conversations = analysis.totalConversations
            result = result.copy(
                countsMessages = true,
                archiveSummary = "These numbers count messages. Your archive has ${JsText.localeNumber(conversations)} conversation${if (conversations == 1) "" else "s"}" +
                    if (analysis.totalMessages > 0) " with ${JsText.localeNumber(analysis.totalMessages)} messages." else ".",
            )
        }
        _state.update { it.copy(analysis = null, direct = false, stage = null, progress = null, error = null, rebuildAnswer = null, result = result) }
    }

    /** A direct import has no dialog to show the message in: the page shows it, with the importers back. */
    private fun fail(message: String) = _state.update {
        if (it.direct) {
            it.copy(error = message, stage = null, progress = null, analysis = null, direct = false)
        } else {
            it.copy(error = message, stage = null, progress = null)
        }
    }

    /**
     * OK on "Import Finished": the web reloads the page; the app reads the
     * user again (which starts the profile watcher when a build was handed off).
     */
    suspend fun acknowledgeResult() {
        val started = _state.value.result?.profileUpdateTaskId != null
        _state.update { it.copy(result = null, rebuildAnswer = null) }
        app.signals.postLogChanged()
        app.loadUser()
        if (started) app.profileWatcher.start()
    }

    companion object {
        const val ANALYZE_TIMEOUT = 300L
        const val CONFIRM_TIMEOUT = 90L

        /** A confirm that outlives nginx's 60 s window (design doc §10). */
        const val TIMEOUT_MESSAGE = "The import took longer than the connection allows. It may still finish on the server: " +
            "check your Log in a few minutes before importing again (a repeat skips what already arrived)."
        const val LOST_TRACK_MESSAGE = "Lost track of the import — check your Log to see whether it finished."
        const val CONTINUES_MESSAGE = "The import continues in the background. Check your Log in a few minutes."

        /** The files the server left out of a Markdown, Word or PDF import (web `ImportData`). */
        const val LEFT_OUT = "These files could not be imported and are left out:"

        /** Imports are always private (#677): no choice, this line in its place. Same wording as the web. */
        const val PRIVACY_NOTE = "Imported entries are private. You can share or publish the ones you choose afterwards."

        /**
         * A background import (Twitter, Claude, ChatGPT) whose status shows no
         * progress for this long stops being polled (the web polls until the
         * page is reloaded). The iPhone's heuristic, not the web's or the backend's.
         */
        const val TASK_STALL_LIMIT_MILLIS = 10L * 60 * 1000

        /** The web's `POLL_MAX_FAILURES` for "Fetch my tweets". */
        const val OWN_TWEETS_MAX_FAILED_POLLS = 5
    }
}
