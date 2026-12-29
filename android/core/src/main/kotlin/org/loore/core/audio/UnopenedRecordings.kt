package org.loore.core.audio

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.LooreJson
import org.loore.core.json.int
import org.loore.core.json.long
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.voice.VoiceBackend
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.UUID
import kotlin.coroutines.CoroutineContext

/**
 * What was said before the server had opened a recording for it, when Voice was left
 * meanwhile or the server could not be reached (docs/LIVE-CALL.md). It is written to the phone's storage as the usual
 * pieces. A recording is opened for it as soon as the server does that, the usual queue
 * sends the pieces, and it is offered as unfinished, like any recording that was left.
 *
 * Tried at once and a few times more, then at the app's next start and each time Voice
 * is opened ([sendAll]). A refusal ends only the tries of this round, because it may pass
 * (a limit, a change that waits for approval): the words were said to be kept. They leave
 * the phone when the server has them, when the person discards them, or with the person's
 * own sign-out; until then the Voice screen shows them ([waiting]). They belong to the
 * account that spoke: nothing of them is sent under another one.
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
    private val now: () -> Instant = Instant::now,
) {
    private class Recording(
        val account: Int?, val parentId: Int?, val aiUsage: String, val saidAt: Instant, val pieces: List<RecordedChunk>,
        /** The one the server opened for it, when the app ended before the usual queue had every piece. */
        val session: String? = null,
    )

    /** One of them on the Voice screen. */
    data class Waiting(
        val name: String,
        /** Whose it is: nobody else sees it or discards it. */
        val account: Int?,
        val saidAt: Instant,
        val seconds: Double,
        /** Why the server did not take it, in its words. Null: it could not be reached. */
        val refusal: String? = null,
    )

    private val _waiting = MutableStateFlow<List<Waiting>>(emptyList())

    /** Those of the account signed in that the last try did not bring to the server, the oldest first. */
    val waiting: StateFlow<List<Waiting>> = _waiting.asStateFlow()

    /** Those the full storage did not take: they are kept as long as the app runs. */
    private val unwritten = mutableMapOf<String, Recording>()

    /** The reasons that were said since the app's start: one is said once, however many recordings it is about. */
    private val refusalsSaid = mutableSetOf<String>()

    /** Those that are tried now, by their folder's name. */
    private val trying = mutableMapOf<String, Job>()

    /** The app stays awake for it. */
    val isSaving: Boolean get() = trying.isNotEmpty()

    /** Nothing is tried any more: sent, or left for the next time. */
    var onIdle: () -> Unit = {}

    /** The server has it: the Voice screen can offer it. */
    var onOffered: () -> Unit = {}

    /** The server refused it, in its words: said once, it stays on the phone. */
    var onRefused: (String) -> Unit = {}

    /** Whose press on Record it was: a sign-in that ended meanwhile (401) has nobody signed in any more. */
    private var speaker: Int? = null

    /** Record was pressed for a conversation; what is heard from now on is this account's. */
    fun pressed() {
        speaker = uploader.account
    }

    /**
     * [sound] was heard for a recording under [parentId] that the server has not opened yet.
     * False: the person has signed out themselves, and nothing is kept.
     */
    fun keep(sound: PcmSource, parentId: Int?, aiUsage: String): Boolean {
        val account = speaker ?: return false
        val name = UUID.randomUUID().toString()
        // The sign-in may end at any moment, also before this begins: first the words are on the phone.
        attempt(name, CoroutineStart.ATOMIC) {
            withContext(NonCancellable) {
                val (recording, isWritten) = withContext(storage) {
                    val recording = Recording(account, parentId, aiUsage, now(), pieces(sound))
                    recording to try {
                        write(name, recording)
                        true
                    } catch (_: IOException) {
                        folder(name).deleteRecursively()
                        false
                    }
                }
                if (!isWritten) {
                    notes.note("unopened recording: the storage is full, kept in memory")
                    unwritten[name] = recording
                }
                recording
            }
        }
        return true
    }

    /** Whatever waits on this phone for the account signed in now. */
    fun sendAll() {
        val account = uploader.account ?: return
        _waiting.update { waiting -> waiting.filter { it.account == account } }
        for ((name, recording) in unwritten.toMap()) {
            if (name !in trying && recording.account == account) attempt(name) { recording }
        }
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

    /** The person discards one that waits. One of another account is not theirs to discard. */
    fun discard(name: String) {
        val account = uploader.account ?: return
        if ((unwritten[name]?.account ?: accountOf(folder(name))) != account) return
        val tried = trying[name]
        tried?.cancel()
        forget(name)
        // One that was just being read.
        if (tried != null) scope.launch {
            tried.join()
            forget(name)
        }
    }

    /** Whether this phone holds such sound of [owner] (of anybody when null). */
    fun holds(owner: Int?): Boolean =
        folders().any { owner == null || accountOf(it) == owner } || unwritten.values.any { owner == null || it.account == owner }

    /** Signed out: what waits stays for its account. */
    fun hold() {
        trying.values.toList().forEach { it.cancel() }
        _waiting.value = emptyList()
    }

    /** The person signed out, or the account was deleted: its sound leaves the phone. */
    fun delete(owner: Int?) {
        // Voice is closed only after this: what it would hand over is not kept either.
        if (owner == null || owner == speaker) speaker = null
        val tried = trying.values.toList()
        fun remove() {
            folders().forEach { if (owner == null || accountOf(it) == owner) it.deleteRecursively() }
            unwritten.values.removeAll { owner == null || it.account == owner }
        }
        hold()
        remove()
        // One that was just being written.
        if (tried.isNotEmpty()) scope.launch {
            tried.forEach { it.join() }
            remove()
        }
    }

    private fun attempt(name: String, start: CoroutineStart = CoroutineStart.DEFAULT, load: suspend () -> Recording?) {
        val job = scope.launch(start = start) {
            val recording = load() ?: return@launch
            for (wait in WAITS_SECONDS) {
                delay((wait * 1000).toLong())
                if (!mayGoOn(recording) || send(name, recording)) return@launch
                waits(name, recording)
            }
            notes.note("unopened recording: the server can't be reached; it waits on the phone")
        }
        trying[name] = job
        job.invokeOnCompletion {
            trying.remove(name)
            if (trying.isEmpty()) onIdle()
        }
    }

    /**
     * To be asked after every answer of the server: the sign-in may have ended with it (401) or
     * meanwhile. Throws when the try was ended by that; false when nobody is signed in or
     * somebody else is. It waits for its account then.
     */
    private suspend fun mayGoOn(recording: Recording): Boolean {
        currentCoroutineContext().ensureActive()
        return uploader.account == recording.account
    }

    private suspend fun waits(name: String, recording: Recording, refusal: String? = null) {
        if (!mayGoOn(recording)) return
        val one = Waiting(name, recording.account, recording.saidAt, recording.pieces.sumOf { it.duration }, refusal)
        _waiting.update { others -> (others.filter { it.name != name } + one).sortedBy { it.saidAt } }
    }

    /** False: the server could not be reached, or could not do it now. True: it has it, or trying again at once won't help. */
    private suspend fun send(name: String, recording: Recording): Boolean {
        if (recording.session != null) {
            handOver(name, recording, recording.session)
            return true
        }
        var answer = runCatching { backend.startSession(recording.parentId, recording.aiUsage) }
        if (recording.parentId != null && (answer.exceptionOrNull() as? ApiError)?.isNotFound == true) {
            if (!mayGoOn(recording)) return true
            // The entry it was said under is deleted: the words don't go with it.
            answer = runCatching { backend.startSession(null, recording.aiUsage) }
        }
        val error = answer.exceptionOrNull()
        if (error != null) {
            if (error is CancellationException) throw error
            if (!mayGoOn(recording)) return true
            if (!isRefusal(error)) return false
            val refusal = error as ApiError
            notes.note("unopened recording: refused (${refusal.status} ${refusal.code ?: ""})")
            val words = refusal.userMessage(REFUSED_MESSAGE)
            waits(name, recording, words)
            if (refusalsSaid.add(words)) onRefused(words)
            return true
        }
        val sid = answer.getOrThrow().sessionId
        // Before the queue has the first piece: an app that ends in between goes on with this one, not with a second.
        withContext(storage) { runCatching { writeAbout(folder(name), recording, sid) } }
        if (!mayGoOn(recording)) return true
        handOver(name, recording, sid)
        return true
    }

    /** The usual queue sends it to the recording [sid]; a piece it knows already is not sent twice. */
    private suspend fun handOver(name: String, recording: Recording, sid: String) {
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
        if (mayGoOn(recording)) onOffered()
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

    private fun folder(name: String) = File(root, name)

    private fun write(name: String, recording: Recording) {
        val folder = folder(name)
        folder.mkdirs()
        for (piece in recording.pieces) File(folder, "${piece.index}$PIECE").writeBytes(piece.data)
        writeAbout(folder, recording)
    }

    /** In one step: a half-written one would lose the words. */
    private fun writeAbout(folder: File, recording: Recording, session: String? = null) {
        val next = File(folder, "$ABOUT.next")
        next.writeText(
            buildJsonObject {
                recording.account?.let { put("account", it) }
                recording.parentId?.let { put("parentId", it) }
                put("aiUsage", recording.aiUsage)
                put("saidAt", recording.saidAt.toEpochMilli())
                put("seconds", recording.pieces.joinToString(" ") { it.duration.toString() })
                session?.let { put("session", it) }
            }.toString(),
        )
        if (!next.renameTo(File(folder, ABOUT))) throw IOException("not renamed")
    }

    private fun read(folder: File): Recording? {
        val about = about(folder) ?: return null
        val seconds = about.string("seconds")?.split(" ")?.map { it.toDoubleOrNull() ?: return null } ?: return null
        val pieces = seconds.mapIndexed { i, duration ->
            val file = File(folder, "$i$PIECE").takeIf { it.exists() } ?: return null
            RecordedChunk(i, file.readBytes(), duration)
        }
        return Recording(
            about.int("account"), about.int("parentId"), about.string("aiUsage") ?: return null,
            Instant.ofEpochMilli(about.long("saidAt") ?: folder.lastModified()), pieces, about.string("session"),
        )
    }

    private fun forget(name: String) {
        folder(name).deleteRecursively()
        unwritten.remove(name)
        _waiting.update { waiting -> waiting.filter { it.name != name } }
    }

    companion object {
        /** INTRODUCED HEURISTIC, the iPhone's: the waits before each try; after them the app's next start or Voice. */
        val WAITS_SECONDS = listOf(0.0, 2.0, 6.0, 20.0, 60.0)
        const val TOO_MANY_RECORDINGS_CODE = "too_many_recordings"
        const val WAITING_TITLE = "What you said is kept on this phone"
        const val UNREACHED_MESSAGE = "It is sent when Loore can be reached."
        const val REFUSED_MESSAGE = "Loore couldn't open a recording for it."
        private const val ABOUT = "recording.json"

        /** Trying again a moment later would not help. Signed out (401) is none: it waits for its account. */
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
