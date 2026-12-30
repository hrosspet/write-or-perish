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
 * What the server calls a recording this phone sends to (A.247, `recording` in
 * the answer to a chunk and to a sign of life). In all but [OPEN] recording
 * stops here.
 */
enum class RecordingState(val raw: String) {
    OPEN("open"),

    /** It holds as much as one recording may: finalized with that. */
    FULL("full"),

    /** Another device went on with it: that one finalizes. */
    CONTINUED("continued_elsewhere"),
    ENDED("ended"),
    ;

    companion object {
        /** A word this build does not know changes nothing. */
        fun from(raw: String?): RecordingState = entries.firstOrNull { it.raw == raw } ?: OPEN
    }
}

/**
 * What the server stored of one recording when it stopped (port of
 * `ChunkUploader.Outcome`).
 */
data class UploadOutcome(
    val produced: Int,
    val stored: Int,
    /**
     * Chunks of this stretch the server does not have (given up, or held back
     * behind a missing chunk 0). Non-empty = do not finalize. Chunks past the
     * recording's limit are not among them, nor those of an earlier stretch,
     * which come late (A.247).
     */
    val failed: List<Int>,
    val fatalMessage: String? = null,
    /** Chunks stored before this recording resumed the session (web `existingChunkCount`). */
    val prior: Int = 0,
    /** Chunks refused as past what one recording may hold: they wait on the phone, not counted at finalize. */
    val beyond: Int = 0,
    /** The server has ended the recording and took no more of it, or none that is still missing. */
    val isOver: Boolean = false,
    /**
     * The server's words when it refused a chunk that is still missing (402,
     * 429): why Stop cannot finalize (#755).
     */
    val refusal: String? = null,
    /**
     * `total_chunks` for finalize: one past the last chunk of this phone's
     * stretch that the server holds in this recording (none: the stretch's
     * first number).
     */
    val totalForFinalize: Int = prior + stored,
    /**
     * Another device continued the recording or ended it (A.247): the sentence
     * for the person. There is nothing for this phone to finalize.
     */
    val elsewhere: String? = null,
    /**
     * This phone has nothing to finalize any more: the account signed out
     * meanwhile (what is missing waits for its next sign-in), or the person
     * discarded the recording here.
     */
    val gone: Boolean = false,
)

/** What became of a recording left mid-way (port of `RecordingLeft`, #753). */
sealed interface RecordingLeft {
    /** Nothing was recording, or a continued recording still waited for its claim (nothing of it was sent, #388). */
    data object Nothing : RecordingLeft

    /** No earlier piece and less than the shortest kept recording: the session is discarded. */
    data class Empty(val sessionId: String) : RecordingLeft

    /** The server has every chunk: the session is released, so it is offered for recovery at once. */
    data class Stored(val sessionId: String) : RecordingLeft

    /** Chunks are still on the phone: they go on being sent, and the session is released after them. */
    data class Pending(val sessionId: String) : RecordingLeft

    /** A recorder on this phone opened the session again before the uploads settled. */
    data class Reopened(val sessionId: String) : RecordingLeft
}
