package org.loore.core.audio

/**
 * One upload-ready piece of a recording (port of `RecordedChunk`,
 * `SegmentPackager.swift`): chunk 0 is the initialization segment followed by
 * the first media segment; later chunks are one media segment each.
 */
class RecordedChunk(
    /** 0-based, continuing across pauses and resumes. */
    val index: Int,
    val data: ByteArray,
    /** Seconds of audio in this chunk (from the sample count). */
    val duration: Double,
    /** A live conversation goes on and writes its words down: the server only keeps the sound (docs/LIVE-CALL.md). */
    val storeOnly: Boolean = false,
) {
    override fun equals(other: Any?): Boolean =
        other is RecordedChunk && other.index == index && other.duration == duration && other.storeOnly == storeOnly &&
            other.data.contentEquals(data)

    override fun hashCode(): Int = 31 * (31 * index + data.contentHashCode()) + duration.hashCode()

    override fun toString(): String = "RecordedChunk(index=$index, ${data.size} bytes, ${"%.2f".format(duration)} s)"
}

/**
 * What the server stored of one recording when it stopped (port of
 * `ChunkUploader.Outcome`).
 */
data class UploadOutcome(
    val produced: Int,
    val stored: Int,
    /**
     * Chunks the server does not have (given up, or held back behind a
     * missing chunk 0). Non-empty = do not finalize. Chunks refused past the
     * recording's limit are not among them ([beyond]).
     */
    val failed: List<Int>,
    val fatalMessage: String? = null,
    /** Chunks stored before this recording resumed the session (web `existingChunkCount`). */
    val prior: Int = 0,
    /** Chunks refused as past what one recording may hold: never sent, and not counted at finalize. */
    val beyond: Int = 0,
    /** The server has ended the recording and took no more: [failed] will never arrive. */
    val isOver: Boolean = false,
) {
    /**
     * `total_chunks` for finalize: the session's chunk count, counting only the
     * stored ones when some were given up (otherwise the server waits 10
     * minutes for them) or refused past the recording's limit.
     */
    val totalForFinalize: Int get() = prior + (if (failed.isEmpty()) produced - beyond else stored)
}

/** What became of a recording left mid-way (port of `RecordingLeft`, #753). */
sealed interface RecordingLeft {
    /** Nothing was recording, or a continued recording still waited for its claim (nothing of it was sent, #388). */
    data object Nothing : RecordingLeft

    /** No earlier piece and less than the shortest kept recording: the session is discarded. */
    data class Empty(val sessionId: String) : RecordingLeft

    /** The server has every chunk: the session is released, so it is offered for recovery at once. */
    data class Stored(val sessionId: String) : RecordingLeft

    /** Chunks are still on the phone: they stay queued and the session is not released. */
    data class Pending(val sessionId: String) : RecordingLeft

    /** A recorder on this phone opened the session again before the uploads settled. */
    data class Reopened(val sessionId: String) : RecordingLeft
}
