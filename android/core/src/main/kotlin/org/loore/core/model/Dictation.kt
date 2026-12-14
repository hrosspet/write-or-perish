package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.net.SseEvent
import java.time.Instant

// A dictation's payloads (ports of `SaveAsNodeResponse` in `Drafts.swift` and
// `TranscriptionStreamEvent` in `StreamEvents.swift`).

/** `POST /api/drafts/streaming/<sid>/save-as-node` (201): the recorded entry, and its reply when one was asked for. */
data class SaveAsNodeResponse(
    val id: Int,
    val userNodeId: Int? = null,
    val tipId: Int? = null,
    val content: String? = null,
    val parentId: Int? = null,
    val privacyLevel: PrivacyLevel? = null,
    val aiUsage: AIUsage? = null,
    val conversationId: Int? = null,
    val llmNodeId: Int? = null,
    val taskId: String? = null,
    val spendCapped: Boolean = false,
    /** The cap is one only the first payment lifts (#438), not the month's. */
    val spendCapLiftsWithPayment: Boolean = false,
    /** The day the cap opens again (`spend_cap_lifts_on`), when capped. */
    override val spendCapLiftsOn: Instant? = null,
    /** First letters: the free period's cap and the server's sentence for it. */
    override val spendCapLiftsWithFounder: Boolean = false,
    override val spendCapMessage: String? = null,
    val llmError: String? = null,
    /** Payments on, no AI replies (#438): the entry is saved, the reply skipped. */
    val subscriptionRequired: Boolean = false,
    val subscriptionMessage: String? = null,
    /** Why the reply was skipped, as a code: `thread_too_long` (#648), `auto_generate_off`, `ai_usage_none`. */
    val llmErrorCode: String? = null,
) : SpendCapCarrying {
    /** Payments on, no AI replies (#438): the message to show, or null. */
    val subscriptionNotice: String?
        get() = if (subscriptionRequired) subscriptionMessage ?: ApiError.DEFAULT_SUBSCRIPTION_MESSAGE else null

    companion object {
        fun from(o: JsonObject) = SaveAsNodeResponse(
            id = o.requireInt("id"),
            userNodeId = o.int("user_node_id"),
            tipId = o.int("tip_id"),
            content = o.string("content"),
            parentId = o.int("parent_id"),
            privacyLevel = o.string("privacy_level")?.let(::PrivacyLevel),
            aiUsage = o.string("ai_usage")?.let(::AIUsage),
            conversationId = o.int("conversation_id"),
            llmNodeId = o.int("llm_node_id"),
            taskId = o.string("task_id"),
            spendCapped = o.bool("spend_capped", false),
            spendCapLiftsWithPayment = o.bool("spend_cap_lifts_with_payment", false),
            spendCapLiftsOn = o.instant("spend_cap_lifts_on"),
            spendCapLiftsWithFounder = o.bool("spend_cap_lifts_with_founder", false),
            spendCapMessage = o.string("spend_cap_message"),
            llmError = o.string("llm_error"),
            subscriptionRequired = o.bool("subscription_required", false),
            subscriptionMessage = o.string("subscription_message"),
            llmErrorCode = o.string("llm_error_code"),
        )
    }
}

/** An event of `GET /api/sse/drafts/<session_id>/transcription-stream`. */
sealed interface TranscriptionStreamEvent {
    data class ChunkComplete(val chunkIndex: Int) : TranscriptionStreamEvent

    /**
     * [code]: set when the chunk's audio is kept without its text
     * (`RecordingLimits.untranscribedMessage`), not for a failure.
     */
    data class ChunkError(val chunkIndex: Int, val error: String?, val code: String? = null) : TranscriptionStreamEvent

    /** The whole assembled transcript: the form's text is replaced with it. */
    data class ContentUpdate(val content: String, val completedChunks: Int) : TranscriptionStreamEvent

    data class AllComplete(
        val content: String? = null,
        val draftId: Int? = null,
        val llmNodeId: Int? = null,
        val warning: String? = null,
    ) : TranscriptionStreamEvent

    data class Error(val message: String) : TranscriptionStreamEvent
    data object Heartbeat : TranscriptionStreamEvent
    data object Close : TranscriptionStreamEvent
    data class Other(val name: String) : TranscriptionStreamEvent

    companion object {
        fun from(event: SseEvent): TranscriptionStreamEvent {
            val o = event.json
            return when (event.event) {
                "chunk_complete" -> ChunkComplete(o?.int("chunk_index") ?: -1)
                "chunk_error" -> ChunkError(o?.int("chunk_index") ?: -1, o?.string("error"), o?.string("code"))
                "content_update" -> ContentUpdate(o?.string("content") ?: "", o?.int("completed_chunks") ?: 0)
                "all_complete" -> AllComplete(o?.string("content"), o?.int("draft_id"), o?.int("llm_node_id"), o?.string("warning"))
                "error" -> Error(o?.string("error") ?: o?.string("message") ?: "Transcription failed")
                "heartbeat" -> Heartbeat
                "close" -> Close
                else -> Other(event.event)
            }
        }
    }
}
