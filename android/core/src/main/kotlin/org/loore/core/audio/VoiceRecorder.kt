package org.loore.core.audio

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import java.util.UUID

/**
 * Where recorded PCM comes from: the microphone, or (debug builds) a file.
 * 48 kHz mono 16-bit samples, delivered on the source's own thread.
 */
interface PcmSource {
    /** Called on the capture thread with [count] samples. */
    var onBuffer: ((ShortArray, Int) -> Unit)?

    /** A file source reached its end (never the microphone). */
    var onEnd: (() -> Unit)?

    /** The microphone stopped and could not be restarted. */
    var onFailure: ((String) -> Unit)?

    fun start()
    fun pause()
    fun resume()
    fun stop()
}

/** PCM (48 kHz mono 16-bit) to AAC-LC access units, 1024 samples each. One per writer, used from one thread. */
interface AacEncoder {
    /** Encodes [count] samples; returns the access units the encoder released. */
    fun encode(pcm: ShortArray, count: Int): List<ByteArray>

    /** Flushes the encoder at the end of the recording. */
    fun drain(): List<ByteArray>

    /** The encoder stopped working: the next resume makes a new one (a subsession). */
    val failed: Boolean

    fun release()
}

/** A plain-text note per recording event (design §3.11's recording log): no audio, no words. */
fun interface RecordingNotes {
    fun note(text: String)
}

/**
 * The encoder and the fragmented MP4 writer of one stream (the iPhone's
 * `FMP4SegmentWriter`). Thread-safe: the capture thread appends, the main
 * thread flushes and finishes.
 */
class SegmentWriter(
    private val encoder: AacEncoder,
    firstChunkIndex: Int,
    segmentSeconds: Double = 15.0,
    onChunk: (RecordedChunk) -> Unit,
) {
    private val lock = Any()
    private val writer = Fmp4Writer(AacConfig.LC_48K_MONO, firstChunkIndex, segmentSeconds, onChunk)
    private var finished = false

    val secondsWritten: Double get() = writer.secondsWritten
    val nextChunkIndex: Int get() = writer.nextChunkIndex
    val hasFailed: Boolean get() = encoder.failed

    fun append(pcm: ShortArray, count: Int) {
        val units = synchronized(lock) { if (finished) return else encoder.encode(pcm, count) }
        units.forEach(writer::append)
    }

    fun flush() = writer.flush()

    fun finish() {
        val units = synchronized(lock) {
            if (finished) return
            finished = true
            encoder.drain().also { encoder.release() }
        }
        units.forEach(writer::append)
        writer.finish()
    }
}

/** The AudioSpecificConfig of the one format the app records. */
object AacConfig {
    /** AAC-LC (object type 2), 48 kHz (index 3), mono: `00010 0011 0001 000`. */
    val LC_48K_MONO = byteArrayOf(0x11, 0x88.toByte())
}

/**
 * The live recorder: a PCM source → AAC → fMP4 → the persisted upload queue
 * (port of the iPhone's `VoiceRecorder`). Used by Voice and by dictation.
 * Stop, leave and cancel end a recording: Stop queues everything and settles
 * the uploads for finalize; leave queues everything for recovery (#753);
 * cancel drops the segment not yet cut. What is not finalized then is let go
 * ([letGo]): sent to the end, and offered to the person.
 *
 * Pauses keep the capture running and drop the samples (the microphone
 * stays open, so a lock-screen resume works); a system interruption stops
 * capture, and [resume] restarts it. Timestamps stay continuous. If the
 * encoder died, [resume] starts a new writer: its first chunk carries `ftyp`
 * and the server opens a subsession (#124).
 *
 * Main-thread confined except where noted; chunks reach the uploader on the
 * main thread through [scope].
 */
class VoiceRecorder(
    private val uploader: ChunkUploader,
    private val scope: CoroutineScope,
    private val makeSource: () -> PcmSource,
    private val makeEncoder: () -> AacEncoder,
    private val notes: RecordingNotes = RecordingNotes { },
    /** Seconds per segment (tests shorten it). */
    private val segmentSeconds: Double = 15.0,
    private val signs: SignsOfLife? = null,
) : org.loore.core.voice.VoiceRecording {
    companion object {
        /**
         * INTRODUCED HEURISTIC on the iPhone (#753 review), kept: the least audio
         * a recording left mid-way keeps when it has no earlier piece. Below it
         * the leave is taken as a Record tapped by accident and discarded.
         */
        const val SHORTEST_KEPT_RECORDING = 2.0

        /** The message when a continued recording stops before its claim answered (#388). */
        const val CLAIM_FAILED_MESSAGE = "The recording could not be continued. Please try again."

        /** Which recording owns each session on this phone (#753 review). */
        private val owners = mutableMapOf<String, String>()
    }

    override var onSourceEnded: (() -> Unit)? = null
    override var onFatal: ((String) -> Unit)? = null
    override var onElsewhere: ((String) -> Unit)? = null
    override var onLimit: ((String) -> Unit)? = null
    override var onRefused: (() -> Unit)? = null
    override var onSourceFailed: (() -> Unit)? = null

    /** Sees every chunk in order (dictation keeps a local copy for "Save audio"). */
    var chunkObserver: ((RecordedChunk) -> Unit)? = null

    /** The capture's input level (0…1), on the capture thread; the screen's bars. */
    var onLevel: ((Float) -> Unit)? = null

    private var source: PcmSource? = null

    @Volatile
    private var writer: SegmentWriter? = null
    private var sessionId: String? = null
    private var uploadUrl: String? = null
    private var elapsedOffset = 0.0
    private var secondsBeforeWriter = 0.0

    @Volatile
    private var gateOpen = false
    private var inbox = ChunkInbox()
    private var holdingChunks = false
    private var heldFirstIndex = 0
    private var indexShift = 0

    /** Of the recording that runs now; none after Stop. */
    @Volatile
    private var ownerToken: String? = null

    override var storeOnly = false
        set(value) {
            if (field == value) return
            // What was cut before goes out as it was meant then.
            drainInbox()
            field = value
        }

    /** Stopped, and its last chunks still go: a limit found then is said, unless the next recording has begun. */
    private var stoppingId: String? = null

    /** After Stop: the number after the last piece, for a [cut] that comes only then. */
    private var afterLast = 0

    /** Seconds recorded, including the offset of a resumed session. */
    override val elapsed: Double get() = elapsedOffset + secondsBeforeWriter + (writer?.secondsWritten ?: 0.0)

    val isRecording: Boolean get() = source != null

    override fun start(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) =
        begin(sessionId, uploadUrl, firstChunkIndex, elapsedOffset, holdChunks = false)

    /** As [start], but the chunks stay on the phone until [releaseHeldChunks] (#388). */
    override fun startHoldingChunks(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) =
        begin(sessionId, uploadUrl, firstChunkIndex, elapsedOffset, holdChunks = true)

    /** The claim answered: the held chunks and every later one go, numbered from [firstChunkIndex]. */
    override fun releaseHeldChunks(firstChunkIndex: Int) {
        val sid = sessionId ?: return
        val url = uploadUrl ?: return
        if (!holdingChunks) return
        holdingChunks = false
        val first = uploader.open(sid, url, firstChunkIndex)
        indexShift = first - heldFirstIndex
        notes.note("claim answered: chunks from $firstChunkIndex" + if (first == firstChunkIndex) "" else "; this phone still holds earlier ones, so from $first")
        signs?.begin(sid)
        if (!gateOpen) signs?.paused()
        drainInbox()
    }

    private fun begin(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double, holdChunks: Boolean) {
        cancel()
        inbox = ChunkInbox()
        stoppingId = null
        afterLast = 0
        this.sessionId = sessionId
        val token = UUID.randomUUID().toString()
        ownerToken = token
        owners[sessionId] = token
        this.uploadUrl = uploadUrl
        this.elapsedOffset = elapsedOffset
        secondsBeforeWriter = 0.0
        holdingChunks = holdChunks
        heldFirstIndex = firstChunkIndex
        indexShift = 0
        // Each answer belongs to the recording it was sent for (a stopped one's fatal answer is in its outcome).
        uploader.onFatal = { sid, message -> if (sid == this.sessionId) onFatal?.invoke(message) }
        uploader.onElsewhere = { sid, sentence -> if (sid == this.sessionId && isRecording) onElsewhere?.invoke(sentence) }
        uploader.onLimit = { sid, message -> if (sid == this.sessionId || sid == stoppingId) onLimit?.invoke(message) }
        // Of a stopped one, the refusal is in its outcome.
        uploader.onRefusedRecording = { sid ->
            val runs = sid == this.sessionId && ownerToken != null
            if (runs && isRecording) onRefused?.invoke()
            runs || sid == stoppingId
        }
        // Full storage (review 4, finding 2): the recording stops as at the recording's limit, with what it has.
        uploader.onStorageFull = { sid -> if (sid == this.sessionId) onLimit?.invoke(ChunkUploader.STORAGE_FULL_MESSAGE) }
        if (!holdChunks) indexShift = uploader.open(sessionId, uploadUrl, firstChunkIndex) - firstChunkIndex
        notes.note("recorder start: session ${sessionId.take(8)}, first chunk $firstChunkIndex" + if (holdChunks) " (held until the claim answers)" else "")
        writer = makeWriter(firstChunkIndex)
        val source = makeSource()
        source.onBuffer = { pcm, count ->
            // The writer first: the next recording's comes only after its token, so it never gets an old buffer.
            val writer = writer
            if (ownerToken == token) {
                if (gateOpen) writer?.append(pcm, count)
                onLevel?.invoke(level(pcm, count))
            }
        }
        source.onEnd = { scope.launch { if (ownerToken == token) onSourceEnded?.invoke() } }
        source.onFailure = { reason ->
            scope.launch {
                if (ownerToken != token) return@launch
                notes.note("microphone failed: $reason")
                interrupt()
                onSourceFailed?.invoke()
            }
        }
        gateOpen = true
        try {
            source.start()
        } catch (e: Exception) {
            gateOpen = false
            writer = null
            holdingChunks = false
            // Nothing was recorded: a new session is of no use here (the caller discards it).
            if (!holdChunks) uploader.finished(sessionId)
            releaseOwnership()
            throw e
        }
        this.source = source
        if (!holdChunks) signs?.begin(sessionId)
    }

    private fun releaseOwnership() {
        val sid = sessionId
        val token = ownerToken
        if (sid != null && token != null && owners[sid] == token) owners.remove(sid)
        ownerToken = null
    }

    private fun makeWriter(firstIndex: Int): SegmentWriter {
        val inbox = inbox
        return SegmentWriter(makeEncoder(), firstIndex, segmentSeconds) { chunk ->
            inbox.push(chunk)
            scope.launch { if (this@VoiceRecorder.inbox === inbox) drainInbox() }
        }
    }

    private fun drainInbox() {
        val sid = sessionId ?: return
        if (holdingChunks) return
        for (c in inbox.popAll()) {
            val chunk = RecordedChunk(c.index + indexShift, c.data, c.duration, storeOnly)
            notes.note("chunk ${chunk.index}: ${"%.1f".format(chunk.duration)} s, ${chunk.data.size / 1024} KB")
            chunkObserver?.invoke(chunk)
            uploader.enqueue(sid, chunk)
        }
    }

    /**
     * A piece is a fragment, which can be read with the recording's header alone, and
     * the server keeps that when it lets go of the pieces before. So a cut only closes
     * the piece (the web's recorder has to start again for it).
     */
    override fun cut(): Int {
        val writer = writer ?: return afterLast
        writer.flush()
        drainInbox()
        return writer.nextChunkIndex + indexShift
    }

    /** User pause: flushes the current segment; capture keeps running and the samples are dropped. */
    override fun pause() {
        notes.note("recorder pause (samples dropped, microphone on)")
        gateOpen = false
        writer?.flush()
        if (source is FileLike) source?.pause()
        signs?.paused()
    }

    override fun resume() {
        val source = source ?: return
        val w = writer
        if (w == null || w.hasFailed) {
            // The old encoder is gone: a new stream.
            secondsBeforeWriter += w?.secondsWritten ?: 0.0
            writer = makeWriter(w?.nextChunkIndex ?: 0)
        }
        source.resume()
        gateOpen = true
        notes.note("recorder resume")
        signs?.resumed()
    }

    /** System interruption: flush what was captured and hold. */
    override fun interrupt() {
        notes.note("recorder interrupt (microphone stopped)")
        gateOpen = false
        writer?.flush()
        source?.pause()
        signs?.paused()
    }

    /**
     * Stops capture, uploads everything, reports what the server stored. The
     * recorder is free before the uploads end, as in [leave]: the next
     * recording may begin meanwhile, and nothing here touches it.
     */
    override suspend fun stop(): UploadOutcome {
        if (holdingChunks) {
            cancel()
            return UploadOutcome(0, 0, emptyList(), CLAIM_FAILED_MESSAGE, prior = heldFirstIndex)
        }
        gateOpen = false
        source?.stop()
        source = null
        writer?.let {
            it.finish()
            secondsBeforeWriter += it.secondsWritten
            afterLast = it.nextChunkIndex + indexShift
        }
        writer = null
        drainInbox()
        val sid = sessionId ?: return UploadOutcome(0, 0, emptyList())
        signs?.stopping()
        val token = ownerToken
        inbox = ChunkInbox()
        sessionId = null
        ownerToken = null
        stoppingId = sid
        val outcome = uploader.settle(sid)
        notes.note("recorder stop: ${outcome.produced} chunks produced, ${outcome.stored} stored, failed ${outcome.failed}")
        if (stoppingId == sid) {
            stoppingId = null
            signs?.end()
        }
        if (owners[sid] == token) owners.remove(sid)
        return outcome
    }

    override fun cancel() {
        val source = source ?: return
        notes.note("recorder cancel")
        gateOpen = false
        source.stop()
        this.source = null
        writer = null
        signs?.end()
        inbox.popAll()
        holdingChunks = false
        sessionId?.let(uploader::letGo)
        releaseOwnership()
        sessionId = null
    }

    /** As the interface says; the returned deferred also waits for the release of a recording the server has in full. */
    override fun leave(offered: Boolean, discard: suspend (String) -> Unit): Deferred<RecordingLeft> {
        val sid = sessionId
        val token = ownerToken
        if (source == null || holdingChunks || sid == null || token == null) {
            cancel()
            return CompletableDeferred(RecordingLeft.Nothing)
        }
        notes.note("recorder leave: the unfinished segment is queued")
        gateOpen = false
        source?.stop()
        source = null
        val writer = writer
        val inbox = inbox
        val shift = indexShift
        val storeOnly = storeOnly
        val recorded = secondsBeforeWriter + (writer?.secondsWritten ?: 0.0)
        val keep = (writer?.nextChunkIndex ?: 0) > 0 || recorded >= SHORTEST_KEPT_RECORDING
        this.writer = null
        this.inbox = ChunkInbox()
        sessionId = null
        ownerToken = null
        signs?.end()
        return scope.async {
            val left: RecordingLeft = if (keep) {
                writer?.finish()
                for (c in inbox.popAll()) uploader.enqueue(sid, RecordedChunk(c.index + shift, c.data, c.duration, storeOnly))
                val outcome = uploader.settle(sid)
                notes.note("recorder left: ${outcome.produced} chunks produced, ${outcome.stored} stored, failed ${outcome.failed}")
                if (outcome.stored == outcome.produced) RecordingLeft.Stored(sid) else RecordingLeft.Pending(sid)
            } else {
                notes.note("recorder left: ${"%.1f".format(recorded)} s, not kept")
                RecordingLeft.Empty(sid)
            }
            if (owners[sid] != token) {
                notes.note("recorder left: the session was opened again; left as it is")
                return@async RecordingLeft.Reopened(sid)
            }
            owners.remove(sid)
            if (left is RecordingLeft.Empty) {
                uploader.forget(sid)
                discard(sid)
            } else if (offered) {
                uploader.letGo(sid)
                if (left is RecordingLeft.Stored) uploader.awaitRelease(sid)
            }
            left
        }
    }

    override fun letGo(sessionId: String) = uploader.letGo(sessionId)

    override suspend fun offer(sessionId: String) = uploader.offer(sessionId)

    override fun forget(sessionId: String) = uploader.finished(sessionId)

    override suspend fun beforeClaim(sessionId: String) = uploader.beforeClaim(sessionId)

    override fun continuedElsewhere() {
        (sessionId ?: stoppingId)?.let { uploader.heard(it, RecordingState.CONTINUED, null) }
    }

    private fun level(pcm: ShortArray, count: Int): Float {
        if (count <= 0) return 0f
        var sum = 0.0
        for (i in 0 until count) {
            val v = pcm[i] / 32768.0
            sum += v * v
        }
        val rms = Math.sqrt(sum / count)
        // −50 dBFS … 0 dBFS onto 0…1, as the iPhone's bars.
        val db = 20 * Math.log10(maxOf(rms, 1e-6))
        return ((db + 50) / 50).coerceIn(0.0, 1.0).toFloat()
    }
}

/** A source that is a file (debug builds): a pause pauses the file instead of dropping samples. */
interface FileLike

/** Chunks produced on the capture thread, handed to the main thread in order. */
class ChunkInbox {
    private val items = mutableListOf<RecordedChunk>()

    @Synchronized
    fun push(chunk: RecordedChunk) {
        items += chunk
    }

    @Synchronized
    fun popAll(): List<RecordedChunk> {
        val out = items.sortedBy { it.index }
        items.clear()
        return out
    }
}
