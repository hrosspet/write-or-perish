package org.loore.core.audio

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import java.util.UUID
import kotlin.math.roundToLong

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

    /** The encoder stopped working: the recorder makes a new one, whose first chunk opens a subsession. */
    val failed: Boolean

    /** What it failed with, for the recording's log. */
    val error: String? get() = null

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
 *
 * @param onFailure told once when the encoder has stopped working, with its
 *   error (#1089); on the thread that appended or finished.
 */
class SegmentWriter(
    private val encoder: AacEncoder,
    firstChunkIndex: Int,
    segmentSeconds: Double = 15.0,
    private val onFailure: (String) -> Unit = { },
    onChunk: (RecordedChunk) -> Unit,
) {
    private val lock = Any()
    private val writer = Fmp4Writer(AacConfig.LC_48K_MONO, firstChunkIndex, segmentSeconds, onChunk)
    private var finished = false
    private var hasTold = false
    private var samplesIn = 0L

    val secondsWritten: Double get() = writer.secondsWritten
    val nextChunkIndex: Int get() = writer.nextChunkIndex
    val hasFailed: Boolean get() = encoder.failed

    /**
     * Seconds of sound that came here and never came out of the encoder. Of one that works,
     * the little it still holds; after a failure also what came until the next writer.
     */
    val secondsMissing: Double
        get() = maxOf(0.0, synchronized(lock) { samplesIn }.toDouble() / Fmp4Writer.SAMPLE_RATE - secondsWritten)

    fun append(pcm: ShortArray, count: Int) {
        val units = synchronized(lock) {
            samplesIn += count
            if (finished) return
            encoder.encode(pcm, count)
        }
        units.forEach(writer::append)
        tellFailure()
    }

    private fun tellFailure() {
        synchronized(lock) {
            if (hasTold || !encoder.failed) return
            hasTold = true
        }
        onFailure(encoder.error ?: "no error")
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
        tellFailure()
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
 * cancel drops the segment not yet cut.
 *
 * Pauses keep the capture running and drop the samples (the microphone
 * stays open, so a lock-screen resume works); a system interruption stops
 * capture, and [resume] restarts it. Timestamps stay continuous. If the
 * encoder died, a new writer goes on at once, or at [resume]: its first chunk
 * carries `ftyp` and the server opens a subsession (#124). What came in
 * between is lost, and said ([onGap], #1089).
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
) : org.loore.core.voice.VoiceRecording {
    /** Sound is missing: and a new encoder records now; up to the end; somewhere before the end. */
    enum class Gap { GOES_ON, AT_THE_END, OVER }

    companion object {
        /**
         * INTRODUCED HEURISTIC on the iPhone (#753 review), kept: the least audio
         * a recording left mid-way keeps when it has no earlier piece. Below it
         * the leave is taken as a Record tapped by accident and discarded.
         */
        const val SHORTEST_KEPT_RECORDING = 2.0

        /**
         * INTRODUCED HEURISTICS (#1089), as on the iPhone. A shorter gap isn't
         * said. And after so many failures within so many recorded seconds no
         * new encoder is tried: the recording is held.
         */
        const val SHORTEST_GAP = 0.5
        const val FAILURES_ALLOWED = 3
        const val FAILURES_WITHIN = 30.0

        /** No encoder goes on: the web's words for a browser that stopped recording. */
        const val ENCODER_STOPPED_MESSAGE = "Recording paused — the phone stopped recording. " +
            "Everything up to that moment is saved. Press Resume to continue."

        /** The web's sentence (`useStreamingTranscription`), and the same for what is found at the end. */
        fun gapMessage(seconds: Double, gap: Gap): String {
            val whole = maxOf(1L, seconds.roundToLong())
            val long = when {
                whole == 1L -> "1 second"
                whole < 90 -> "$whole seconds"
                else -> "${(seconds / 60).roundToLong()} minutes"
            }
            val what = when (gap) {
                Gap.GOES_ON -> "for about $long and goes on now"
                Gap.AT_THE_END -> "about $long before the end"
                Gap.OVER -> "for about $long"
            }
            return "The recording stopped $what. What you said in that time was not recorded."
        }

        /** The message when a continued recording stops before its claim answered (#388). */
        const val CLAIM_FAILED_MESSAGE = "The recording could not be continued. Please try again."

        /** Which recording owns each session on this phone (#753 review). */
        private val owners = mutableMapOf<String, String>()
    }

    override var onSourceEnded: (() -> Unit)? = null
    override var onFatal: ((String) -> Unit)? = null
    override var onLimit: ((String) -> Unit)? = null
    override var onSourceFailed: (() -> Unit)? = null
    override var onGap: ((String) -> Unit)? = null
    override var onEncoderStopped: (() -> Unit)? = null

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

    /** When encoders of this recording failed, in recorded seconds. */
    private var failures = emptyList<Double>()

    /** What is missing of the writers before this one, and of the last one after Stop. */
    private var missingBeforeWriter = 0.0
    private var missingAtTheEnd = 0.0
    override val missing: Double get() = missingBeforeWriter + (writer?.takeIf { it.hasFailed }?.secondsMissing ?: 0.0)
    override var missingKnown = 0.0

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
        drainInbox()
    }

    private fun begin(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double, holdChunks: Boolean) {
        cancel()
        inbox = ChunkInbox()
        stoppingId = null
        afterLast = 0
        failures = emptyList()
        missingBeforeWriter = 0.0
        missingAtTheEnd = 0.0
        missingKnown = 0.0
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
        uploader.onLimit = { sid, message -> if (sid == this.sessionId || sid == stoppingId) onLimit?.invoke(message) }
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
            releaseOwnership()
            throw e
        }
        this.source = source
    }

    private fun releaseOwnership() {
        val sid = sessionId
        val token = ownerToken
        if (sid != null && token != null && owners[sid] == token) owners.remove(sid)
        ownerToken = null
    }

    private fun makeWriter(firstIndex: Int): SegmentWriter {
        val inbox = inbox
        lateinit var made: SegmentWriter
        made = SegmentWriter(
            makeEncoder(), firstIndex, segmentSeconds,
            onFailure = { error -> scope.launch { encoderFailed(made, error) } },
        ) { chunk ->
            inbox.push(chunk)
            scope.launch { if (this@VoiceRecorder.inbox === inbox) drainInbox() }
        }
        return made
    }

    /** [failed]'s encoder has stopped working: a new one goes on. */
    private fun encoderFailed(failed: SegmentWriter, error: String) {
        notes.note("the encoder has failed ($error)")
        // The recording has ended, or it is held: then Resume makes the new one.
        if (writer !== failed || !gateOpen) return
        val now = elapsed
        failures = failures.filter { it > now - FAILURES_WITHIN } + now
        try {
            check(failures.size < FAILURES_ALLOWED) { "${failures.size} have failed" }
            renewWriter()
        } catch (e: Exception) {
            withoutEncoder(e)
        }
    }

    /** The microphone goes on, and what it brings counts as missing: whether the recording is held is the listener's matter. */
    private fun withoutEncoder(why: Exception) {
        notes.note("no new encoder (${why.message})")
        writer?.finish()
        onEncoderStopped?.invoke()
    }

    /** A recording that goes on without an encoder tries to get one. */
    private fun retryEncoder() {
        if (writer?.hasFailed != true || !gateOpen) return
        try {
            renewWriter()
        } catch (e: Exception) {
            withoutEncoder(e)
        }
    }

    /**
     * A new stream after one whose encoder is gone. What that one had encoded goes out
     * first. The microphone goes on meanwhile, so what is missing counts until the new one is there.
     */
    private fun renewWriter() {
        val old = writer
        old?.finish()
        val new = makeWriter(old?.nextChunkIndex ?: 0)
        secondsBeforeWriter += old?.secondsWritten ?: 0.0
        writer = new
        val missing = old?.secondsMissing ?: 0.0
        missingBeforeWriter += missing
        notes.note("a new encoder; ${"%.1f".format(missing)} s are missing")
        sayMissing()
    }

    override fun goOnAlone() {
        retryEncoder()
        if (writer?.hasFailed == false) sayMissing()
    }

    /** Beside a live conversation nothing is said: it has the words. */
    override fun sayMissing() {
        val unsaid = missing - missingKnown
        if (storeOnly || unsaid < SHORTEST_GAP) return
        missingKnown = missing
        val gap = if (isRecording) Gap.GOES_ON else if (unsaid - missingAtTheEnd < SHORTEST_GAP) Gap.AT_THE_END else Gap.OVER
        onGap?.invoke(gapMessage(unsaid, gap))
    }

    /** What the recording's last writer didn't get out, noted. */
    private fun missingAtTheEnd(ended: SegmentWriter?): Double {
        val missing = ended?.secondsMissing ?: 0.0
        if (missing >= SHORTEST_GAP) notes.note("the last ${"%.1f".format(missing)} s are missing")
        return missing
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
        retryEncoder()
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
    }

    override fun resume() {
        val source = source ?: return
        if (writer?.hasFailed != false) renewWriter()
        source.resume()
        gateOpen = true
        notes.note("recorder resume")
    }

    /** System interruption: flush what was captured and hold. */
    override fun interrupt() {
        notes.note("recorder interrupt (microphone stopped)")
        gateOpen = false
        writer?.flush()
        source?.pause()
    }

    /**
     * Stops capture, uploads everything, reports what the server stored. The
     * recorder is free before the uploads end, as in [leave]: the next
     * recording may begin meanwhile, and nothing here touches it.
     */
    override suspend fun stop(): UploadOutcome {
        gateOpen = false
        source?.stop()
        source = null
        writer?.finish()
        if (holdingChunks) {
            cancel()
            return UploadOutcome(0, 0, emptyList(), CLAIM_FAILED_MESSAGE, prior = heldFirstIndex)
        }
        drainInbox()
        missingAtTheEnd = missingAtTheEnd(writer)
        missingBeforeWriter += missingAtTheEnd
        writer?.let {
            secondsBeforeWriter += it.secondsWritten
            afterLast = it.nextChunkIndex + indexShift
        }
        writer = null
        sayMissing()
        val sid = sessionId ?: return UploadOutcome(0, 0, emptyList())
        val token = ownerToken
        inbox = ChunkInbox()
        sessionId = null
        ownerToken = null
        stoppingId = sid
        val outcome = uploader.settle(sid)
        notes.note("recorder stop: ${outcome.produced} chunks produced, ${outcome.stored} stored, failed ${outcome.failed}")
        if (stoppingId == sid) stoppingId = null
        if (owners[sid] == token) owners.remove(sid)
        return outcome
    }

    /** Abandons the recording: uploads already stored stay; the segment not yet cut is dropped. */
    override fun cancel() {
        if (source != null) notes.note("recorder cancel")
        gateOpen = false
        source?.stop()
        source = null
        writer = null
        if (holdingChunks) {
            inbox.popAll()
            holdingChunks = false
        }
        sessionId?.let(uploader::close)
        releaseOwnership()
        sessionId = null
    }

    /**
     * Leaving mid-recording (#753): capture stops, the unfinished segment is
     * cut and queued with the others, nothing is finalized. The recorder is
     * free at once; the returned deferred finishes this recording and says
     * what became of it, then (unless a recorder on this phone opened the
     * session again) forgets it and calls [discard] (too short, nothing
     * earlier) or [release] (the server has every piece).
     */
    override fun leave(release: suspend (String) -> Unit, discard: suspend (String) -> Unit): Deferred<RecordingLeft> {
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
        return scope.async {
            val left: RecordingLeft = if (keep) {
                writer?.finish()
                missingAtTheEnd(writer)
                for (c in inbox.popAll()) uploader.enqueue(sid, RecordedChunk(c.index + shift, c.data, c.duration, storeOnly))
                val outcome = uploader.settle(sid)
                notes.note("recorder left: ${outcome.produced} chunks produced, ${outcome.stored} stored, failed ${outcome.failed}")
                when {
                    outcome.fatalMessage != null || outcome.produced == 0 -> RecordingLeft.Nothing
                    outcome.failed.isEmpty() -> RecordingLeft.Stored(sid)
                    else -> RecordingLeft.Pending(sid)
                }
            } else {
                notes.note("recorder left: ${"%.1f".format(recorded)} s, not kept")
                RecordingLeft.Empty(sid)
            }
            if (owners[sid] != token) {
                notes.note("recorder left: the session was opened again; left as it is")
                return@async RecordingLeft.Reopened(sid)
            }
            owners.remove(sid)
            when (left) {
                is RecordingLeft.Empty -> { uploader.forget(sid); discard(sid) }
                is RecordingLeft.Stored -> { uploader.forget(sid); release(sid) }
                else -> Unit
            }
            left
        }
    }

    /** The session is finished: forget its local upload state. */
    override fun forget(sessionId: String) {
        uploader.forget(sessionId)
        if (this.sessionId == sessionId) this.sessionId = null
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
