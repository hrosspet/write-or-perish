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
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.LooreJson
import org.loore.core.json.array
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.long
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiError
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.util.UUID

/**
 * The persisted upload queue for recorded chunks (design §3.12; port of the
 * iPhone's `ChunkUploader`).
 *
 * **What leaves the phone** (A.247). A chunk's audio is deleted here only
 * once the server has confirmed that very audio: its answer names the SHA-256
 * the chunk was sent with. (An older server names none; there a 2xx counts, as
 * before.) It also goes when the person discards the recording on this phone,
 * and at their own Logout. Every other answer keeps it, and it is sent again:
 * with the next chunks, at Stop, when the connection or the app comes back,
 * with the next recording, by WorkManager, and at every launch.
 *
 * - Each chunk's multipart body is written to [root] first (the app passes a
 *   folder in `noBackupFilesDir`, credential-encrypted storage that opens at
 *   the first unlock, so uploads work while the phone is locked).
 * - One worker per session uploads in index order, so chunk 0 (the init
 *   segment) always lands first. Nothing of its stream overtakes it: while
 *   recording it is retried every 16 s at most and never given up; once it is
 *   given up (after Stop), later chunks wait behind it.
 * - The web's retry schedule (4 retries, 2/4/8/16 s). A chunk that still
 *   fails gets a background copy: on Android WorkManager work for its
 *   recording ([onBackgroundCopy], [backgroundPass]).
 * - [settle] (Stop) makes one more attempt for every chunk the server does
 *   not have, up to the first one that gets no answer at all. A chunk still
 *   missing stays queued on disk and is reported, so the caller does not
 *   finalize without it.
 * - The server has a place for every chunk, also after another device went on
 *   with the recording or ended it, and says what became of the recording
 *   ([RecordingState], [heard]): then recording stops here ([onElsewhere],
 *   [onLimit]) and what is left goes on being sent. A chunk without a place in
 *   its recording gets one of its own, which is released once all is sent.
 * - When nobody here records a session any more ([letGo], and every session
 *   found at a launch), the rest is sent, then the session is released on the
 *   server, so that it is offered to the person at once, and forgotten here.
 * - `init_parse_failed` on chunk 0 stops the recording ([onFatal]); a server
 *   before A.247 may refuse more: past what one recording may hold
 *   (`chunk_index_out_of_range`, `recording_too_large`, `chunk_too_large`:
 *   [onLimit], and [UploadOutcome.totalForFinalize] counts the chunks before),
 *   or because another device continued or ended the session. All of it stays
 *   on the phone for the next launch.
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
 *   cleanly.
 * - A session folder whose manifest is missing or can't be read belongs to the
 *   account that its bodies name (`recorded_by`), and its manifest is made
 *   again from them. When they name none, or two, whoever signs in or out,
 *   they are not sent and not deleted; those that name none go once the
 *   server let an account continue that recording here ([manifestOf]).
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
         * The first numbers of two stretches of a recording are this far apart
         * on the server (A.247): what one device records after a start or after
         * one "Continue recording" is a stretch. A server before it counts on
         * without a gap, so there everything is one stretch.
         */
        const val STRETCH_STEP = 10_000

        /** No sign of the recording reached the server for this long while audio waits here (A.247, [isQuiet]). */
        val QUIET_AFTER: Duration = Duration.ofSeconds(60)

        /** The codes for a chunk past what one recording may hold. Keyed on the code, never the words. */
        val LIMIT_CODES = setOf("chunk_index_out_of_range", "recording_too_large", "chunk_too_large")
        const val DIGEST_MISMATCH_CODE = "digest_mismatch"
        const val DISCARDED_CODE = "session_discarded"
        const val SESSION_NOT_FOUND_CODE = "session_not_found"

        /** 400: the recording is over on the server (completed or failed), and takes no more. */
        const val SESSION_NOT_ACTIVE_CODE = "session_not_active"
        const val LONGEST_RECORDING_MESSAGE =
            "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved."
        const val LIMIT_MESSAGE = "This recording is larger than Loore accepts. Everything before this part is saved."
        const val REFUSED_MESSAGE = "Loore can't take this recording right now."

        /** After the server's words at a refusal, which name only its reason (#755). */
        const val KEPT_MESSAGE = "What you recorded is kept on this phone, and Loore tries again later."
        const val STORAGE_FULL_MESSAGE =
            "This phone's storage is full, so recording stopped here. What you recorded so far is being sent to Loore; " +
                "free up some space so nothing is lost if the app closes."

        /** A rebuilt manifest's upload path: the Voice backend's, resolved on the signed-in backend. */
        fun chunkPath(sessionId: String): String = "/api/drafts/streaming/$sessionId/audio-chunk"

        private val BODY_NAME = Regex("""^chunk_(\d+)\.body$""")

        private fun stretchOf(index: Int): Int = index / STRETCH_STEP

        /**
         * Maps an upload answer (design §3.12's table; A.247). [sha256]: the
         * digest the chunk was sent with, null for a body that named none.
         */
        internal fun classify(status: Int, body: ByteArray, sha256: String? = null): AttemptResult {
            val json = runCatching { LooreJson.parseObject(String(body, Charsets.UTF_8)) }.getOrNull()
            val code = json?.string("code")
            fun words(key: String) = json?.string(key)?.takeIf { it.contains(' ') }
            return when (status) {
                in 200..299 -> {
                    val held = json?.string("sha256")
                    when {
                        // Not the server's answer: nothing says that it has the audio.
                        json == null -> AttemptResult.Retry
                        held == null -> AttemptResult.Stored()
                        sha256 != null && !held.equals(sha256, ignoreCase = true) -> AttemptResult.Retry
                        else -> AttemptResult.Stored(
                            storedIn = json.string("session_id"),
                            state = RecordingState.from(json.string("recording")),
                            message = words("message"),
                            byDigest = true,
                        )
                    }
                }
                400 -> when {
                    code == DIGEST_MISMATCH_CODE -> AttemptResult.Retry
                    code != null && code in LIMIT_CODES -> AttemptResult.Limit(
                        words("error") ?: if (code == "chunk_index_out_of_range") LONGEST_RECORDING_MESSAGE else LIMIT_MESSAGE,
                    )
                    code == "init_parse_failed" -> {
                        val detail = json.string("detail") ?: "unknown parse error"
                        AttemptResult.Fatal("Your audio recording could not be processed. Please try recording again. ($detail)")
                    }
                    code == SESSION_NOT_ACTIVE_CODE -> AttemptResult.Over
                    else -> AttemptResult.GiveUp
                }
                413 -> if (code != null && code in LIMIT_CODES) AttemptResult.Limit(words("error") ?: LIMIT_MESSAGE) else AttemptResult.GiveUp
                401 -> AttemptResult.SignedOut
                // A recording that held no audio for too long, refused as a new start would be.
                402, 429 -> AttemptResult.Refused((words("message") ?: words("error") ?: REFUSED_MESSAGE) + " " + KEPT_MESSAGE)
                // Keyed on the code: a 404 without it (a proxy, a moved route) says nothing about the recording.
                404 -> when (code) {
                    DISCARDED_CODE -> AttemptResult.Discarded
                    SESSION_NOT_FOUND_CODE -> AttemptResult.Elsewhere(RecordingState.ENDED)
                    else -> AttemptResult.GiveUp
                }
                409 -> if (code == RecordingDevice.TAKEN_OVER_CODE) AttemptResult.Elsewhere(RecordingState.CONTINUED) else AttemptResult.Retry
                403, 422 -> AttemptResult.GiveUp
                else -> AttemptResult.Retry
            }
        }
    }

    /**
     * `FAILED`: given up for now. `FATAL`: the server could not read it.
     * `BEYOND`: a server before A.247 takes no more of its recording. The last
     * two are not sent again before the next launch. The audio of all but
     * `STORED` is on the phone.
     */
    enum class ChunkStatus { PENDING, STORED, FAILED, FATAL, BEYOND }

    data class ChunkRecord(
        val index: Int,
        var status: ChunkStatus,
        val contentType: String,
        var attempts: Int = 0,
        val bytes: Int = 0,
        /** SHA-256 (hex) of the audio, until it is stored. Null: a body an earlier build wrote ([nameDigest]). */
        var sha256: String? = null,
        /** The recording of its own the server put it into, when it had no place in the one it was recorded for. */
        var movedTo: String? = null,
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
        /** The account the session was recorded under (#763). */
        var account: Int? = null,
        /** The session's next index on the server when this phone last opened it. */
        var serverHeld: Int? = null,
        /** Taken by the first account that signed in from an earlier build. */
        var adopted: Boolean? = null,
        /** When the account it was recorded under can no longer be restored (#777). */
        var accountDeletedOn: Instant? = null,
        /** Recordings of their own that took chunks of this one ([ChunkRecord.movedTo]) and are not released yet. */
        val toRelease: MutableSet<String> = mutableSetOf(),
        /** The server's sentences the person was told about this recording: each once. */
        val said: MutableSet<String> = mutableSetOf(),
    ) {
        // Known only while the app runs: after a launch nobody records what is on the disk.

        /** Nobody here records it any more, and it was not finalized ([letGo]). */
        var left = false

        /** Finalized ([finished]). */
        var finished = false
        val isOver: Boolean get() = left || finished

        /** It turned out to be another device's, or ended: what the person was told. Not this phone's to finalize. */
        var elsewhere: String? = null

        /** The first number that is no part of the recording, which was full before it. */
        var fullFrom: Int? = null

        /** A server before A.247 refuses what comes from [fullFrom] on; a later one keeps it as a recording of its own. */
        var refusesFromThere = false

        /** The session's chunks on the server that this manifest has no record of. */
        val priorCount: Int
            get() {
                val held = serverHeld ?: firstIndex
                return held - chunks.keys.count { it < held }
            }

        /** Whether [index] is a part of what this phone's Stop finalizes: its latest stretch, up to the recording's limit. */
        fun isPart(index: Int): Boolean = stretchOf(index) == stretchOf(firstIndex) && index < (fullFrom ?: Int.MAX_VALUE)

        /**
         * Whether [index] waits for the first chunk of its stream (the init
         * segment, without which it can't be read), as far as this phone
         * recorded it: a chunk of an earlier stretch has its own.
         */
        fun waitsForFirst(index: Int): Boolean {
            val first = if (index >= firstIndex) firstIndex else chunks.keys.filter { stretchOf(it) == stretchOf(index) }.min()
            val status = chunks[first]?.status ?: return false
            return first != index && status != ChunkStatus.STORED
        }

        fun toJson(): JsonObject = buildJsonObject {
            put("sessionId", sessionId)
            put("uploadURL", uploadUrl)
            put("chunks", buildJsonObject {
                for ((i, r) in chunks) put(i.toString(), buildJsonObject {
                    put("index", r.index); put("status", r.status.name); put("contentType", r.contentType)
                    put("attempts", r.attempts); put("bytes", r.bytes)
                    r.sha256?.let { put("sha256", it) }
                    r.movedTo?.let { put("movedTo", it) }
                })
            })
            put("closed", closed)
            put("firstIndex", firstIndex)
            account?.let { put("account", it) }
            serverHeld?.let { put("serverHeld", it) }
            adopted?.let { put("adopted", it) }
            accountDeletedOn?.let { put("accountDeletedOn", it.toEpochMilli()) }
            if (toRelease.isNotEmpty()) put("toRelease", JsonArray(toRelease.map { JsonPrimitive(it) }))
            if (said.isNotEmpty()) put("said", JsonArray(said.map { JsonPrimitive(it) }))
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
                    chunks[index] = ChunkRecord(
                        index, status, c.string("contentType") ?: "", c.int("attempts") ?: 0, c.int("bytes") ?: 0,
                        c.string("sha256"), c.string("movedTo"),
                    )
                }
                return Manifest(
                    sid, url, chunks, o.bool("closed") ?: false, o.int("firstIndex") ?: 0, o.int("account"),
                    o.int("serverHeld"), o.bool("adopted"), o.long("accountDeletedOn")?.let(Instant::ofEpochMilli),
                    o.texts("toRelease"), o.texts("said"),
                )
            }

            private fun JsonObject.texts(key: String): MutableSet<String> =
                array(key)?.mapNotNull { (it as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content }?.toMutableSet() ?: mutableSetOf()
        }
    }

    /** One prepared upload: POST [url] with the multipart [body]. */
    class UploadRequest(val url: String, val contentType: String, val body: ByteArray)

    class UploadAnswer(val status: Int, val body: ByteArray)

    internal sealed interface AttemptResult {
        /**
         * The server has the audio. [storedIn]: the recording that holds it
         * (null from a server before A.247, which names no digest either).
         */
        data class Stored(
            val storedIn: String? = null,
            val state: RecordingState = RecordingState.OPEN,
            val message: String? = null,
            val byDigest: Boolean = false,
        ) : AttemptResult

        /** Another pass stored it while this one waited. */
        data object Already : AttemptResult
        data object Retry : AttemptResult

        /** No answer at all: no connection, or it broke off. */
        data object NoAnswer : AttemptResult
        data object GiveUp : AttemptResult

        /** 401: the sign-in has ended. */
        data object SignedOut : AttemptResult
        data class Fatal(val message: String) : AttemptResult
        data class Refused(val message: String) : AttemptResult

        /** 400 `session_not_active`: given up like [GiveUp], and [UploadOutcome.isOver] says why. */
        data object Over : AttemptResult

        /** The recording takes no more, this chunk included. */
        data class Limit(val message: String) : AttemptResult

        /** A server before A.247: another device has the recording, or it has ended. */
        data class Elsewhere(val state: RecordingState) : AttemptResult

        /** The person discarded the recording on this phone. */
        data object Discarded : AttemptResult
    }

    /** Sends one prepared upload; throws [IOException] on a transport error. Injectable for tests. */
    var transport: suspend (UploadRequest) -> UploadAnswer = { throw IOException("no transport") }

    /**
     * `POST …/release {device_key}`: this phone records the session no more, so
     * every device is offered it at once. Returns whether the server answered,
     * whatever it said (another device's, or ended: nothing to release).
     */
    var release: suspend (String) -> Boolean = { true }

    /** Milliseconds to wait before retry `n` (tests shorten it). */
    var retryDelay: (Int) -> Long = { (RETRY_DELAYS_SECONDS[minOf(it, RETRY_DELAYS_SECONDS.size - 1)] * 1000).toLong() }

    /** The clock (tests move it). */
    var now: () -> Instant = Instant::now

    /** The server could not read the recording's first chunk (session id, message): recording stops, the audio stays. */
    var onFatal: ((String, String) -> Unit)? = null

    /**
     * Called once per recording when it turned out to be another device's, or
     * ended (session id, the sentence for the person): recording stops here,
     * and nothing is finalized (A.247).
     */
    var onElsewhere: ((String, String) -> Unit)? = null

    /** A sentence of the server's for the person (session id, text), each once per recording. A running recording goes on. */
    var onMessage: ((String, String) -> Unit)? = null

    /** 401 on a chunk (once until an account signs in again): the person is signed out. The queue stays. */
    var onSignedOut: ((String) -> Unit)? = null

    /** Called once per session when the server refuses its audio for the usage limit or open recordings (402, 429). */
    var onRefused: ((String, String) -> Unit)? = null

    /**
     * Asked before [onRefused] (#755): a recorder that records the session, or
     * is stopping it, returns true. It stops, and its [settle] reports the
     * words ([UploadOutcome.refusal]).
     */
    var onRefusedRecording: ((String) -> Boolean)? = null

    /** Called once per session when the recording has reached what one recording may hold. */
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

    /** The server confirms chunks by their digest (A.247); false until an answer has shown it. */
    var confirmsByDigest: Boolean = false
        private set

    private val heldSessions = mutableSetOf<String>()
    private val refusalsSaid = mutableSetOf<String>()

    /** Each session's last refusal, until the server stores a chunk of it. */
    private val refusals = mutableMapOf<String, String>()
    private val limitsSaid = mutableSetOf<String>()

    /** Sessions that the server has ended ([AttemptResult.Over]). */
    private val overSessions = mutableSetOf<String>()
    private val manifests = mutableMapOf<String, Manifest>()
    private val workers = mutableMapOf<String, Job>()

    /** Releases on their way, one per recording that is over here. */
    private val releases = mutableMapOf<String, Job>()

    /** Recordings a recorder on this phone is about to claim ([beforeClaim]): none of them is released meanwhile. */
    private val claiming = mutableSetOf<String>()

    /** Pauses between two attempts, under way now ([sendNow] ends them). */
    private val pauses = mutableMapOf<String, CompletableDeferred<Unit>>()
    private val fatalMessages = mutableMapOf<String, String>()

    /** Sessions where a chunk already used up its retries: later chunks get one attempt each. */
    private val degraded = mutableSetOf<String>()

    /** Chunks given up only because no answer came: they go again with the first sign of a connection. */
    private val unanswered = mutableMapOf<String, MutableSet<Int>>()

    /** Sessions whose last answer was a 401. */
    private val signedOut = mutableSetOf<String>()

    /** When the server last confirmed a chunk of the session, or the session was opened here. */
    private val lastSign = mutableMapOf<String, Instant>()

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
        if (manifests[sessionId] == null) manifestOf(sessionId, continuedBy = account)?.let { manifests[sessionId] = it }
        heldSessions.remove(sessionId)
        claiming.remove(sessionId)
        lastSign[sessionId] = now()
        val manifest = manifests[sessionId]
        val first = if (manifest == null) {
            // Past bodies of another account, too: no file is written over.
            val next = maxOf(firstIndex, (bodies(sessionId).maxOrNull() ?: -1) + 1)
            manifests[sessionId] = Manifest(sessionId, uploadUrl, firstIndex = next, serverHeld = firstIndex, account = account)
            persist(sessionId)
            next
        } else {
            // What waits here gets another chance, as at a launch.
            revive(manifest)
            val next = maxOf(firstIndex, ((manifest.chunks.keys + bodies(sessionId)).maxOrNull() ?: -1) + 1)
            manifest.serverHeld = maxOf(manifest.serverHeld ?: manifest.firstIndex, firstIndex)
            manifest.firstIndex = next
            manifest.uploadUrl = uploadUrl
            manifest.account = account
            manifest.adopted = null
            manifest.accountDeletedOn = null
            manifest.closed = false
            manifest.left = false
            manifest.finished = false
            persist(sessionId)
            startWorker(sessionId)
            next
        }
        // A new recording is also another chance for the ones left here.
        tryAgain()
        return first
    }

    /** Writes the chunk to disk and schedules its upload. */
    fun enqueue(sessionId: String, chunk: RecordedChunk) {
        val manifest = manifests[sessionId] ?: return
        // A number this phone already used in the session is never written again (#754).
        if (manifest.chunks[chunk.index] != null) return
        val boundary = "loore-" + UUID.randomUUID().toString()
        val contentType = "multipart/form-data; boundary=$boundary"
        val digest = Multipart.digest(chunk.data)
        val body = Multipart.body(boundary, chunk, deviceKey, digest, recordedBy(manifest))
        try {
            directory(sessionId).mkdirs()
            writeAtomically(bodyFile(sessionId, chunk.index), body)
        } catch (_: IOException) {
            // The storage is full: the bytes stay in memory and are sent from there.
            inMemory.getOrPut(sessionId) { mutableMapOf() }[chunk.index] = body
            if (storageFullSaid.add(sessionId)) onStorageFull?.invoke(sessionId)
        }
        val refused = manifest.refusesFromThere && !manifest.isPart(chunk.index)
        manifest.chunks[chunk.index] = ChunkRecord(
            chunk.index, if (refused) ChunkStatus.BEYOND else ChunkStatus.PENDING, contentType, bytes = chunk.data.size, sha256 = digest,
        )
        persist(sessionId)
        startWorker(sessionId)
    }

    /** No more chunks for this session. */
    fun close(sessionId: String) {
        manifests[sessionId]?.closed = true
        persist(sessionId)
    }

    /**
     * Waits until every chunk of a closed session is stored or given up, then
     * gives every missing chunk one more attempt, up to the first that gets no
     * answer: without a connection Stop does not wait for each one. Missing
     * chunks stay queued on disk.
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
        wrapUp(sessionId)
        return result
    }

    /**
     * Nobody on this phone records [sessionId] any more, and it was not
     * finalized (left, stopped without a connection, another device's now):
     * what is left goes on being sent; then the server is told, so that the
     * recording is offered to the person at once, and it is forgotten here.
     */
    fun letGo(sessionId: String) {
        val claimed = claiming.remove(sessionId)
        val manifest = manifests[sessionId]
        if (manifest == null) {
            // Nothing of it is here, but its claim may have reached the server.
            if (claimed && !isHeld) scope.launch { released(sessionId) }
            return
        }
        manifest.left = true
        goOn(sessionId)
    }

    /**
     * As [letGo], also when nothing of it is here any more: a live conversation says only
     * after its end whether something of its recording is to be offered. Returns once the
     * server is told, or can't be now.
     */
    suspend fun offer(sessionId: String) {
        val manifest = manifests[sessionId]
        if (manifest == null) {
            if (!isHeld) released(sessionId)
            return
        }
        manifest.finished = false
        letGo(sessionId)
        awaitRelease(sessionId)
    }

    /**
     * [sessionId] is finalized: it is forgotten here once nothing of it is left
     * to send (chunks of an earlier stretch, or from after the recording was full).
     */
    fun finished(sessionId: String) {
        val manifest = manifests[sessionId] ?: return
        manifest.finished = true
        goOn(sessionId)
    }

    private fun goOn(sessionId: String) {
        close(sessionId)
        startWorker(sessionId)
        wrapUp(sessionId)
    }

    /**
     * A recorder on this phone is about to claim [sessionId] ("Continue
     * recording"). A release on its way is waited for, and none is begun until
     * [open] or [letGo]: arriving after the claim, it would offer a recording
     * that is being recorded to every device.
     */
    suspend fun beforeClaim(sessionId: String) {
        claiming += sessionId
        releases[sessionId]?.join()
    }

    /** Returns once what is left of [sessionId] is sent and the server told, or that can't be done now. */
    suspend fun awaitRelease(sessionId: String) {
        workers[sessionId]?.join()
        releases[sessionId]?.join()
    }

    /** The same for every recording nobody records here any more: the list of interrupted ones is asked for after it. */
    suspend fun awaitReleases() = manifests.filterValues { it.isOver }.keys.toList().forEach { awaitRelease(it) }

    /** Whether [sessionId] was stopped here just now, and is not finalized or let go of yet. */
    fun isStopping(sessionId: String): Boolean = manifests[sessionId]?.let { it.closed && !it.isOver } == true

    /**
     * Whether [sessionId] is this phone's own business now: recorded, being
     * stopped, or its rest being sent. It is not offered here meanwhile. Once
     * the sending has failed it is offered again.
     */
    fun hasInHand(sessionId: String): Boolean {
        val manifest = manifests[sessionId] ?: return false
        return !manifest.isOver || workers[sessionId] != null
    }

    /**
     * Sends what this phone still has of a recording nobody records or
     * finishes here, so that whoever asks for its text gets all of it.
     * Returns whether nothing of it waits here any more.
     */
    suspend fun sendRest(sessionId: String): Boolean {
        val manifest = manifests[sessionId] ?: return true
        if (!manifest.isOver) return false
        if (waiting(sessionId).isNotEmpty()) settle(sessionId)
        wrapUp(sessionId)
        awaitRelease(sessionId)
        return !hasUnsent(sessionId)
    }

    /**
     * The connection or the app is back, or a new recording begins: what
     * waits here of recordings nobody records any more is tried again.
     */
    fun tryAgain() {
        for ((sessionId, manifest) in manifests.toMap()) {
            if (!manifest.isOver || !mayUpload(sessionId) || workers[sessionId] != null) continue
            for (record in manifest.chunks.values) {
                if (record.status == ChunkStatus.FAILED && hasBody(sessionId, record.index)) record.status = ChunkStatus.PENDING
            }
            degraded.remove(sessionId)
            goOn(sessionId)
        }
    }

    /**
     * Whether the server has heard nothing of [sessionId] for [QUIET_AFTER]
     * although audio of it waits here (A.247): then it is told that this phone
     * still holds the recording ([SignsOfLife]).
     */
    fun isQuiet(sessionId: String): Boolean {
        if (waiting(sessionId).isEmpty()) return false
        val since = lastSign[sessionId] ?: return true
        return Duration.between(since, now()) >= QUIET_AFTER
    }

    /** Whether audio of [sessionId] waits on this phone. */
    fun hasUnsent(sessionId: String): Boolean = waiting(sessionId).isNotEmpty()

    /** When the server last confirmed a chunk of [sessionId], or it was opened here. */
    fun lastConfirmed(sessionId: String): Instant? = lastSign[sessionId]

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
            manifest.closed && mayUpload(sessionId) && waiting(sessionId).isNotEmpty()
        }.keys.toList()
        return waiting.map { scope.launch { settle(it); awaitRelease(it) } }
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

    /** What Stop needs to know. Chunks of an earlier stretch still on the phone do not hold it up: they come late. */
    fun outcome(sessionId: String): UploadOutcome {
        val manifest = manifests[sessionId] ?: return UploadOutcome(produced = 0, stored = 0, failed = emptyList(), gone = true)
        val chunks = manifest.chunks.values.toList()
        val failed = chunks.filter { manifest.isPart(it.index) && it.status != ChunkStatus.STORED && it.status != ChunkStatus.BEYOND }
            .map { it.index }.sorted()
        val here = chunks.filter { stretchOf(it.index) == stretchOf(manifest.firstIndex) && it.status == ChunkStatus.STORED && it.movedTo == null }
        return UploadOutcome(
            produced = chunks.size,
            stored = chunks.count { it.status == ChunkStatus.STORED },
            failed = failed,
            fatalMessage = if (chunks.any { it.status == ChunkStatus.FATAL }) fatalMessages[sessionId] else null,
            prior = manifest.priorCount,
            beyond = chunks.count { it.status == ChunkStatus.BEYOND },
            refusal = if (failed.isEmpty()) null else refusals[sessionId],
            totalForFinalize = maxOf(manifest.firstIndex, (here.maxOfOrNull { it.index } ?: -1) + 1),
            elsewhere = manifest.elsewhere,
            gone = isHeld,
            isOver = sessionId in overSessions,
        )
    }

    /** Forgets a session and deletes its files: the person discarded it on this phone, or nothing of it is left to send. */
    fun forget(sessionId: String) {
        val manifest = manifests[sessionId] ?: manifestOf(sessionId)
        workers.remove(sessionId)?.cancel()
        dropFromMemory(sessionId)
        storageFullSaid.remove(sessionId)
        delete(sessionId, manifest)
    }

    private fun dropFromMemory(sessionId: String) {
        manifests.remove(sessionId)
        fatalMessages.remove(sessionId)
        refusals.remove(sessionId)
        degraded.remove(sessionId)
        unanswered.remove(sessionId)
        signedOut.remove(sessionId)
        lastSign.remove(sessionId)
        limitsSaid.remove(sessionId)
        overSessions.remove(sessionId)
        heldSessions.remove(sessionId)
    }

    /**
     * An account signed in (at launch, or again after a sign-out): what a
     * killed app, or a sign-out the person did not ask for, left of this
     * account's recordings is sent, and each recording is then released on the
     * server, however long ago it was made: nobody here records it any more
     * (a recording another device has meanwhile stays with that device).
     */
    fun resumePending(account: Int? = null) {
        this.account = account
        isHeld = false
        signedOut.clear()
        // One a recorder still writes stays as it is; the others are read from the disk.
        heldSessions.filter { manifests[it]?.closed != false }.forEach(::dropFromMemory)
        heldSessions.clear()
        removeEnded()
        for ((sid, manifest) in manifests) {
            if (manifest.account == account && manifest.accountDeletedOn != null) {
                manifest.accountDeletedOn = null
                persist(sid)
            }
        }
        for (sid in sessions()) {
            if (manifests[sid] != null) continue
            val manifest = manifestOf(sid)
            if (manifest == null) {
                delete(sid, null)
                continue
            }
            val owner = manifest.account
            if (owner != null && owner != account) continue
            if (owner == null && account != null) manifest.adopted = true
            manifest.account = account
            manifest.accountDeletedOn = null
            takeUp(manifest)
        }
        for ((sid, manifest) in manifests.toMap()) if (manifest.isOver) goOn(sid) else startWorker(sid)
    }

    /** A recording from the disk, which no recorder here writes. */
    private fun takeUp(manifest: Manifest) {
        revive(manifest)
        manifest.left = true
        manifest.closed = true
        manifests[manifest.sessionId] = manifest
        persist(manifest.sessionId)
    }

    /**
     * What was given up or refused gets another chance. A chunk without its
     * audio (an earlier build deleted it, or it never reached the full
     * storage) can't be sent: it would hold up the recording for good.
     */
    private fun revive(manifest: Manifest) {
        val sessionId = manifest.sessionId
        for (record in manifest.chunks.values.toList()) {
            when {
                // The app ended between the answer and the deletion.
                record.status == ChunkStatus.STORED -> bodyFile(sessionId, record.index).delete()
                hasBody(sessionId, record.index) -> record.status = ChunkStatus.PENDING
                else -> manifest.chunks.remove(record.index)
            }
        }
        manifest.elsewhere = null
        manifest.fullFrom = null
        manifest.refusesFromThere = false
        fatalMessages.remove(sessionId)
        limitsSaid.remove(sessionId)
        degraded.remove(sessionId)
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
        for (sid in sessions()) {
            val manifest = manifests[sid] ?: manifestOf(sid)
            if (owner == null || manifest?.account == null || manifest.account == owner) delete(sid, manifest)
        }
        manifests.clear()
        fatalMessages.clear()
        refusalsSaid.clear()
        refusals.clear()
        limitsSaid.clear()
        overSessions.clear()
        degraded.clear()
        unanswered.clear()
        signedOut.clear()
        lastSign.clear()
        claiming.clear()
        heldSessions.clear()
        account = null
        isHeld = false
        storageFullSaid.clear()
    }

    /** Whether this phone holds audio that [reset] for [owner] would delete before it has reached the server. */
    fun holdsUnsentAudio(owner: Int?): Boolean = sessions().any { sid ->
        val manifest = if (bodies(sid).isEmpty()) null else manifests[sid] ?: manifestOf(sid)
        manifest != null && (owner == null || manifest.account == null || manifest.account == owner)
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
        for (sid in sessions()) {
            val manifest = manifests[sid] ?: manifestOf(sid) ?: continue
            if (manifest.account != deleted.account) continue
            manifest.accountDeletedOn = removeAt
            write(manifest)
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
        for (sid in sessions()) {
            val manifest = manifests[sid] ?: savedManifest(sid) ?: continue
            val end = manifest.accountDeletedOn ?: continue
            if (end > current || manifest.account == account) continue
            forget(sid)
        }
    }

    /** Sessions of the signed-in account with something still to send (for WorkManager when the app leaves). */
    fun sessionsWithPendingChunks(): List<String> =
        manifests.filter { (sid, m) -> mayUpload(sid) && (m.isOver || waiting(sid).isNotEmpty()) }.keys.toList()

    /**
     * WorkManager's pass over one recording (the iPhone's background copy):
     * one attempt per chunk the server does not have, in order, up to the
     * first that gets no answer; while the first chunk of a stream is not
     * stored, only that one. When all is sent, a recording nobody records any
     * more is released. Returns true when nothing is left to do now, false to
     * be tried again later.
     */
    suspend fun backgroundPass(sessionId: String): Boolean {
        if (manifests[sessionId] == null) {
            val saved = manifestOf(sessionId) ?: return true
            if (isHeld || saved.account != account) return false
            takeUp(saved)
        }
        if (!mayUpload(sessionId)) return false
        for (index in waiting(sessionId)) {
            if (manifests[sessionId]?.waitsForFirst(index) == true) continue
            val result = attemptUpload(sessionId, index)
            if (result == AttemptResult.NoAnswer) break
            // Left as it is: its worker, or the next pass, tries again.
            if (result == AttemptResult.Retry || result == AttemptResult.GiveUp || result == AttemptResult.Over) continue
            if (!take(sessionId, index, result)) break
        }
        if (waiting(sessionId).any { manifests[sessionId]?.waitsForFirst(it) == false }) return false
        wrapUp(sessionId)
        awaitRelease(sessionId)
        val manifest = manifests[sessionId] ?: return true
        // Still here though over: its release got no answer, or only what waits for the next launch is left.
        return !manifest.isOver || manifest.chunks.values.any { it.status != ChunkStatus.STORED }
    }

    /** Every recording that has a folder here, or audio that only fits in memory. */
    private fun sessions(): Set<String> =
        root.listFiles().orEmpty().filter { it.isDirectory }.mapTo(mutableSetOf()) { it.name } + inMemory.keys

    private fun stopEveryUpload() {
        workers.values.forEach { it.cancel() }
        workers.clear()
        releases.values.forEach { it.cancel() }
        releases.clear()
    }

    /** Only the signed-in account's sessions upload, and nothing while held (#763). */
    private fun mayUpload(sessionId: String): Boolean {
        if (isHeld) return false
        val manifest = manifests[sessionId] ?: return false
        return manifest.account == account
    }

    /** `recorded_by`: the account the audio was recorded under, unless this phone only guesses it (an adopted queue). */
    private fun recordedBy(manifest: Manifest): Int? = if (manifest.adopted == true) null else manifest.account

    /** The chunks that are still to be sent, in order. */
    private fun waiting(sessionId: String): List<Int> = manifests[sessionId]?.chunks?.values
        ?.filter { (it.status == ChunkStatus.PENDING || it.status == ChunkStatus.FAILED) && hasBody(sessionId, it.index) }
        ?.map { it.index }?.sorted() ?: emptyList()

    // Worker

    private fun startWorker(sessionId: String) {
        if (workers[sessionId] != null || !mayUpload(sessionId)) return
        if (nextToSend(sessionId) == null) return
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try {
                drain(sessionId)
            } finally {
                // No suspension between drain's last check and this line (one thread),
                // so a chunk enqueued meanwhile starts a new worker.
                val me = currentCoroutineContext()[Job]
                if (workers[sessionId] === me) workers.remove(sessionId)
            }
            wrapUp(sessionId)
        }
        workers[sessionId] = job
        job.start()
    }

    private fun nextToSend(sessionId: String): Int? {
        val manifest = manifests[sessionId] ?: return null
        return manifest.chunks.values.sortedBy { it.index }
            .firstOrNull { it.status == ChunkStatus.PENDING && !manifest.waitsForFirst(it.index) }?.index
    }

    private suspend fun drain(sessionId: String) {
        while (currentCoroutineContext().isActive) {
            val next = nextToSend(sessionId) ?: return
            if (!upload(sessionId, next)) return
        }
    }

    /** Sends chunk [index], with its retries. Returns whether the next one may go. */
    private suspend fun upload(sessionId: String, index: Int): Boolean {
        var attempt = 0
        while (currentCoroutineContext().isActive) {
            // A background pass may have stored it meanwhile, or learned that it can't be.
            val status = manifests[sessionId]?.chunks?.get(index)?.status
            if (status != ChunkStatus.PENDING && status != ChunkStatus.FAILED) return true
            val result = attemptUpload(sessionId, index)
            if (result != AttemptResult.Retry && result != AttemptResult.NoAnswer) return take(sessionId, index, result)
            val manifest = manifests[sessionId] ?: return false
            if (manifest.firstIndex == index && !manifest.closed) {
                // Chunk 0 is never given up while recording. One background copy after the regular retries.
                if (attempt == RETRY_DELAYS_SECONDS.size) onBackgroundCopy?.invoke(sessionId)
            } else if (attempt >= RETRY_DELAYS_SECONDS.size || sessionId in degraded) {
                degraded += sessionId
                take(sessionId, index, result)
                onBackgroundCopy?.invoke(sessionId)
                // Once stopped, the others would only wait for the same missing connection.
                return result == AttemptResult.Retry || !manifest.closed
            }
            val hurried = pause(sessionId, retryDelay(attempt))
            attempt = if (hurried) 0 else attempt + 1
        }
        return false
    }

    /** What the answer to chunk [index] means. Returns whether the next chunk may go now. */
    private fun take(sessionId: String, index: Int, result: AttemptResult): Boolean {
        if (result != AttemptResult.SignedOut && result != AttemptResult.NoAnswer) signedOut.remove(sessionId)
        when (result) {
            AttemptResult.Already -> Unit
            is AttemptResult.Stored -> stored(sessionId, index, result)
            is AttemptResult.Fatal -> unreadable(sessionId, index, result.message)
            is AttemptResult.Limit -> limitReached(sessionId, index, result.message)
            is AttemptResult.Refused -> {
                mark(sessionId, index, ChunkStatus.FAILED)
                sayRefusal(sessionId, result.message)
            }
            AttemptResult.GiveUp, AttemptResult.Retry -> mark(sessionId, index, ChunkStatus.FAILED)
            AttemptResult.Over -> {
                overSessions += sessionId
                mark(sessionId, index, ChunkStatus.FAILED)
            }
            AttemptResult.NoAnswer -> {
                mark(sessionId, index, ChunkStatus.FAILED)
                unanswered.getOrPut(sessionId) { mutableSetOf() } += index
                return false
            }
            is AttemptResult.Elsewhere -> {
                // It would refuse every other chunk too.
                mark(sessionId, index, ChunkStatus.FAILED)
                heard(sessionId, result.state, null)
                return false
            }
            AttemptResult.SignedOut -> {
                if (signedOut.add(sessionId)) onSignedOut?.invoke(sessionId)
                return false
            }
            AttemptResult.Discarded -> {
                forget(sessionId)
                return false
            }
        }
        return true
    }

    private fun stored(sessionId: String, index: Int, answer: AttemptResult.Stored) {
        val manifest = manifests[sessionId] ?: return
        val record = manifest.chunks[index] ?: return
        if (answer.byDigest) confirmsByDigest = true
        lastSign[sessionId] = now()
        val movedTo = answer.storedIn?.takeIf { it != sessionId }
        record.movedTo = movedTo
        record.sha256 = null
        if (movedTo != null) manifest.toRelease += movedTo
        mark(sessionId, index, ChunkStatus.STORED)
        bodyFile(sessionId, index).delete()
        inMemory[sessionId]?.remove(index)
        if (answer.state == RecordingState.FULL) {
            manifest.fullFrom = minOf(manifest.fullFrom ?: Int.MAX_VALUE, if (movedTo == null) index + 1 else index)
        }
        heard(sessionId, answer.state, answer.message, moved = movedTo != null)
        connectionBack(sessionId)
    }

    /** An answer after failures: what got none before goes again at once, here and for the recordings left. */
    private fun connectionBack(sessionId: String) {
        val wasDown = degraded.remove(sessionId)
        val again = unanswered.remove(sessionId)
        val manifest = manifests[sessionId]
        again?.forEach { index ->
            val record = manifest?.chunks?.get(index) ?: return@forEach
            if (record.status == ChunkStatus.FAILED && hasBody(sessionId, index)) record.status = ChunkStatus.PENDING
        }
        if (again != null) persist(sessionId)
        if (wasDown || again != null) tryAgain()
    }

    /**
     * What the server calls a recording this phone sends to, with a chunk's
     * answer or a sign of life ([SignsOfLife]), and its sentence for the
     * person. [moved]: the chunk went into a recording of its own.
     */
    fun heard(sessionId: String, state: RecordingState, message: String?, moved: Boolean = false) {
        val manifest = manifests[sessionId] ?: return
        if (state == RecordingState.ENDED) overSessions += sessionId
        when {
            // Nobody records here any more: that recording stopped is no news, where a part of it went is.
            manifest.isOver -> if (moved && message != null) say(sessionId, message)
            state == RecordingState.FULL -> reachedLimit(sessionId, message ?: LONGEST_RECORDING_MESSAGE)
            state == RecordingState.OPEN -> if (message != null) say(sessionId, message)
            manifest.elsewhere == null -> {
                val sentence = message ?: RecordingDevice.elsewhereSentence(state, confirmsByDigest)
                manifest.elsewhere = sentence
                manifest.said += sentence
                persist(sessionId)
                onElsewhere?.invoke(sessionId, sentence)
            }
            message != null -> say(sessionId, message)
        }
    }

    /** A sign of life was answered: there is a connection. */
    fun answered(sessionId: String) {
        connectionBack(sessionId)
        startWorker(sessionId)
    }

    private fun say(sessionId: String, text: String) {
        val manifest = manifests[sessionId] ?: return
        if (!manifest.said.add(text)) return
        persist(sessionId)
        onMessage?.invoke(sessionId, text)
    }

    private fun sayRefusal(sessionId: String, message: String) {
        refusals[sessionId] = message
        val recorderSays = onRefusedRecording?.invoke(sessionId) == true
        if (!refusalsSaid.add(sessionId) || recorderSays) return
        onRefused?.invoke(sessionId, message)
    }

    /** The recording takes nothing from chunk [index] on: refused, so it waits here (a server before A.247, or 413). */
    private fun limitReached(sessionId: String, index: Int, message: String) {
        val manifest = manifests[sessionId] ?: return
        manifest.fullFrom = minOf(manifest.fullFrom ?: index, index)
        manifest.refusesFromThere = true
        for (record in manifest.chunks.values) {
            if (record.index >= index && record.status != ChunkStatus.STORED) record.status = ChunkStatus.BEYOND
        }
        persist(sessionId)
        reachedLimit(sessionId, message)
    }

    private fun reachedLimit(sessionId: String, message: String) {
        val manifest = manifests[sessionId] ?: return
        if (!limitsSaid.add(sessionId)) {
            // Said and stopped already; the words for what came after it are others.
            say(sessionId, message)
            return
        }
        manifest.said += message
        persist(sessionId)
        onLimit?.invoke(sessionId, message)
    }

    /** `init_parse_failed`: the others of its stream wait behind it. It may also be the server's own trouble, so the audio stays. */
    private fun unreadable(sessionId: String, index: Int, message: String) {
        mark(sessionId, index, ChunkStatus.FATAL)
        fatalMessages[sessionId] = message
        onFatal?.invoke(sessionId, message)
    }

    /** Stop: one more attempt for every chunk the server does not have, in order; a failing init segment holds the rest. */
    private suspend fun finalPass(sessionId: String) {
        for (index in waiting(sessionId)) {
            if (!currentCoroutineContext().isActive) return
            if (manifests[sessionId]?.waitsForFirst(index) == true) continue
            if (!take(sessionId, index, attemptUpload(sessionId, index))) return
        }
    }

    /** Chunks still missing after [settle] stay queued: a relaunch, WorkManager or a resumed recording sends them. */
    private fun requeueMissing(sessionId: String) {
        val manifest = manifests[sessionId] ?: return
        for (record in manifest.chunks.values) {
            if (record.status == ChunkStatus.FAILED && hasBody(sessionId, record.index)) record.status = ChunkStatus.PENDING
        }
        persist(sessionId)
    }

    /**
     * A recording that is over here ([letGo], [finished]) and has nothing left
     * to send: the recordings that took chunks of it are released, and it is,
     * unless it was finalized; then it is forgotten. Without an answer it
     * stays, for the next chance ([tryAgain], WorkManager, the next launch).
     */
    private fun wrapUp(sessionId: String) {
        val manifest = manifests[sessionId] ?: return
        if (!manifest.isOver || sessionId in claiming || !mayUpload(sessionId)) return
        if (workers[sessionId] != null || releases[sessionId] != null || !allStored(manifest)) return
        if (manifest.finished && manifest.toRelease.isEmpty()) {
            forget(sessionId)
            return
        }
        val job = scope.launch(start = CoroutineStart.LAZY) {
            val answered = try {
                releaseEach(manifest)
            } finally {
                val me = currentCoroutineContext()[Job]
                if (releases[sessionId] === me) releases.remove(sessionId)
            }
            if (manifests[sessionId] !== manifest) return@launch
            if (!answered) {
                onBackgroundCopy?.invoke(sessionId)
            } else if (manifest.isOver && sessionId !in claiming && allStored(manifest)) {
                forget(sessionId)
            }
        }
        releases[sessionId] = job
        job.start()
    }

    private fun allStored(manifest: Manifest): Boolean = manifest.chunks.values.all { it.status == ChunkStatus.STORED }

    /** Returns whether the server answered each. */
    private suspend fun releaseEach(manifest: Manifest): Boolean {
        for (own in manifest.toRelease.toList()) {
            if (!released(own)) return false
            manifest.toRelease.remove(own)
            persist(manifest.sessionId)
        }
        return manifest.finished || released(manifest.sessionId)
    }

    private suspend fun released(sessionId: String): Boolean = try {
        release(sessionId)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        false
    }

    private suspend fun attemptUpload(sessionId: String, index: Int): AttemptResult {
        val lock = sendLocks.getOrPut(sessionId) { Mutex() }
        return lock.withLock {
            val manifest = manifests[sessionId]
            val record = manifest?.chunks?.get(index)
            when {
                manifest == null || record == null || !mayUpload(sessionId) -> AttemptResult.GiveUp
                // A background pass may have stored it while this one waited.
                record.status == ChunkStatus.STORED -> AttemptResult.Already
                !hasBody(sessionId, index) -> AttemptResult.GiveUp
                else -> {
                    record.attempts += 1
                    val body = readBody(manifest, record) ?: return@withLock AttemptResult.GiveUp
                    try {
                        val answer = transport(UploadRequest(manifest.uploadUrl, record.contentType, body))
                        classify(answer.status, answer.body, record.sha256)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: IOException) {
                        AttemptResult.NoAnswer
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
     * The body to send (null: it can't be read). One an earlier build wrote
     * names no digest, so the server could not confirm it: it is wrapped anew
     * first, its audio unchanged. One held in memory is written before each
     * attempt, and leaves memory once there is room for it.
     */
    private fun readBody(manifest: Manifest, record: ChunkRecord): ByteArray? {
        val sessionId = manifest.sessionId
        val file = bodyFile(sessionId, record.index)
        val held = inMemory[sessionId]?.get(record.index)
        var body = held ?: try { file.readBytes() } catch (_: IOException) { return null }
        val parts = if (record.sha256 == null) Multipart.unpack(body) else null
        if (parts != null) {
            val digest = Multipart.digest(parts.data)
            body = Multipart.body(parts.boundary, RecordedChunk(record.index, parts.data, 0.0), deviceKey, digest, recordedBy(manifest))
            record.sha256 = digest
        }
        if (held == null && parts == null) return body
        try {
            directory(sessionId).mkdirs()
            writeAtomically(file, body)
            inMemory[sessionId]?.remove(record.index)
        } catch (_: IOException) {
            inMemory.getOrPut(sessionId) { mutableMapOf() }[record.index] = body
        }
        persist(sessionId)
        return body
    }

    /** The numbers of the chunks whose audio is on this phone. */
    private fun bodies(sessionId: String): Set<Int> = directory(sessionId).list().orEmpty()
        .mapNotNullTo(mutableSetOf()) { BODY_NAME.find(it)?.groupValues?.get(1)?.toIntOrNull() } + inMemory[sessionId]?.keys.orEmpty()

    /**
     * A recording's manifest from the disk, with the bodies it does not know
     * (the storage was full when it was written). When it is missing or can't
     * be read, one made from the bodies: every one pending, the session
     * closed, for the account they name (`recorded_by`), or for [continuedBy],
     * whom the server has just let continue the recording here. Null when
     * there is no body, or none says whose it is, or they name two accounts:
     * then nobody may send or delete them. Bodies of another account than the
     * manifest's are left out of it, and so stay as they are.
     */
    private fun manifestOf(sessionId: String, continuedBy: Int? = null): Manifest? {
        val saved = savedManifest(sessionId)
        val found = (bodies(sessionId) - saved?.chunks?.keys.orEmpty()).mapNotNull { index ->
            val body = inMemory[sessionId]?.get(index) ?: runCatching { bodyFile(sessionId, index).readBytes() }.getOrNull()
            body?.let(Multipart::unpack)?.let { index to it }
        }
        fun Multipart.Parts.account() = fields["recorded_by"]?.toIntOrNull()
        val owner = if (saved != null) saved.account else continuedBy ?: found.mapNotNull { it.second.account() }.distinct().singleOrNull()
        if (saved == null && owner == null) return null
        val own = found.filter { (_, parts) -> parts.account().let { it == null || it == owner } }
        val manifest = saved ?: Manifest(
            sessionId, chunkPath(sessionId), closed = true, firstIndex = own.minOfOrNull { it.first } ?: return null, account = owner,
        )
        for ((index, parts) in own) {
            manifest.chunks[index] = ChunkRecord(
                index, ChunkStatus.PENDING, "multipart/form-data; boundary=${parts.boundary}",
                bytes = parts.data.size, sha256 = parts.fields["sha256"],
            )
        }
        return manifest
    }

    /** Deletes a recording here, except audio that [manifest] does not have: whose it is is not known ([manifestOf]). */
    private fun delete(sessionId: String, manifest: Manifest?) {
        val known = manifest?.chunks?.keys.orEmpty()
        val held = inMemory[sessionId]
        held?.keys?.removeAll(known)
        if (held?.isEmpty() == true) inMemory.remove(sessionId)
        if ((bodies(sessionId) - known).isEmpty()) {
            directory(sessionId).deleteRecursively()
        } else if (manifest != null) {
            for (index in known) bodyFile(sessionId, index).delete()
            File(directory(sessionId), "manifest.json").delete()
        }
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

    private fun savedManifest(sessionId: String): Manifest? {
        val file = File(directory(sessionId), "manifest.json")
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
    /** A body taken apart again: its boundary, the audio, and the fields after it. */
    class Parts(val boundary: String, val data: ByteArray, val fields: Map<String, String>)

    private val FIELD = Regex("name=\"([^\"]+)\"\r\n\r\n([^\r\n]*)")

    /**
     * [sha256]: the audio's digest, by which the server confirms it;
     * [recordedBy]: the account it was recorded under (A.247).
     */
    fun body(boundary: String, chunk: RecordedChunk, deviceKey: String, sha256: String? = null, recordedBy: Int? = null): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        fun line(s: String) = out.write((s + "\r\n").toByteArray(Charsets.UTF_8))
        line("--$boundary")
        line("Content-Disposition: form-data; name=\"chunk\"; filename=\"chunk_${chunk.index}.mp4\"")
        line("Content-Type: audio/mp4")
        line("")
        out.write(chunk.data)
        line("")
        val fields = listOf(
            "chunk_index" to chunk.index.toString(), "mime_type" to "audio/mp4", "device_key" to deviceKey,
            "sha256" to sha256, "recorded_by" to recordedBy?.toString(),
            "store_only" to "1".takeIf { chunk.storeOnly },
        )
        for ((name, value) in fields) {
            if (value == null) continue
            line("--$boundary")
            line("Content-Disposition: form-data; name=\"$name\"")
            line("")
            line(value)
        }
        line("--$boundary--")
        return out.toByteArray()
    }

    /** Null when [body] is not one of [body]'s. */
    fun unpack(body: ByteArray): Parts? {
        val firstLine = body.indexOf("\r\n", 0)
        if (firstLine < 0) return null
        val delimiter = String(body, 0, firstLine, Charsets.ISO_8859_1)
        if (!delimiter.startsWith("--loore-")) return null
        val headers = body.indexOf("\r\n\r\n", firstLine)
        if (headers < 0) return null
        val end = body.indexOf("\r\n$delimiter\r\n", headers + 4)
        if (end < 0) return null
        val fields = FIELD.findAll(String(body, end, body.size - end, Charsets.ISO_8859_1)).associate { it.groupValues[1] to it.groupValues[2] }
        return Parts(delimiter.removePrefix("--"), body.copyOfRange(headers + 4, end), fields)
    }

    /** SHA-256, in hex. */
    fun digest(data: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(data).joinToString("") { "%02x".format(it) }

    private fun ByteArray.indexOf(text: String, from: Int): Int {
        val wanted = text.toByteArray(Charsets.ISO_8859_1)
        for (at in from..size - wanted.size) {
            if (wanted.indices.all { this[at + it] == wanted[it] }) return at
        }
        return -1
    }
}

/**
 * This phone's recording key (#388), one per install: `device_key` in init,
 * claim, each chunk and finalize. The app keeps it in its own preferences
 * file that is not backed up.
 */
object RecordingDevice {
    const val TAKEN_OVER_CODE = "session_taken_over"
    private const val CONTINUED_HERE =
        "This recording was continued in another tab or on another device, so recording stopped here."
    const val TAKEN_OVER_MESSAGE = "$CONTINUED_HERE What you said here is part of it."
    const val ENDED_MESSAGE = "This recording was ended in another tab or on another device, so recording stopped here."
    const val ENDED_CODE = "session_ended"
    private const val ENDED_AT_STOP = "This recording was ended in another tab or on another device. What you said is kept on Loore."
    const val PREFS_KEY = "loore_recording_device_key"

    fun newKey(): String = UUID.randomUUID().toString().uppercase()

    /**
     * What to say when a Stop is refused because the recording is not this
     * phone's to finalize any more (A.247). Null: another refusal, or no answer.
     */
    fun wordsAtStop(error: Throwable?): String? = when ((error as? ApiError)?.code) {
        // Everything this phone recorded had arrived, or Stop would not have asked.
        TAKEN_OVER_CODE -> TAKEN_OVER_MESSAGE
        ENDED_CODE -> error.userMessage(ENDED_AT_STOP)
        else -> null
    }

    /**
     * What the person is told when the server names no sentence itself:
     * another device continued the recording or ended it. [confirmsByDigest]:
     * the server keeps what still comes from here; one before A.247 does not
     * take it, and then it waits on this phone.
     */
    fun elsewhereSentence(state: RecordingState, confirmsByDigest: Boolean): String {
        val here = if (state == RecordingState.ENDED) ENDED_MESSAGE else CONTINUED_HERE
        return when {
            !confirmsByDigest -> "$here ${ChunkUploader.KEPT_MESSAGE}"
            state == RecordingState.ENDED -> ENDED_MESSAGE
            else -> TAKEN_OVER_MESSAGE
        }
    }
}
