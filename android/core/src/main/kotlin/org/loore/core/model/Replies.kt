package org.loore.core.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.obj
import org.loore.core.json.string

/**
 * `GET /api/nodes/<id>/llm-status` (port of `LLMStatus`): the source of
 * truth while a reply is written.
 */
data class LLMStatus(
    val nodeId: Int = 0,
    val status: TaskStatus? = null,
    val progress: Int = 0,
    /** User-facing failure text. */
    val error: String? = null,
    /** Why the server refused the reply, as a code (`thread_too_long`, #648). */
    val errorCode: String? = null,
    /** A completed reply: how close the thread it ends is to its limit (#648). */
    val threadLength: ThreadLength? = null,
    val threadLengthMessage: String? = null,
    /** The answer continues on another node (#158): follow it. */
    val continuationNodeId: Int? = null,
    /** The reply's TTS task (pending at node creation in a Voice chain). */
    val ttsTaskStatus: TaskStatus? = null,
    /** TTS is spoken while the reply is written (`tts_task_id == "voice-stream"`). */
    val ttsStreaming: Boolean = false,
    /** Present when status is completed or cancelled; a [closing] turn's as soon as it has words. */
    val content: String? = null,
    /** The person spoke over it (`interrupted`). */
    val spokenOver: SpokenOver? = null,
    val toolCallsMeta: List<ToolCallMeta>? = null,
    /** "batch" while a batch read waits at the provider. */
    val stage: String? = null,
    val feedPicksCount: Int? = null,
    val warnings: List<String> = emptyList(),
    /** Loore's last turn after a live conversation (docs/LIVE-CALL.md, "Stop"), and whether its words are spoken. */
    val closing: Boolean = false,
    val aloud: Boolean? = null,
    /** The completed node's id, when the poll names it. */
    val completedNodeId: Int? = null,
) {
    companion object {
        fun from(o: JsonObject) = LLMStatus(
            nodeId = o.int("node_id", 0),
            status = o.string("status")?.let(::TaskStatus),
            progress = o.int("progress", 0),
            error = o.string("error"),
            errorCode = o.string("error_code"),
            threadLength = ThreadLength.from(o.string("thread_length")),
            threadLengthMessage = ThreadLength.message(o.string("thread_length_message")),
            continuationNodeId = o.int("continuation_node_id"),
            ttsTaskStatus = o.string("tts_task_status")?.let(::TaskStatus),
            ttsStreaming = o.bool("tts_streaming", false),
            content = o.string("content"),
            spokenOver = SpokenOver.from(o.obj("interrupted")),
            toolCallsMeta = if (o["tool_calls_meta"] is JsonArray) o.list("tool_calls_meta", ToolCallMeta::from) else null,
            stage = o.string("stage"),
            feedPicksCount = o.int("feed_picks_count"),
            warnings = (o["warnings"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
                ?: emptyList(),
            closing = o.bool("closing", false),
            aloud = o.bool("aloud"),
            completedNodeId = o.obj("node")?.int("id"),
        )
    }
}

/** `GET /api/nodes/<id>/delete-impact` answer. */
data class DeleteImpactResponse(val orphanedSystemPromptId: Int?) {
    companion object {
        fun from(o: JsonObject) = DeleteImpactResponse(o.int("orphaned_system_prompt_id"))
    }
}
