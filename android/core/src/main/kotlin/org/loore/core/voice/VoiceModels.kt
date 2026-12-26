package org.loore.core.voice

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.MissingFieldException
import org.loore.core.json.bool
import org.loore.core.json.double
import org.loore.core.json.flexibleInt
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.model.AIUsage
import org.loore.core.model.ChosenSettings
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.TaskStatus
import org.loore.core.net.SseEvent
import java.time.Instant

// The payloads of a voice turn (ports of `Drafts.swift`, `Replies.swift` and
// `StreamEvents.swift`), read by hand as the rest of :core reads JSON: only
// ids are required, any other odd field becomes its default.

/** `streaming_status` of a recording session (an unknown value keeps its raw string). */
@JvmInline
value class StreamingStatus(val raw: String) {
    companion object {
        val RECORDING = StreamingStatus("recording")
        val FINALIZING = StreamingStatus("finalizing")
        val COMPLETED = StreamingStatus("completed")
        val FAILED = StreamingStatus("failed")
    }
}

/** `POST /api/drafts/streaming/init` (201). */
data class StreamingInitResponse(
    val sessionId: String,
    val draftId: Int? = null,
    /** `/api/sse/drafts/<session_id>/transcription-stream` (not used by Voice). */
    val sseUrl: String? = null,
) {
    companion object {
        fun from(o: JsonObject) = StreamingInitResponse(
            sessionId = o.string("session_id") ?: throw MissingFieldException("session_id"),
            draftId = o.int("draft_id"),
            sseUrl = o.string("sse_url"),
        )
    }
}

/**
 * `POST /api/drafts/streaming/<sid>/claim` (200): this phone continues an
 * interrupted recording and is its writer from now on (#388).
 */
data class StreamingClaimResponse(
    /** One past the highest chunk the server has: the continuation starts here. */
    val nextChunkIndex: Int? = null,
) {
    companion object {
        fun from(o: JsonObject) = StreamingClaimResponse(o.int("next_chunk_index"))
    }
}

/** `GET /api/drafts/streaming/<sid>/status`. */
data class StreamingSessionStatus(
    val sessionId: String? = null,
    val draftId: Int? = null,
    val streamingStatus: StreamingStatus? = null,
    val streamingMimeType: String? = null,
    val totalChunks: Int? = null,
    val completedChunks: Int = 0,
    val failedChunks: Int = 0,
    val chunks: List<Chunk> = emptyList(),
    val content: String = "",
    /** The Voice chain created the reply. */
    val llmNodeId: Int? = null,
    /** The user's message node, which the reply hangs under (#514). */
    val userNodeId: Int? = null,
    /** The reply was skipped (spend cap, bad placeholder, …). */
    val warning: String? = null,
    /**
     * The skipped reply's reason as a code the app acts on: `thread_too_long`
     * (#648) and the refusals Voice says aloud (#651).
     */
    val warningCode: String? = null,
    /** Some device records it now, or holds it: a form that waits for its text lets go (A.247). */
    val live: Boolean = false,
    /** What the recording has now (A.247); null: a server from before. */
    val recorded: ChosenSettings? = null,
) {
    data class Chunk(
        val chunkIndex: Int,
        /** "stored" | "processing" | "pending" | "completed" | "failed" */
        val status: String,
        val text: String? = null,
        val error: String? = null,
    ) {
        companion object {
            fun from(o: JsonObject) = Chunk(
                chunkIndex = o.requireInt("chunk_index"),
                status = o.string("status") ?: throw MissingFieldException("status"),
                text = o.string("text"),
                error = o.string("error"),
            )
        }
    }

    /** Next chunk index to use when resuming (map B R3). */
    val nextChunkIndex: Int get() = (chunks.maxOfOrNull { it.chunkIndex } ?: -1) + 1

    companion object {
        fun from(o: JsonObject) = StreamingSessionStatus(
            sessionId = o.string("session_id"),
            draftId = o.int("draft_id"),
            streamingStatus = o.string("streaming_status")?.let(::StreamingStatus),
            streamingMimeType = o.string("streaming_mime_type"),
            totalChunks = o.int("total_chunks"),
            completedChunks = o.int("completed_chunks", 0),
            failedChunks = o.int("failed_chunks", 0),
            chunks = o.list("chunks", Chunk::from),
            content = o.string("content", ""),
            llmNodeId = o.int("llm_node_id"),
            userNodeId = o.int("user_node_id"),
            warning = o.string("warning"),
            warningCode = o.string("warning_code"),
            live = o.bool("live", false),
            recorded = o.obj("recorded")?.let(ChosenSettings::from),
        )
    }
}

/** `POST /api/voice/` (the older turn start, 202). */
data class VoiceSessionResponse(
    val llmNodeId: Int,
    val parentId: Int? = null,
    val userNodeId: Int? = null,
    val taskId: String? = null,
) {
    companion object {
        fun from(o: JsonObject) = VoiceSessionResponse(
            llmNodeId = o.requireInt("llm_node_id"),
            parentId = o.int("parent_id"),
            userNodeId = o.int("user_node_id"),
            taskId = o.string("task_id"),
        )
    }
}

/**
 * A recording that waits for the person: an element of
 * `GET /api/drafts/interrupted` (newest first), and the one of a writing
 * form's place (`Draft.recording`). The claim names the number a continuation
 * starts at, not [chunkCount].
 */
data class InterruptedDraft(
    val id: Int,
    val sessionId: String,
    val parentId: Int? = null,
    val label: String? = null,
    val content: String = "",
    val chunkCount: Int = 0,
    /** How long the recording is; its clock goes on from there (A.249). An older server doesn't say: 15 s a chunk. */
    val recordedSeconds: Double = chunkCount * 15.0,
    val hasStoredChunks: Boolean = false,
    /** "audio/webm" | "audio/mp4" | null */
    val streamingMimeType: String? = null,
    val createdAt: Instant? = null,
    val updatedAt: Instant? = null,
    val parentDeleted: Boolean = false,
    val warning: String? = null,
    /** Pieces of a recording that had no place in it any more (they came after its end, for one), and why, for the person (A.247). */
    val note: String? = null,
    /** Another device still holds it, paused or without a connection. Taken up here, it stops there. */
    val liveElsewhere: Boolean = false,
    /** What it has (`recorded`, A.247). From a server from before: null where it is no stricter than what a new text starts with there. */
    val settings: ChosenSettings = ChosenSettings(),
) {

    /** Whether this phone can go on recording it: a browser's WebM can't be joined with what the phone records. */
    val canContinueHere: Boolean get() = streamingMimeType == null || streamingMimeType == "audio/mp4"

    companion object {
        fun from(o: JsonObject) = InterruptedDraft(
            id = o.requireInt("id"),
            sessionId = o.string("session_id") ?: throw MissingFieldException("session_id"),
            parentId = o.int("parent_id"),
            label = o.string("label"),
            content = o.string("content", ""),
            chunkCount = o.int("chunk_count", 0),
            recordedSeconds = o.double("recorded_seconds") ?: (o.int("chunk_count", 0) * 15.0),
            hasStoredChunks = o.bool("has_stored_chunks", false),
            streamingMimeType = o.string("streaming_mime_type"),
            createdAt = o.instant("created_at"),
            updatedAt = o.instant("updated_at"),
            parentDeleted = o.bool("parent_deleted", false),
            warning = o.string("warning"),
            note = o.string("note"),
            liveElsewhere = o.bool("live_elsewhere", false),
            settings = ChosenSettings.from(o.obj("recorded") ?: o),
        )

        /** The list answer, all or nothing (an element without its ids empties it, as on the iPhone). */
        fun list(text: String): List<InterruptedDraft> {
            val array = LooreJson.parse(text) as? JsonArray ?: return emptyList()
            return array.map { element ->
                val o = element as? JsonObject ?: return emptyList()
                runCatching { from(o) }.getOrNull() ?: return emptyList()
            }
        }
    }
}

/**
 * `POST /api/read/from-node/<id>` answer (202): a glean (#435). The gleaning's
 * pending node, or (the admin's auto-generate-off path) only the prompt node.
 */
data class GleanStartResponse(val llmNodeId: Int?, val promptNodeId: Int? = null, val taskId: String? = null) {
    /** The node to open: the gleaning, else the prompt node. */
    val openId: Int? get() = llmNodeId ?: promptNodeId

    companion object {
        fun from(o: JsonObject) = GleanStartResponse(
            llmNodeId = o.flexibleInt("llm_node_id"),
            promptNodeId = o.flexibleInt("prompt_node_id"),
            taskId = o.string("task_id"),
        )
    }
}

/** `POST /api/nodes/<id>/tts`: [Ready] for 200 with the file, [Started] for 202. */
sealed interface TTSTriggerOutcome {
    data class Ready(val url: String) : TTSTriggerOutcome
    data object Started : TTSTriggerOutcome
}

/** `GET /api/nodes/<id>/tts-status`. */
data class TTSStatus(
    val nodeId: Int? = null,
    val status: TaskStatus? = null,
    val progress: Int = 0,
    /** `node.audio_tts_url`: the whole file once the TTS completed. */
    val audioTtsUrl: String? = null,
) {
    companion object {
        fun from(o: JsonObject) = TTSStatus(
            nodeId = o.int("node_id"),
            status = o.string("status")?.let(::TaskStatus),
            progress = o.int("progress", 0),
            audioTtsUrl = o.obj("node")?.takeIf { it.int("id") != null }?.string("audio_tts_url"),
        )
    }
}

/** An event of `GET /api/sse/{nodes|profiles|items}/<id>/tts-stream` (port of `TTSStreamEvent`). */
sealed interface TTSStreamEvent {
    data class Chunk(
        val chunkIndex: Int,
        /** Relative `/media/...` path (cache-busting query included). */
        val audioUrl: String,
        val duration: Double? = null,
        val sectionIndex: Int? = null,
        val sectionTitle: String? = null,
    )

    data class Complete(val ttsUrl: String? = null, val continuationNodeId: Int? = null, val preview: String? = null)

    data class ChunkReady(val chunk: Chunk) : TTSStreamEvent
    data class AllComplete(val complete: Complete) : TTSStreamEvent
    data class Error(val message: String) : TTSStreamEvent
    data object Heartbeat : TTSStreamEvent
    data object Close : TTSStreamEvent
    data class Other(val name: String) : TTSStreamEvent

    companion object {
        fun from(event: SseEvent): TTSStreamEvent {
            val o = event.json
            return when (event.event) {
                "chunk_ready" -> {
                    val index = o?.int("chunk_index")
                    val url = o?.string("audio_url")
                    if (index != null && url != null) {
                        ChunkReady(Chunk(index, url, o.double("duration"), o.int("section_index"), o.string("section_title")))
                    } else {
                        Other(event.event)
                    }
                }
                "all_complete" -> AllComplete(
                    Complete(o?.string("tts_url"), o?.int("continuation_node_id"), o?.string("preview")),
                )
                "error" -> Error(o?.string("message") ?: o?.string("error") ?: "TTS generation failed")
                "heartbeat" -> Heartbeat
                "close" -> Close
                else -> Other(event.event)
            }
        }
    }
}

/**
 * The highest `chunk_index` a TTS stream delivered, so a dropped connection
 * resumes after it (port of `LastChunkTracker`). Read from the stream's
 * reconnect, which may run on another thread.
 */
class LastChunkTracker {
    @Volatile
    private var highest: Int? = null

    @Synchronized
    fun observe(event: SseEvent) {
        val index = event.json?.int("chunk_index") ?: return
        highest = maxOf(highest ?: index, index)
    }

    val lastChunk: Int? get() = highest

    /** `last_chunk=<n>` once a chunk was seen, else nothing. */
    fun resumeQuery(): List<Pair<String, String>> = highest?.let { listOf("last_chunk" to "$it") } ?: emptyList()
}

/** Chapter titles of the reply's queue (port of `ChapterTitle`, web VoicePage). */
object ChapterTitle {
    const val MAX_LENGTH = 44
    const val PLACEHOLDER = "…"

    private val markup = Regex("[#*_`>\\[\\]]")
    private val spaces = Regex("\\s+")

    /** The node's text without markdown, at most 44 characters, cut at a word after character 20. */
    fun from(content: String?): String? {
        val clean = (content ?: "").replace(markup, "").replace(spaces, " ").trim(' ')
        if (clean.isEmpty()) return null
        if (clean.codePointCount(0, clean.length) <= MAX_LENGTH) return clean
        val cut = clean.substring(0, clean.offsetByCodePoints(0, MAX_LENGTH))
        val space = cut.lastIndexOf(' ')
        if (space >= 0 && cut.codePointCount(0, space) > 20) return cut.substring(0, space) + "…"
        return "$cut…"
    }

    /** Roman numerals for chain chapters on the Voice screen. */
    val roman = listOf("I", "II", "III", "IV", "V", "VI", "VII", "VIII")

    fun numeral(index: Int): String = roman.getOrNull(index) ?: "${index + 1}"
}
