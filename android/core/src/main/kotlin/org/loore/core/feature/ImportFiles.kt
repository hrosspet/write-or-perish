package org.loore.core.feature

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.asRequestBody
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.RandomAccessFile
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipException
import java.util.zip.ZipFile

/**
 * File work for imports (port of `ImportFiles.swift`, design §3.31). A
 * picked file is first copied into the app's cache (§3.22: a cloud
 * provider's file can fail when read a second time); the 200 MB check runs
 * on the copy. Zips are read with [ZipFile] from the copy, one entry at a
 * time in 1 MB chunks, never whole into memory; uploads stream from the
 * files ([multipartBody]).
 */
object ImportFiles {
    enum class Failure {
        /** The web's zip messages, verbatim. */
        UNREADABLE_ZIP,
        NO_CONVERSATIONS,
        TOO_LARGE,
    }

    class FailureException(val failure: Failure) : IOException(failure.name)

    /** nginx `client_max_body_size 200M` on `/api/`. */
    const val UPLOAD_LIMIT: Long = 200L * 1024 * 1024
    const val CHUNK_SIZE = 1 shl 20

    /** The folder under the app's cache that holds each import's work folder. */
    const val DIR = "import"

    private val NAMED = Regex("^conversations(-\\d+)?\\.json$")
    private val EXTRAS = Regex("^(sectioned_conversations|group_chats)\\.json$")

    fun message(failure: Failure, kind: ImportKind): String = when (failure) {
        Failure.UNREADABLE_ZIP -> "Could not read the zip file. Please make sure it's a valid data export."
        Failure.NO_CONVERSATIONS -> "Could not find conversations.json in the zip archive. Please upload the original data export."
        Failure.TOO_LARGE -> if (kind == ImportKind.CHATGPT) {
            "conversations.json is too large to upload. Please contact support."
        } else {
            "This file is larger than 200 MB, the most Loore accepts in one upload."
        }
    }

    /** A private folder for one import's files, under [root] (`cacheDir/import`). */
    fun workDirectory(root: File): File {
        val dir = File(root, "import-${UUID.randomUUID()}")
        if (!dir.mkdirs()) throw IOException("could not create the import folder")
        return dir
    }

    /** Deletes every import's files (at launch and at sign-out). */
    fun clear(root: File) {
        root.listFiles()?.forEach { it.deleteRecursively() }
    }

    /** The picked file's name as a plain file name (no folders, no control characters). */
    fun safeName(displayName: String?, fallback: String = "import.zip"): String {
        val base = displayName?.substringAfterLast('/')?.substringAfterLast('\\')
            ?.filter { it >= ' ' && it != '\u007F' }?.trim().orEmpty()
        return if (base.isEmpty() || base == "." || base == "..") fallback else base
    }

    /**
     * Copies a picked file into [directory] as [name], in 1 MB chunks. With
     * [limit], a copy that grows past it stops and throws [Failure.TOO_LARGE]
     * (what is uploaded as it is, the zip of Markdown and Tweets, cannot be
     * larger; Claude's and ChatGPT's zips are not limited, only what is
     * extracted from them). [onChunk] runs before each chunk (the caller's
     * cancellation check: a sign-out stops a long copy).
     */
    fun copyPicked(input: InputStream, directory: File, name: String, limit: Long? = null, onChunk: () -> Unit = {}): File {
        val target = File(directory, name)
        input.use { source ->
            target.outputStream().use { out ->
                copyLimited(source, out, limit, onChunk)
            }
        }
        return target
    }

    private fun copyLimited(input: InputStream, out: java.io.OutputStream, limit: Long?, onChunk: () -> Unit): Long {
        val buffer = ByteArray(CHUNK_SIZE)
        var total = 0L
        while (true) {
            onChunk()
            val n = input.read(buffer)
            if (n < 0) break
            total += n
            if (limit != null && total > limit) throw FailureException(Failure.TOO_LARGE)
            out.write(buffer, 0, n)
        }
        return total
    }

    /**
     * The web's `extractConversationFiles`: every entry whose name (without
     * its folders) is `conversations.json` or a numbered shard
     * `conversations-<digits>.json` (ChatGPT splits its export this way),
     * sorted by name, each copied to `directory/<name>`. Names such as
     * `sectioned_conversations.json` do not match. With [includeExtras]
     * (ChatGPT only), `sectioned_conversations.json` and `group_chats.json`
     * follow as their own files; the server tells parts apart by name.
     * Otherwise the largest `.json` whose top level is an array, copied to
     * `directory/conversations.json`.
     *
     * The upload limit applies to everything extracted together: extraction
     * stops as soon as it is passed ([Failure.TOO_LARGE]), so an archive
     * never fills the phone before it is refused.
     */
    fun extractConversations(
        zip: File,
        directory: File,
        includeExtras: Boolean = false,
        limit: Long = UPLOAD_LIMIT,
        onChunk: () -> Unit = {},
    ): List<File> {
        val archive = try {
            ZipFile(zip)
        } catch (e: ZipException) {
            throw FailureException(Failure.UNREADABLE_ZIP)
        } catch (e: IOException) {
            throw FailureException(Failure.UNREADABLE_ZIP)
        }
        archive.use { z ->
            val files = try {
                z.entries().toList().filter { !it.isDirectory }
            } catch (e: Exception) {
                throw FailureException(Failure.UNREADABLE_ZIP)
            }
            fun baseName(e: ZipEntry) = e.name.substringAfterLast('/')
            val named = files.filter { NAMED.matches(baseName(it)) }.sortedBy(::baseName)
            if (named.isNotEmpty()) {
                val extras = if (!includeExtras) emptyList() else files.filter { EXTRAS.matches(baseName(it)) }.sortedBy(::baseName)
                var budget = limit
                return (named + extras).map { entry ->
                    val target = File(directory, baseName(entry))
                    budget -= extract(z, entry, target, budget, onChunk) ?: throw FailureException(Failure.TOO_LARGE)
                    target
                }
            }
            val target = File(directory, "conversations.json")
            val candidates = files.filter { it.name.lowercase().endsWith(".json") }.sortedByDescending { it.size }
            var tooLarge = false
            for (entry in candidates) {
                val candidate = File(directory, "candidate.json")
                candidate.delete()
                val size = try {
                    extract(z, entry, candidate, limit, onChunk)
                } catch (e: IOException) {
                    candidate.delete()
                    continue
                }
                if (size == null) {
                    tooLarge = true
                    continue
                }
                if (topLevelIsArray(candidate)) {
                    target.delete()
                    if (!candidate.renameTo(target)) throw IOException("could not move the extracted file")
                    return listOf(target)
                }
            }
            throw FailureException(if (tooLarge) Failure.TOO_LARGE else Failure.NO_CONVERSATIONS)
        }
    }

    /** Copies [entry] to [target]; null (and no file) when it is larger than [limit]. */
    private fun extract(zip: ZipFile, entry: ZipEntry, target: File, limit: Long, onChunk: () -> Unit): Long? {
        target.delete()
        return try {
            zip.getInputStream(entry).use { input -> target.outputStream().use { out -> copyLimited(input, out, limit, onChunk) } }
        } catch (e: FailureException) {
            target.delete()
            null
        } catch (e: IOException) {
            target.delete()
            throw e
        }
    }

    /**
     * The web parses the candidate and checks `Array.isArray`. Natively the
     * file is not parsed whole: its first non-blank byte must be `[` and the
     * last `]` (a valid export is one JSON array).
     */
    fun topLevelIsArray(file: File): Boolean = try {
        RandomAccessFile(file, "r").use { f ->
            val size = f.length()
            val head = ByteArray(minOf(4096L, size).toInt())
            f.readFully(head)
            val first = head.firstOrNull { !isBlank(it) }
            if (first != '['.code.toByte()) return false
            val tailStart = if (size > 4096) size - 4096 else 0
            f.seek(tailStart)
            val tail = ByteArray((size - tailStart).toInt())
            f.readFully(tail)
            tail.lastOrNull { !isBlank(it) } == ']'.code.toByte()
        }
    } catch (e: IOException) {
        false
    }

    private fun isBlank(b: Byte): Boolean = b == 0x20.toByte() || b == 0x0A.toByte() || b == 0x0D.toByte() || b == 0x09.toByte()

    /**
     * `multipart/form-data` with one file part per `(filename, file)` under
     * [field], in the given order (the server concatenates shards), then the
     * plain form [fields] (name, value), in order. Each file part is read from
     * its file as it is sent.
     */
    fun multipartBody(
        field: String,
        mimeType: String,
        parts: List<Pair<String, File>>,
        fields: List<Pair<String, String>> = emptyList(),
    ): MultipartBody {
        val type = mimeType.toMediaType()
        val builder = MultipartBody.Builder("LooreBoundary-${UUID.randomUUID()}").setType(MultipartBody.FORM)
        parts.forEach { (filename, file) -> builder.addFormDataPart(field, filename, file.asRequestBody(type)) }
        fields.forEach { (name, value) -> builder.addFormDataPart(name, value) }
        return builder.build()
    }

    fun totalSize(files: List<File>): Long = files.sumOf { it.length() }

    // Markdown (a zip, or one .md or .txt file), Word (.docx) or PDF (web `ImportData`,
    // `utils/docxUpload.js`; the iPhone's #889 and #897)

    /** The server's `MSG_OLD_DOC`, said before any upload (web `localFileError`). */
    const val OLD_DOC_MESSAGE =
        "Old Word (.doc) files can't be imported. Open it in Word or Google Docs, save it as .docx, and upload that."

    /** The web's `FILE_READ_MESSAGE`: the picked file could not be read (copied) on the phone. */
    const val FILE_READ_MESSAGE =
        "Loore couldn't read this file from your phone. If it's in Google Drive or another cloud app, open it there, " +
            "download it, and pick it from Downloads."

    private fun extension(name: String) = name.substringAfterLast('.', "").lowercase(java.util.Locale.ROOT)

    /** A .doc is refused before anything is uploaded (web `localFileError`); null for anything else. */
    fun localFileError(name: String): String? = if (extension(name) == "doc") OLD_DOC_MESSAGE else null

    fun isPdf(name: String) = extension(name) == "pdf"

    /** The part's type for the uploaded file: a Word document, a PDF, Markdown, text, else a zip. */
    fun documentMimeType(name: String): String = when (extension(name)) {
        "docx" -> "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        "pdf" -> "application/pdf"
        "md" -> "text/markdown"
        "txt" -> "text/plain"
        else -> "application/zip"
    }

    /** One Markdown or text file on its own: one document, as a zip holding only it (web `isSingleTextFile`). */
    fun isSingleTextFile(name: String): Boolean = extension(name) in setOf("md", "txt")

    /**
     * One document that is not an archive (Markdown, text, Word or PDF): it is imported at once, with no
     * confirm dialog (web `isSingleDocument`; Peter, 2026-12-15: the dialog is for archives and folders of
     * several files).
     */
    fun isSingleDocument(name: String): Boolean = extension(name) in setOf("md", "txt", "docx", "pdf")

    /**
     * A .docx without its `word/media/` pictures, which the server never
     * reads (web `stripDocxMedia`): every other entry copied unchanged into
     * [directory]. Null when it has no pictures or cannot be read as a zip;
     * the caller then sends the original, as the web does.
     */
    fun docxWithoutMedia(source: File, directory: File): File? {
        val isMedia = { e: ZipEntry -> e.name.startsWith("word/media/") }
        val target = File(directory, "without-media-${UUID.randomUUID()}.docx")
        return try {
            ZipFile(source).use { zip ->
                val entries = zip.entries().toList()
                if (entries.none(isMedia)) return null
                java.util.zip.ZipOutputStream(target.outputStream().buffered()).use { out ->
                    for (entry in entries) {
                        if (isMedia(entry)) continue
                        out.putNextEntry(ZipEntry(entry.name))
                        if (!entry.isDirectory) zip.getInputStream(entry).use { it.copyTo(out, CHUNK_SIZE) }
                        out.closeEntry()
                    }
                }
            }
            target
        } catch (e: Exception) {
            target.delete()
            null
        }
    }

    /**
     * The web's `describeAnalyzeError` for an upload to `/api/import/analyze`:
     * the server's own sentence first, then the words for what failed, a PDF
     * having its own where the advice differs.
     */
    fun documentAnalyzeMessage(error: org.loore.core.net.ApiError, pdf: Boolean): String {
        error.serverMessage?.let { return it }
        val status = error.status
        if (error is org.loore.core.net.ApiError.Transport) {
            val text = error.description.lowercase(java.util.Locale.ROOT)
            if (text.contains("timeout") || text.contains("timed out")) {
                return if (pdf) {
                    "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, or with a smaller PDF."
                } else {
                    "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, " +
                        "or with a copy of the document without pictures."
                }
            }
        }
        return when {
            status == null ->
                "The file didn't reach Loore. Check your connection and try again. If the file is in Google Drive or another " +
                    "cloud app, download it to your phone first and pick it from Downloads."
            status == 413 -> "This file is too big to upload."
            status == 504 -> if (pdf) {
                "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one."
            } else {
                "Converting this document took too long. Try splitting it into smaller documents."
            }
            status == 502 || status == 503 -> "Loore couldn't take the file just now. Please try again in a minute."
            status >= 500 -> if (pdf) {
                "Something went wrong while reading this PDF. You can try again, or save it again as a PDF (Print, then Save as PDF) and upload that copy."
            } else {
                "Something went wrong while reading this file. You can try again, or save the document again as .docx and upload that copy."
            }
            else -> "Error analyzing import file. Please try again."
        }
    }
}
