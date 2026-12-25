package org.loore.core.audio

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.long
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.DeletedAccount
import java.io.File
import java.io.IOException
import java.time.Duration
import java.time.Instant
import java.util.UUID

/**
 * The persisted upload queue for recorded chunks (design §3.12; port of the
 * iPhone's `ChunkUploader`).
 *
 * - Each chunk's multipart body is written to [root] first (the app passes a
 *   folder in `noBackupFilesDir`, credential-encrypted storage that opens at
 *   the first unlock, so uploads work while the phone is locked) and deleted
 *   once the server has it.
 * - One worker per session uploads in index order, so chunk 0 (the init
 *   segment) always lands first. Nothing overtakes it: while recording it is
 *   retried every 16 s at most and never given up; once it is given up
 *   (after Stop), later chunks wait behind it.
 * - The web's retry schedule (4 retries, 2/4/8/16 s). A chunk that still
 *   fails gets a background copy: on Android WorkManager work for its
 *   recording ([onBackgroundCopy], [backgroundPass]).
 * - [settle] (Stop) makes one more attempt for every chunk the server does
 *   not have. A chunk still missing stays queued on disk and is reported, so
 *   the caller does not finalize without it.
 * - `init_parse_failed` on chunk 0 is fatal (the session is dead, its audio
 *   is deleted at once); so are `session_taken_over` (another device
 *   continued the session, #388) and `session_not_found` for a session
 *   recorded under the signed-in account. Other 4xx answers are given up.
 * - A chunk past what one recording may hold (`chunk_index_out_of_range`,
 *   `recording_too_large`, `chunk_too_large`) ends the session's uploads
 *   there: it and every later chunk are `beyond`, never sent, and their files
 *   are deleted; the caller finalizes with the chunks before ([onLimit],
 *   [UploadOutcome.totalForFinalize]). `chunk_not_announced` (a chunk after
 *   the finalize) drops that chunk alone, and nothing is said.
 * - A relaunch resumes whatever is left ([resumePending]).
 * - Each session belongs to the account it was recorded under and uploads
 *   only while that account is signed in (#763). A sign-out the person did
 *   not ask for holds the queue ([hold]); their own Logout deletes their
 *   account's audio ([reset]). A deleted account's audio stays while the
 *   account can be restored and leaves the phone after (#777).
 * - A continued recording is numbered past every piece of it this phone
 *   still holds, which go first; no queued file is written over (#754).
 * - Full storage (review 4, finding 2): a chunk whose body cannot be written
 *   is kept in memory and sent from there, its write tried again before each
 *   attempt; [onStorageFull] says so once per session, and the recorder stops
 *   cleanly. A session folder whose manifest is missing or unreadable but
 *   still holds bodies is rebuilt from them at the next launch, never deleted.
 *
 * Confined to one thread: every function is called on [scope]'s
 * single-threaded dispatcher (the app's main thread), as the iPhone's is on
 * the main actor.
 */
class ChunkUploader(
    private val root: File,
    private val deviceKey: String,
    private val scope: CoroutineScope,
) {
    companion object {
        val RETRY_DELAYS_SECONDS = listOf(2.0, 4.0, 8.0, 16.0)

        /**
         * The server's hide window for a recording session
         * (`LIVE_SESSION_WINDOW_SEC`): for this long after its last chunk no
         * other client is offered the session.
         */
        val SERVER_LIVE_WINDOW: Duration = Duration.ofSeconds(45)

        /** The codes for a chunk past what one recording may hold. Keyed on the code, never the words. */
        val LIMIT_CODES = setOf("chunk_index_out_of_range", "recording_too_large", "chunk_too_large")
        const val NOT_ANNOUNCED_CODE = "chunk_not_announced"
        const val SESSION_NOT_FOUND_CODE = "session_not_found"
        const val LONGEST_RECORDING_MESSAGE =
            "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved."
        const val LIMIT_MESSAGE = "This recording is larger than Loore accepts. Everything before this part is saved."
        const val SESSION_NOT_FOUND_MESSAGE =
            "This recording was ended in another tab or on another device, so recording stopped here. Any audio this phone had not sent yet is not part of it."
        const val REFUSED_MESSAGE = "Loore can't take this recording right now."

        /** After the server's words at a refusal, which name only its reason (#755). */
        const val KEPT_MESSAGE = "What you recorded is kept on this phone, and Loore tries again later."
        const val STORAGE_FULL_MESSAGE =
            "This phone's storage is full, so recording stopped here. What you recorded so far is being sent to Loore; " +
                "free up some space so nothing is lost if the app closes."

        /** A rebuilt manifest's upload path: the Voice backend's, resolved on the signed-in backend. */
        fun chunkPath(sessionId: String): String = "/api/drafts/streaming/$sessionId/audio-chunk"

        private val BODY_NAME = Regex("""^chunk_(\d+)\.body$""")

        /**
         * Whether a relaunch may release a session it was recording: only while
         * the server still hides it from every other client, so no other
         * device can have continued it. No record: no release.
         */
        fun mayRelease(lastUploadAt: Instant?, now: Instant, margin: Duration): Boolean {
            if (lastUploadAt == null) return false
            val age = Duration.between(lastUploadAt, now)
            return !age.isNegative && age < SERVER_LIVE_WINDOW.minus(margin)
        }

        /** Maps an upload answer (design §3.12's table). */
        internal fun classify(status: Int, body: ByteArray): AttemptResult {
            val json = runCatching { LooreJson.parseObject(String(body, Charsets.UTF_8)) }.getOrNull()
            val code = json?.string("code")
            fun words(key: String) = json?.string(key)?.takeIf { it.contains(' ') }
            if (status == 400 || status == 413) {
                if (code != null && code in LIMIT_CODES) {
                    return AttemptResult.Limit(
                        words("error") ?: if (code == "chunk_index_out_of_range") LONGEST_RECORDING_MESSAGE else LIMIT_MESSAGE,
                    )
                }
                if (code == NOT_ANNOUNCED_CODE) return AttemptResult.Dropped
            }
            // Keyed on the code: a 404 without it (a proxy, a moved route) is not the recording being gone.
            if (status == 404 && code == SESSION_NOT_FOUND_CODE) return AttemptResult.NotFound
            return when (status) {
                in 200..299 -> AttemptResult.Stored
                400 -> if (code == "init_parse_failed") {
                    val detail = json?.string("detail") ?: "unknown parse error"
                    AttemptResult.Fatal("Your audio recording could not be processed. Please try recording again. ($detail)")
                } else {
                    AttemptResult.GiveUp
                }
                409 -> if (code == RecordingDevice.TAKEN_OVER_CODE) AttemptResult.Fatal(RecordingDevice.TAKEN_OVER_MESSAGE) else AttemptResult.Retry
                401, 403, 404, 413, 422 -> AttemptResult.GiveUp
                // A recording that held no audio for too long, refused as a new start would be.
                402, 429 -> AttemptResult.Refused((words("message") ?: words("error") ?: REFUSED_MESSAGE) + " " + KEPT_MESSAGE)
                else -> AttemptResult.Retry
            }
        }
    }

    /** `BEYOND`: refused for good (past what one recording may hold, or after the finalize); never sent again. */
    enum class ChunkStatus { PENDING, STORED, FAILED, FATAL, BEYOND }

    data class ChunkRecord(
        val index: Int,
        var status: ChunkStatus,
        val contentType: String,
        var attempts: Int = 0,
        val bytes: Int = 0,
    )

    /** One session's upload state, kept in `<root>/<sid>/manifest.json`. */
    class Manifest(
        val sessionId: String,
        /** The absolute `…/audio-chunk` URL (the environment at record time). */
        var uploadUrl: String,
        val chunks: MutableMap<Int, ChunkRecord> = mutableMapOf(),
        /** Set when the recorder stopped: no more chunks will come. */
        var closed: Boolean = false,
        /** The first chunk of this phone's latest recording into the session (its init segment). */
        var firstIndex: Int = 0,
        /** When this phone began its last upload the server stored. */
        var lastUploadAt: Instant? = null,
        /** The first chunk refused as past what one recording may hold: no chunk from it on is sent. */
        var limitFrom: Int? = null,
        /** The account the session was recorded under (#763). */
        var account: Int? = null,
        /** The session's next index on the server when this phone last opened it. */
        var serverHeld: Int? = null,
        /** Taken by the first account that signed in from an earlier build. */
        var adopted: Boolean? = null,
        /** When the account it was recorded under can no longer be restored (#777). */
        var accountDeletedOn: Instant? = null,
    ) {
        val isDead: Boolean get() = chunks.values.any { it.status == ChunkStatus.FATAL }

        /** The session's chunks on the server that this manifest has no record of. */
        val priorCount: Int
            get() {
                val held = serverHeld ?: firstIndex
                return held - chunks.keys.count { it < held }
            }

        fun toJson(): JsonObject = buildJsonObject {
            put("sessionId", sessionId)
            put("uploadURL", uploadUrl)
            put("chunks", buildJsonObject {
                for ((i, r) in chunks) put(i.toString(), buildJsonObject {
                    put("index", r.index); put("status", r.status.name); put("contentType", r.contentType)
                    put("attempts", r.attempts); put("bytes", r.bytes)
                })
            })
            put("closed", closed)
            put("firstIndex", firstIndex)
            lastUploadAt?.let { put("lastUploadAt", it.toEpochMilli()) }
            limitFrom?.let { put("limitFrom", it) }
            account?.let { put("account", it) }
            serverHeld?.let { put("serverHeld", it) }
            adopted?.let { put("adopted", it) }
            accountDeletedOn?.let { put("accountDeletedOn", it.toEpochMilli()) }
        }

        companion object {
            fun fromJson(o: JsonObject): Manifest? {
                val sid = o.string("sessionId") ?: return null
                val url = o.string("uploadURL") ?: return null
                val chunks = mutableMapOf<Int, ChunkRecord>()
                for ((_, v) in o.obj("chunks") ?: JsonObject(emptyMap())) {
                    val c = runCatching { v.jsonObject }.getOrNull() ?: return null
                    val index = c.int("index") ?: return null
                    val status = runCatching { ChunkStatus.valueOf(c.string("status") ?: "") }.getOrNull() ?: return null
                    chunks[index] = ChunkRecord(index, status, c.string("contentType") ?: "", c.int("attempts") ?: 0, c.int("bytes") ?: 0)
                }
                return Manifest(
                    sid, url, chunks, o.bool("closed") ?: false, o.int("firstIndex") ?: 0,
                    o.long("lastUploadAt")?.let(Instant::ofEpochMilli), o.int("limitFrom"), o.int("account"),
                    o.int("serverHeld"), o.bool("adopted"), o.long("accountDeletedOn")?.let(Instant::ofEpochMilli),
                )
            }
        }
    }

    /**
     * One prepared upload: POST [url] with the multipart body in [body], or,
     * when the storage could not take it, in [content] (held in memory;
     * [body] is then where it will be written once there is room).
     */
    class UploadRequest(val url: String, val contentType: String, val body: File, val content: ByteArray? = null) {
        fun readBody(): ByteArray = content ?: body.readBytes()
    }

    class UploadAnswer(val status: Int, val body: ByteArray)

    internal sealed interface AttemptResult {
        data object Stored : AttemptResult
        data object Retry : AttemptResult
        data object GiveUp : AttemptResult
        data class Fatal(val message: String) : AttemptResult
        data class Refused(val message: String) : AttemptResult
        data class Limit(val message: String) : AttemptResult
        data object Dropped : AttemptResult

        /** 404 `session_not_found`: the signed-in account has no such recording. */
        data object NotFound : AttemptResult
    }

    /** Sends one prepared upload; throws [IOException] on a transport error. Injectable for tests. */
    var transport: suspend (UploadRequest) -> UploadAnswer = { throw IOException("no transport") }

    /** Milliseconds to wait before retry `n` (tests shorten it). */
    var retryDelay: (Int) -> Long = { (RETRY_DELAYS_SECONDS[minOf(it, RETRY_DELAYS_SECONDS.size - 1)] * 1000).toLong() }

    /** The clock (tests move it). */
    var now: () -> Instant = Instant::now

    /** Called once when a session hits a fatal error (session id, message). */
    var onFatal: ((String, String) -> Unit)? = null

    /** Called once per session when the server refuses its audio for the usage limit or open recordings (402, 429). */
    var onRefused: ((String, String) -> Unit)? = null

    /**
     * Asked before [onRefused] (#755): a recorder that records the session, or
     * is stopping it, returns true. It stops, and its [settle] reports the
     * words ([UploadOutcome.refusal]).
     */
    var onRefusedRecording: ((String) -> Boolean)? = null

    /** Called once per session when a chunk is refused as past what one recording may hold. */
    var onLimit: ((String, String) -> Unit)? = null

    /**
     * A chunk would get a background copy on the iPhone: the app enqueues
     * WorkManager work for the recording ([backgroundPass]), which survives
     * the process ending.
     */
    var onBackgroundCopy: ((String) -> Unit)? = null

    /** A chunk's body could not be written (the storage is full): once per session. */
    var onStorageFull: ((String) -> Unit)? = null

    /** The account signed in now (#763): only sessions recorded under it upload. */
    var account: Int? = null
        private set

    /** The app signed out without the person asking ([hold]): nothing uploads until an account signs in. */
    var isHeld: Boolean = false
        private set

    private val heldSessions = mutableSetOf<String>()
    private val refusalsSaid = mutableSetOf<String>()

    /** Each session's last refusal, until the server stores a chunk of it. */
    private val refusals = mutableMapOf<String, String>()
    private val limitsSaid = mutableSetOf<String>()
    private val manifests = mutableMapOf<String, Manifest>()
    private val workers = mutableMapOf<String, Job>()

    /** Pauses between two attempts, under way now ([sendNow] ends them). */
    private val pauses = mutableMapOf<String, CompletableDeferred<Unit>>()
    private val fatalMessages = mutableMapOf<String, String>()

    /** Sessions where a chunk already used up its retries: later chunks get one attempt each. */
    private val degraded = mutableSetOf<String>()

    /** One request at a time per recording, between the worker and a background pass. */
    private val sendLocks = mutableMapOf<String, Mutex>()

    /** Bodies the storage could not take, by session and index: sent from memory, written when there is room. */
    private val inMemory = mutableMapOf<String, MutableMap<Int, ByteArray>>()
    private val storageFullSaid = mutableSetOf<String>()

    init {
        root.mkdirs()
    }

    // Public API

    /**
     * Starts tracking a session (before its first chunk), for the account
     * signed in now. Returns the index the recording's first chunk takes:
     * [firstIndex] (the server's next index), or one past the highest chunk
     * this phone still holds of the session, whichever is higher (#754).
     */
    fun open(sessionId: String, uploadUrl: String, firstIndex: Int = 0): Int {
        if (manifests[sessionId] == null) loadManifest(sessionId)?.let { manifests[sessionId] = it }
        heldSessions.remove(sessionId)
        // A session that died here and is recorded into again: this phone claimed it back (#388).
        if (manifests[sessionId]?.isDead == true) forget(sessionId)
        val manifest = manifests[sessionId]
        if (manifest == null) {
            manifests[sessionId] = Manifest(sessionId, uploadUrl, firstIndex = firstIndex, serverHeld = firstIndex, account = account)
            persist(sessionId)
            return firstIndex
        }
        val first = maxOf(firstIndex, (manifest.chunks.keys.maxOrNull() ?: -1) + 1)
        manifest.serverHeld = maxOf(manifest.serverHeld ?: manifest.firstIndex, firstIndex)
        manifest.firstIndex = first
        manifest.uploadUrl = uploadUrl
        manifest.account = account
        manifest.adopted = null
        manifest.accountDeletedOn = null
        manifest.closed = false
        // Given-up chunks whose body is still here get another chance, as at a relaunch.
        for (record in manifest.chunks.values) {
            if (record.status == ChunkStatus.FAILED && hasBody(sessionId, record.index)) record.status = ChunkStatus.PENDING
        }
        persist(sessionId)
        startWorker(sessionId)
        return first
    }

    /** Writes the chunk to disk and schedules its upload. */
    fun enqueue(sessionId: String, chunk: RecordedChunk) {
        val manifest = manifests[sessionId] ?: return
        if (manifest.isDead) return
        // A number this phone already used in the session is never written again (#754).
        if (manifest.chunks[chunk.index] != null) return
        val limit = manifest.limitFrom
        if (limit != null && chunk.index >= limit) {
            manifest.chunks[chunk.index] = ChunkRecord(chunk.index, ChunkStatus.BEYOND, "", bytes = chunk.data.size)
            persist(sessionId)
            return
        }
        val boundary = "loore-" + UUID.randomUUID().toString()
        val contentType = "multipart/form-data; boundary=$boundary"
        val body = Multipart.body(boundary, chunk, deviceKey)
        try {
            directory(sessionId).mkdirs()
            writeAtomically(bodyFile(sessionId, chunk.index), body)
        } catch (_: IOException) {
            // The storage is full: the bytes stay in memory and are sent from there.
            inMemory.getOrPut(sessionId) { mutableMapOf() }[chunk.index] = body
            if (storageFullSaid.add(sessionId)) onStorageFull?.invoke(sessionId)
        }
        manifest.chunks[chunk.index] = ChunkRecord(chunk.index, ChunkStatus.PENDING, contentType, bytes = chunk.data.size)
        persist(sessionId)
        startWorker(sessionId)
    }

    /** No more chunks for this session. */
    fun close(sessionId: String) {
        manifests[sessionId]?.closed = true
        persist(sessionId)
    }

    /**
     * Waits until every chunk of a closed session is stored, given up, or
     * fatal, then gives every missing chunk one more attempt. Missing chunks
     * stay queued on disk.
     */
    suspend fun settle(sessionId: String): UploadOutcome {
        close(sessionId)
        while (true) {
            val worker = workers[sessionId] ?: break
            worker.join()
            if (workers[sessionId] === worker) workers.remove(sessionId)
        }
        finalPass(sessionId)
        val result = outcome(sessionId)
        requeueMissing(sessionId)
        return result
    }

    /**
     * The person logs out, so there is no later (#768): retry pauses under way
     * end now, and every recording of this account that waits here, given up or
     * refused before, gets another attempt. A recording still being written is
     * left to its recorder. Returns one job per waiting recording, done when it
     * was tried.
     */
    fun sendNow(): List<Job> {
        pauses.values.forEach { it.complete(Unit) }
        val waiting = manifests.filter { (sessionId, manifest) ->
            manifest.closed && mayUpload(sessionId) &&
                manifest.chunks.values.any { it.status == ChunkStatus.PENDING || it.status == ChunkStatus.FAILED }
        }.keys.toList()
        return waiting.map { scope.launch { settle(it) } }
    }

    /** Waits [millis] before the next attempt; true when [sendNow] ended the wait. */
    private suspend fun pause(sessionId: String, millis: Long): Boolean {
        val wake = CompletableDeferred<Unit>()
        pauses[sessionId] = wake
        try {
            return withTimeoutOrNull(millis) { wake.await() } != null
        } finally {
            if (pauses[sessionId] === wake) pauses.remove(sessionId)
        }
    }

    fun outcome(sessionId: String): UploadOutcome {
        val chunks = manifests[sessionId]?.chunks?.values?.toList() ?: emptyList()
        val fatal = chunks.any { it.status == ChunkStatus.FATAL }
        val failed = chunks.filter { it.status != ChunkStatus.STORED && it.status != ChunkStatus.BEYOND }.map { it.index }.sorted()
        return UploadOutcome(
            produced = chunks.size,
            stored = chunks.count { it.status == ChunkStatus.STORED },
            failed = failed,
            fatalMessage = if (fatal) fatalMessages[sessionId] else null,
            prior = manifests[sessionId]?.priorCount ?: 0,
            beyond = chunks.count { it.status == ChunkStatus.BEYOND },
            refusal = if (failed.isEmpty()) null else refusals[sessionId],
        )
    }

    /** Forgets a session and deletes its files (after finalize, or on discard). */
    fun forget(sessionId: String) {
        workers.remove(sessionId)?.cancel()
        dropFromMemory(sessionId)
        inMemory.remove(sessionId)
        storageFullSaid.remove(sessionId)
        directory(sessionId).deleteRecursively()
    }

    private fun dropFromMemory(sessionId: String) {
        manifests.remove(sessionId)
        fatalMessages.remove(sessionId)
        refusals.remove(sessionId)
        degraded.remove(sessionId)
        limitsSaid.remove(sessionId)
        heldSessions.remove(sessionId)
    }

    /**
     * An account signed in (at launch, or again after a sign-out): upload what
     * a killed app, or a sign-out the person did not ask for, left of this
     * account's recordings. Returns the sessions to release on the server: a
     * recorder was still writing them when the app ended, nothing is left to
     * upload, and the server still hides them from every other client.
     */
    fun resumePending(account: Int? = null, releaseMargin: Duration = Duration.ZERO): List<String> {
        this.account = account
        isHeld = false
        heldSessions.toList().forEach(::dropFromMemory)
        removeEnded()
        for ((sid, manifest) in manifests) {
            if (manifest.account == account && manifest.accountDeletedOn != null) {
                manifest.accountDeletedOn = null
                persist(sid)
            }
        }
        val abandoned = mutableListOf<String>()
        for (dir in sessionDirectories()) {
            // A manifest the full storage could not write: the folder's bodies are not deleted for it.
            val manifest = savedManifest(dir) ?: rebuiltManifest(dir)
            if (manifest == null) {
                dir.deleteRecursively()
                continue
            }
            if (manifests[manifest.sessionId] != null) continue
            if (manifest.isDead) {
                dir.deleteRecursively()
                continue
            }
            val owner = manifest.account
            if (owner != null && owner != account) continue
            if (manifest.account == null && account != null) manifest.adopted = true
            manifest.account = account
            manifest.accountDeletedOn = null
            for (record in manifest.chunks.values) {
                if (record.status == ChunkStatus.FAILED && hasBody(manifest.sessionId, record.index)) {
                    record.status = ChunkStatus.PENDING
                }
            }
            val open = manifest.chunks.values.any { it.status == ChunkStatus.PENDING }
            if (!open) {
                if (!manifest.closed && mayRelease(manifest.lastUploadAt, now(), releaseMargin)) abandoned += manifest.sessionId
                dir.deleteRecursively()
                continue
            }
            // No recorder adds to a session left by an earlier launch.
            manifest.closed = true
            manifests[manifest.sessionId] = manifest
            persist(manifest.sessionId)
            startWorker(manifest.sessionId)
        }
        return abandoned
    }

    /**
     * The app signed out without the person asking (a 401, or the person left
     * the restore question, #763): every upload stops, and the queue stays on
     * the phone with the account each session was recorded under.
     */
    fun hold() {
        isHeld = true
        account = null
        stopEveryUpload()
        heldSessions += manifests.keys
    }

    /**
     * The person signed out (Logout): stop every upload and delete the audio
     * recorded under [owner] (every session's when null). Audio another
     * account recorded on this phone stays for that account.
     */
    fun reset(owner: Int?) {
        stopEveryUpload()
        manifests.clear()
        fatalMessages.clear()
        refusalsSaid.clear()
        refusals.clear()
        limitsSaid.clear()
        degraded.clear()
        heldSessions.clear()
        account = null
        isHeld = false
        inMemory.clear()
        storageFullSaid.clear()
        for (dir in sessionDirectories()) {
            val recordedBy = savedManifest(dir)?.account
            if (owner != null && recordedBy != null && recordedBy != owner) continue
            dir.deleteRecursively()
        }
    }

    /** Whether this phone holds audio recorded under [owner] (any account when null) that has not reached the server. */
    fun holdsUnsentAudio(owner: Int?): Boolean {
        for (dir in sessionDirectories()) {
            val manifest = manifests[dir.name] ?: savedManifest(dir)
            val recordedBy = manifest?.account
            if (owner != null && recordedBy != null && recordedBy != owner) continue
            if (dir.listFiles()?.any { it.name.endsWith(".body") } == true) return true
        }
        // Bodies the full storage could not take (their folder may not exist).
        for ((sid, held) in inMemory) {
            if (held.isEmpty()) continue
            val recordedBy = manifests[sid]?.account
            if (owner == null || recordedBy == null || recordedBy == owner) return true
        }
        return false
    }

    /**
     * The phone learned that [deleted]'s account is deleted (#777): the
     * person deleted it here, the server refused its sign-in and said so, or
     * a sign-in reached its restore question. Its sessions stay while the
     * account can be restored, and leave the phone when that ends
     * ([DeletedAccount.audioRemovedAt], [removeEnded]).
     */
    fun accountDeleted(deleted: DeletedAccount) {
        val removeAt = deleted.audioRemovedAt ?: return
        if (deleted.account == account) return
        for (dir in sessionDirectories()) {
            val sid = dir.name
            val inMemory = manifests[sid]
            if (inMemory != null) {
                if (inMemory.account == deleted.account) {
                    inMemory.accountDeletedOn = removeAt
                    persist(sid)
                }
            } else {
                val saved = savedManifest(dir) ?: continue
                if (saved.account == deleted.account) {
                    saved.accountDeletedOn = removeAt
                    write(saved)
                }
            }
        }
        removeEnded()
    }

    /**
     * Removes the sessions of deleted accounts whose date has passed (#777):
     * the account can no longer be restored, so their audio can never be
     * sent. Runs at the app's start, when it comes to the front, at every
     * sign-in and when the phone learns of a deletion. Never the signed-in
     * account's.
     */
    fun removeEnded() {
        val current = now()
        for (dir in sessionDirectories()) {
            val manifest = manifests[dir.name] ?: savedManifest(dir) ?: continue
            val end = manifest.accountDeletedOn ?: continue
            if (end > current || manifest.account == account) continue
            forget(dir.name)
        }
    }

    /** Sessions of the signed-in account with chunks still to send (for WorkManager when the app leaves). */
    fun sessionsWithPendingChunks(): List<String> =
        manifests.filter { (sid, m) -> mayUpload(sid) && m.chunks.values.any { it.status == ChunkStatus.PENDING || it.status == ChunkStatus.FAILED } }
            .keys.toList()

    /**
     * WorkManager's pass over one recording (the iPhone's background copy):
     * one attempt per chunk the server does not have, in order; while the
     * first chunk is not stored, only that one. Returns true when nothing is
     * left to send (the work is done), false to be tried again later.
     */
    suspend fun backgroundPass(sessionId: String): Boolean {
        if (manifests[sessionId] == null) {
            val saved = loadManifest(sessionId) ?: return true
            if (saved.isDead) return true
            manifests[sessionId] = saved
        }
        if (!mayUpload(sessionId)) return false
        val manifest = manifests[sessionId] ?: return true
        if (manifest.isDead) return true
        val missing = manifest.chunks.values
            .filter { it.status == ChunkStatus.PENDING || it.status == ChunkStatus.FAILED }
            .map { it.index }.sorted()
        for (index in missing) {
            val m = manifests[sessionId] ?: return true
            val status = m.chunks[index]?.status
            if (status == ChunkStatus.STORED || status == ChunkStatus.BEYOND || status == ChunkStatus.FATAL) continue
            if (!hasBody(sessionId, index)) continue
            val result = attemptUpload(sessionId, index)
            when (result) {
                AttemptResult.Stored -> stored(sessionId, index)
                is AttemptResult.Fatal -> { failFatally(sessionId, index, result.message); return true }
                is AttemptResult.Limit -> reachedLimit(sessionId, index, result.message)
                AttemptResult.Dropped -> drop(sessionId, index)
                AttemptResult.NotFound -> if (sessionNotFound(sessionId, index)) return true
                is AttemptResult.Refused -> sayRefusal(sessionId, result.message)
                AttemptResult.GiveUp, AttemptResult.Retry -> Unit
            }
            // Nothing overtakes the init segment.
            if (index == m.firstIndex && manifests[sessionId]?.chunks?.get(index)?.status != ChunkStatus.STORED) break
        }
        val left = manifests[sessionId]?.chunks?.values?.any {
            (it.status == ChunkStatus.PENDING || it.status == ChunkStatus.FAILED) && hasBody(sessionId, it.index)
        } ?: false
        return !left
    }

    private fun sessionDirectories(): List<File> = root.listFiles()?.filter { it.isDirectory } ?: emptyList()

    private fun stopEveryUpload() {
        workers.values.forEach { it.cancel() }
        workers.clear()
    }

    /** Only the signed-in account's sessions upload, and nothing while held (#763). */
    private fun mayUpload(sessionId: String): Boolean {
        if (isHeld) return false
        val manifest = manifests[sessionId] ?: return false
        return manifest.account == account
    }

    // Worker

    private fun startWorker(sessionId: String) {
        if (workers[sessionId] != null || !mayUpload(sessionId)) return
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try {
                drain(sessionId)
            } finally {
                // No suspension between drain's last check and this line (one thread),
                // so a chunk enqueued meanwhile starts a new worker.
                val me = currentCoroutineContext()[Job]
                if (workers[sessionId] === me) workers.remove(sessionId)
            }
        }
        workers[sessionId] = job
        job.start()
    }

    private suspend fun drain(sessionId: String) {
        while (currentCoroutineContext().isActive) {
            val manifest = manifests[sessionId] ?: return
            val next = manifest.chunks.values.filter { it.status == ChunkStatus.PENDING }.minByOrNull { it.index } ?: return
            if (manifest.chunks.values.any { it.status == ChunkStatus.FATAL }) return
            // Nothing overtakes a given-up init segment.
            if (manifest.chunks[manifest.firstIndex]?.status == ChunkStatus.FAILED) return
            upload(sessionId, next.index)
        }
    }

    private suspend fun upload(sessionId: String, index: Int) {
        var attempt = 0
        val isInit = manifests[sessionId]?.firstIndex == index
        while (currentCoroutineContext().isActive) {
            if (manifests[sessionId]?.chunks?.get(index)?.status == ChunkStatus.STORED) return
            when (val result = attemptUpload(sessionId, index)) {
                AttemptResult.Stored -> { stored(sessionId, index); return }
                is AttemptResult.Fatal -> { failFatally(sessionId, index, result.message); return }
                AttemptResult.GiveUp -> { mark(sessionId, index, ChunkStatus.FAILED); return }
                is AttemptResult.Refused -> { mark(sessionId, index, ChunkStatus.FAILED); sayRefusal(sessionId, result.message); return }
                is AttemptResult.Limit -> { reachedLimit(sessionId, index, result.message); return }
                AttemptResult.Dropped -> { drop(sessionId, index); return }
                AttemptResult.NotFound -> { sessionNotFound(sessionId, index); return }
                AttemptResult.Retry -> {
                    if (isInit && manifests[sessionId]?.closed == false) {
                        // Chunk 0 is never given up while recording. One background copy after the regular retries.
                        if (attempt == RETRY_DELAYS_SECONDS.size) onBackgroundCopy?.invoke(sessionId)
                    } else if (attempt >= RETRY_DELAYS_SECONDS.size || sessionId in degraded) {
                        degraded += sessionId
                        mark(sessionId, index, ChunkStatus.FAILED)
                        onBackgroundCopy?.invoke(sessionId)
                        return
                    }
                    val hurried = pause(sessionId, retryDelay(attempt))
                    attempt = if (hurried) 0 else attempt + 1
                }
            }
        }
    }

    private fun stored(sessionId: String, index: Int) {
        degraded.remove(sessionId)
        mark(sessionId, index, ChunkStatus.STORED)
        bodyFile(sessionId, index).delete()
        inMemory[sessionId]?.remove(index)
    }

    private fun sayRefusal(sessionId: String, message: String) {
        refusals[sessionId] = message
        val recorderSays = onRefusedRecording?.invoke(sessionId) == true
        if (!refusalsSaid.add(sessionId) || recorderSays) return
        onRefused?.invoke(sessionId, message)
    }

    private fun reachedLimit(sessionId: String, index: Int, message: String) {
        val manifest = manifests[sessionId] ?: return
        for (record in manifest.chunks.values) {
            if (record.index >= index && record.status != ChunkStatus.STORED) {
                record.status = ChunkStatus.BEYOND
                bodyFile(sessionId, record.index).delete()
                inMemory[sessionId]?.remove(record.index)
            }
        }
        manifest.limitFrom = minOf(manifest.limitFrom ?: index, index)
        persist(sessionId)
        if (!limitsSaid.add(sessionId)) return
        onLimit?.invoke(sessionId, message)
    }

    private fun drop(sessionId: String, index: Int) {
        mark(sessionId, index, ChunkStatus.BEYOND)
        bodyFile(sessionId, index).delete()
        inMemory[sessionId]?.remove(index)
    }

    private fun failFatally(sessionId: String, index: Int, message: String) {
        mark(sessionId, index, ChunkStatus.FATAL)
        fatalMessages[sessionId] = message
        // Nothing of a dead session can be sent: delete its audio now.
        manifests[sessionId]?.chunks?.keys?.forEach { bodyFile(sessionId, it).delete() }
        inMemory.remove(sessionId)
        onFatal?.invoke(sessionId, message)
    }

    /**
     * 404 `session_not_found`: the session is dead and its pieces leave the
     * phone, but only for a session recorded under the account signed in now
     * (an adopted queue may be another account's). Returns whether it is dead.
     */
    private fun sessionNotFound(sessionId: String, index: Int): Boolean {
        if (!mayUpload(sessionId) || manifests[sessionId]?.adopted == true) {
            mark(sessionId, index, ChunkStatus.FAILED)
            return false
        }
        failFatally(sessionId, index, SESSION_NOT_FOUND_MESSAGE)
        return true
    }

    /** Stop: one more attempt for every chunk the server does not have, in order; a failing init segment holds the rest. */
    private suspend fun finalPass(sessionId: String) {
        val manifest = manifests[sessionId] ?: return
        if (manifest.chunks.values.any { it.status == ChunkStatus.FATAL }) return
        val missing = manifest.chunks.values.filter { it.status != ChunkStatus.STORED && it.status != ChunkStatus.BEYOND }
            .map { it.index }.sorted()
        for (index in missing) {
            val status = manifests[sessionId]?.chunks?.get(index)?.status
            if (!currentCoroutineContext().isActive || status == ChunkStatus.STORED || status == ChunkStatus.BEYOND) continue
            val isInit = index == manifest.firstIndex
            if (!hasBody(sessionId, index)) {
                if (isInit) return
                continue
            }
            when (val result = attemptUpload(sessionId, index)) {
                AttemptResult.Stored -> stored(sessionId, index)
                is AttemptResult.Fatal -> { failFatally(sessionId, index, result.message); return }
                is AttemptResult.Limit -> reachedLimit(sessionId, index, result.message)
                AttemptResult.Dropped -> drop(sessionId, index)
                AttemptResult.NotFound -> if (sessionNotFound(sessionId, index) || isInit) return
                AttemptResult.GiveUp, AttemptResult.Retry, is AttemptResult.Refused -> {
                    if (result is AttemptResult.Refused) refusals[sessionId] = result.message
                    mark(sessionId, index, ChunkStatus.FAILED)
                    if (isInit) return
                }
            }
        }
    }

    /** Chunks still missing after [settle] stay queued: a relaunch, WorkManager or a resumed recording sends them. */
    private fun requeueMissing(sessionId: String) {
        val manifest = manifests[sessionId] ?: return
        if (manifest.chunks.values.any { it.status == ChunkStatus.FATAL }) return
        for (record in manifest.chunks.values) {
            if (record.status == ChunkStatus.FAILED && hasBody(sessionId, record.index)) record.status = ChunkStatus.PENDING
        }
        persist(sessionId)
    }

    private suspend fun attemptUpload(sessionId: String, index: Int): AttemptResult {
        val lock = sendLocks.getOrPut(sessionId) { Mutex() }
        return lock.withLock {
            val manifest = manifests[sessionId]
            val record = manifest?.chunks?.get(index)
            when {
                manifest == null || record == null || !mayUpload(sessionId) -> AttemptResult.GiveUp
                // A background pass may have stored it while this one waited.
                record.status == ChunkStatus.STORED -> AttemptResult.Stored
                !hasBody(sessionId, index) -> AttemptResult.GiveUp
                else -> {
                    record.attempts += 1
                    val began = now()
                    try {
                        val file = bodyFile(sessionId, index)
                        val held = writeHeldBody(sessionId, index)
                        val answer = transport(UploadRequest(manifest.uploadUrl, record.contentType, file, held))
                        val result = classify(answer.status, answer.body)
                        if (result == AttemptResult.Stored) manifests[sessionId]?.lastUploadAt = began
                        result
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: IOException) {
                        AttemptResult.Retry
                    } catch (_: RuntimeException) {
                        // Not a transport failure (found on the emulator: a URL the client could not parse
                        // ended the app). The chunk stays on disk, given up; nothing crashes.
                        AttemptResult.GiveUp
                    }
                }
            }
        }
    }

    private fun mark(sessionId: String, index: Int, status: ChunkStatus) {
        manifests[sessionId]?.chunks?.get(index)?.status = status
        if (status == ChunkStatus.STORED) refusals.remove(sessionId)
        persist(sessionId)
    }

    // Files

    private fun directory(sessionId: String) = File(root, sessionId)

    private fun bodyFile(sessionId: String, index: Int) = File(directory(sessionId), "chunk_$index.body")

    private fun hasBody(sessionId: String, index: Int): Boolean =
        inMemory[sessionId]?.containsKey(index) == true || bodyFile(sessionId, index).exists()

    /**
     * A body held in memory is written again before each attempt: on success
     * it leaves memory and the file is sent (null); else the bytes are.
     */
    private fun writeHeldBody(sessionId: String, index: Int): ByteArray? {
        val bytes = inMemory[sessionId]?.get(index) ?: return null
        return try {
            directory(sessionId).mkdirs()
            writeAtomically(bodyFile(sessionId, index), bytes)
            inMemory[sessionId]?.remove(index)
            persist(sessionId)
            null
        } catch (_: IOException) {
            bytes
        }
    }

    /**
     * A folder whose manifest is missing or unreadable (the storage was full
     * when it was written) but which still holds chunk bodies: a manifest made
     * from them, every body pending, the session closed, its account unknown
     * (the first account that signs in takes it, as a queue from an earlier
     * build). Each body's boundary comes from its first line. Null when the
     * folder holds no body.
     */
    private fun rebuiltManifest(dir: File): Manifest? {
        val bodies = dir.listFiles()?.mapNotNull { f ->
            BODY_NAME.find(f.name)?.groupValues?.get(1)?.toIntOrNull()?.let { it to f }
        }.orEmpty()
        if (bodies.isEmpty()) return null
        val chunks = mutableMapOf<Int, ChunkRecord>()
        for ((index, file) in bodies) {
            val boundary = runCatching {
                file.inputStream().use { input -> input.bufferedReader(Charsets.ISO_8859_1).readLine() }
            }.getOrNull()?.removePrefix("--")?.takeIf { it.startsWith("loore-") } ?: continue
            chunks[index] = ChunkRecord(index, ChunkStatus.PENDING, "multipart/form-data; boundary=$boundary")
        }
        if (chunks.isEmpty()) return null
        return Manifest(dir.name, chunkPath(dir.name), chunks, closed = true, firstIndex = chunks.keys.min())
    }

    private fun persist(sessionId: String) {
        manifests[sessionId]?.let(::write)
    }

    private fun write(manifest: Manifest) {
        try {
            directory(manifest.sessionId).mkdirs()
            writeAtomically(File(directory(manifest.sessionId), "manifest.json"), manifest.toJson().toString().toByteArray())
        } catch (_: IOException) {
            // The next write tries again.
        }
    }

    private fun loadManifest(sessionId: String): Manifest? = savedManifest(directory(sessionId))

    private fun savedManifest(dir: File): Manifest? {
        val file = File(dir, "manifest.json")
        if (!file.exists()) return null
        return runCatching { Manifest.fromJson(LooreJson.parseObject(file.readText())) }.getOrNull()
    }

    private fun writeAtomically(target: File, bytes: ByteArray) {
        val tmp = File(target.parentFile, target.name + ".tmp")
        tmp.writeBytes(bytes)
        if (!tmp.renameTo(target)) {
            target.delete()
            if (!tmp.renameTo(target)) throw IOException("rename failed")
        }
    }
}

/** The multipart body of one chunk upload: the file first, then the fields, as the iPhone sends them. */
internal object Multipart {
    fun body(boundary: String, chunk: RecordedChunk, deviceKey: String): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        fun line(s: String) = out.write((s + "\r\n").toByteArray(Charsets.UTF_8))
        line("--$boundary")
        line("Content-Disposition: form-data; name=\"chunk\"; filename=\"chunk_${chunk.index}.mp4\"")
        line("Content-Type: audio/mp4")
        line("")
        out.write(chunk.data)
        line("")
        for ((name, value) in listOf("chunk_index" to chunk.index.toString(), "mime_type" to "audio/mp4", "device_key" to deviceKey)) {
            line("--$boundary")
            line("Content-Disposition: form-data; name=\"$name\"")
            line("")
            line(value)
        }
        line("--$boundary--")
        return out.toByteArray()
    }
}

/**
 * This phone's recording key (#388), one per install: `device_key` in init,
 * claim, each chunk and finalize. The app keeps it in its own preferences
 * file that is not backed up.
 */
object RecordingDevice {
    const val TAKEN_OVER_CODE = "session_taken_over"
    const val TAKEN_OVER_MESSAGE =
        "This recording was continued in another tab or on another device, so recording stopped here. Any audio this phone had not sent yet is not part of it."
    const val PREFS_KEY = "loore_recording_device_key"

    fun newKey(): String = UUID.randomUUID().toString().uppercase()
}
