package org.loore.core.audio

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.LooreJson
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.voice.VoiceBackend
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlin.coroutines.CoroutineContext

/**
 * What was said before the server had opened a recording for it, when Voice was left
 * meanwhile or the server could not be reached (docs/LIVE-CALL.md). It is written to the phone's storage as the usual
 * pieces. A recording is opened for it as soon as the server does that, the usual queue
 * sends the pieces, and it is offered as unfinished, like any recording that was left.
 *
 * Tried at once and a few times more, then at the app's next start and each time Voice
 * is opened ([sendAll]). The server's refusal ends it, as it would have ended the press on
 * Record. It belongs to the account that spoke: nothing of it is sent under another one.
 *
 * Main-thread confined, as the uploader.
 */
class UnopenedRecordings(
    private val root: File,
    private val uploader: ChunkUploader,
    private val scope: CoroutineScope,
    private val backend: VoiceBackend,
    private val makeEncoder: () -> AacEncoder,
    private val notes: RecordingNotes = RecordingNotes { },
    private val segmentSeconds: Double = 15.0,
    private val storage: CoroutineContext = Dispatchers.IO,
) {
    private class Recording(val account: Int?, val parentId: Int?, val aiUsage: String, val pieces: List<RecordedChunk>)

    /** Those that are tried now, by their folder's name. */
    private val trying = mutableMapOf<String, Job>()

    /** The app stays awake for it. */
    val isSaving: Boolean get() = trying.isNotEmpty()

    /** Nothing is tried any more: sent, refused, or left for the next time. */
    var onIdle: () -> Unit = {}

    /** The server has it: the Voice screen can offer it. */
    var onOffered: () -> Unit = {}

    /** The server refused it, in its words, and it is gone. */
    var onRefused: (String) -> Unit = {}

    /** [sound] was heard for a recording under [parentId] that the server has not opened yet. */
    fun keep(sound: PcmSource, parentId: Int?, aiUsage: String) {
        val account = uploader.account ?: return
        val name = UUID.randomUUID().toString()
        attempt(name) {
            withContext(storage) {
                Recording(account, parentId, aiUsage, pieces(sound)).also {
                    try {
                        write(name, it)
                    } catch (_: IOException) {
                        notes.note("unopened recording: the storage is full, tried from memory")
                    }
                }
            }
        }
    }

    /** Whatever waits on this phone for the account signed in now. */
    fun sendAll() {
        val account = uploader.account ?: return
        for (folder in folders()) {
            if (folder.name in trying) continue
            attempt(folder.name) {
                val recording = withContext(storage) { read(folder) }
                // Half written, by an app that was closed: there is nothing to send.
                if (recording == null) folder.deleteRecursively()
                recording?.takeIf { it.account == account }
            }
        }
    }

    /** Whether this phone holds such sound of [owner] (of anybody when null). */
    fun holds(owner: Int?): Boolean = folders().any { owner == null || accountOf(it) == owner }

    /** Signed out: what waits stays for its account. */
    fun hold() = trying.values.toList().forEach { it.cancel() }

    /** The person signed out, or the account was deleted: its sound leaves the phone. */
    fun delete(owner: Int?) {
        val tried = trying.values.toList()
        fun remove() = folders().forEach { if (owner == null || accountOf(it) == owner) it.deleteRecursively() }
        hold()
        remove()
        // One that was just being written.
        if (tried.isNotEmpty()) scope.launch {
            tried.forEach { it.join() }
            remove()
        }
    }

    private fun attempt(name: String, load: suspend () -> Recording?) {
        val job = scope.launch {
            val recording = load() ?: return@launch
            for (wait in WAITS_SECONDS) {
                delay((wait * 1000).toLong())
                if (send(name, recording)) return@launch
            }
            notes.note("unopened recording: the server can't be reached; it waits on the phone")
        }
        trying[name] = job
        job.invokeOnCompletion {
            trying.remove(name)
            if (trying.isEmpty()) onIdle()
        }
    }

    /** False: the server could not be reached, or could not do it now. */
    private suspend fun send(name: String, recording: Recording): Boolean {
        var answer = runCatching { backend.startSession(recording.parentId, recording.aiUsage) }
        if (recording.parentId != null && (answer.exceptionOrNull() as? ApiError)?.isNotFound == true) {
            // The entry it was said under is deleted: the words don't go with it.
            answer = runCatching { backend.startSession(null, recording.aiUsage) }
        }
        val error = answer.exceptionOrNull()
        if (error != null) {
            if (error is CancellationException) throw error
            if (!isRefusal(error)) return false
            val refusal = error as ApiError
            notes.note("unopened recording: refused (${refusal.status} ${refusal.code ?: ""})")
            forget(name)
            onRefused(refusal.userMessage(refusal.message ?: ""))
            return true
        }
        val sid = answer.getOrThrow().sessionId
        notes.note("unopened recording: session ${sid.take(8)}, ${recording.pieces.size} pieces")
        uploader.open(sid, backend.uploadUrl(sid))
        recording.pieces.forEach { uploader.enqueue(sid, it) }
        // The usual queue has them now, on the phone until the server has them.
        forget(name)
        val outcome = uploader.settle(sid)
        if (outcome.fatalMessage == null && outcome.failed.isEmpty()) {
            uploader.forget(sid)
            runCatching { backend.release(sid) }
        }
        onOffered()
        return true
    }

    private fun pieces(sound: PcmSource): List<RecordedChunk> {
        val pieces = ArrayList<RecordedChunk>()
        val writer = SegmentWriter(makeEncoder(), 0, segmentSeconds) { pieces += it }
        sound.onBuffer = { samples, count -> writer.append(samples, count) }
        sound.start()
        sound.stop()
        writer.finish()
        return pieces
    }

    // The storage: a folder for each, with its pieces, and last the file that names them.

    private fun folders(): List<File> = root.listFiles()?.filter { it.isDirectory }.orEmpty()

    private fun accountOf(folder: File): Int? = about(folder)?.int("account")

    private fun about(folder: File) =
        runCatching { LooreJson.parseObject(File(folder, ABOUT).readText()) }.getOrNull()

    private fun write(name: String, recording: Recording) {
        val folder = File(root, name)
        folder.mkdirs()
        for (piece in recording.pieces) File(folder, "${piece.index}$PIECE").writeBytes(piece.data)
        File(folder, ABOUT).writeText(
            buildJsonObject {
                recording.account?.let { put("account", it) }
                recording.parentId?.let { put("parentId", it) }
                put("aiUsage", recording.aiUsage)
                put("seconds", recording.pieces.joinToString(" ") { it.duration.toString() })
            }.toString(),
        )
    }

    private fun read(folder: File): Recording? {
        val about = about(folder) ?: return null
        val seconds = about.string("seconds")?.split(" ")?.map { it.toDoubleOrNull() ?: return null } ?: return null
        val pieces = seconds.mapIndexed { i, duration ->
            val file = File(folder, "$i$PIECE").takeIf { it.exists() } ?: return null
            RecordedChunk(i, file.readBytes(), duration)
        }
        return Recording(about.int("account"), about.int("parentId"), about.string("aiUsage") ?: return null, pieces)
    }

    private fun forget(name: String) {
        File(root, name).deleteRecursively()
    }

    companion object {
        /** INTRODUCED HEURISTIC, the iPhone's: the waits before each try; after them the app's next start or Voice. */
        val WAITS_SECONDS = listOf(0.0, 2.0, 6.0, 20.0, 60.0)
        const val TOO_MANY_RECORDINGS_CODE = "too_many_recordings"
        private const val ABOUT = "recording.json"

        /** Pressing Record again would not help either. Signed out (401) is none: it waits for its account. */
        fun isRefusal(error: Throwable): Boolean {
            val status = (error as? ApiError)?.status ?: return false
            return when (status) {
                401, 408 -> false
                429 -> error.code == TOO_MANY_RECORDINGS_CODE
                else -> status in 400..499
            }
        }
        private const val PIECE = ".piece"
    }
}
