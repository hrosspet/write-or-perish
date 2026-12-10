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
     * [field], in the given order (the server concatenates shards). Each part
     * is read from its file as it is sent.
     */
    fun multipartBody(field: String, mimeType: String, parts: List<Pair<String, File>>): MultipartBody {
        val type = mimeType.toMediaType()
        val builder = MultipartBody.Builder("LooreBoundary-${UUID.randomUUID()}").setType(MultipartBody.FORM)
        parts.forEach { (filename, file) -> builder.addFormDataPart(field, filename, file.asRequestBody(type)) }
        return builder.build()
    }

    fun totalSize(files: List<File>): Long = files.sumOf { it.length() }
}
