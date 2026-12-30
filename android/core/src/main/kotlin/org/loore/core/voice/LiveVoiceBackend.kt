package org.loore.core.voice

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.onEach
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.feature.ToolApproval
import org.loore.core.json.double
import org.loore.core.json.string
import org.loore.core.model.GleanSources
import org.loore.core.model.LLMStatus
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.net.SseClient
import org.loore.core.net.SseMessage
import org.loore.core.net.await
import java.io.IOException

/**
 * Voice routes the shared [ApiPath] does not list yet (kept here so the
 * recording work adding paths to [ApiPath] at the same time does not collide).
 */
object VoicePaths {
    const val TIMING = "/api/voice/timing"
    const val TIMING_CLOCK = "/api/voice/timing/clock"
    fun sseNodeTTS(nodeId: Int) = "/api/sse/nodes/$nodeId/tts-stream"
}

/**
 * [VoiceBackend] over the app's [ApiClient] and [SseClient] (port of
 * `LiveVoiceBackend`). [deviceKey] is this install's recording device key
 * (`RecordingDevice.key` on the iPhone: one random id kept on the phone),
 * sent with init, claim, finalize and release (#388). Nothing here logs.
 */
class LiveVoiceBackend(
    private val api: () -> ApiClient,
    private val deviceKey: () -> String,
    private val sse: () -> SseClient = { SseClient(api()) },
    /** The TTS stream's reconnect and stall rules (tests shorten the reconnect delay). */
    private val sseOptions: SseClient.Options = SseClient.Options(),
) : VoiceBackend, VoiceScreenChecks {
    override suspend fun startSession(parentId: Int?, aiUsage: String): StreamingInitResponse {
        val body = buildJsonObject {
            put("privacy_level", "private")
            put("ai_usage", aiUsage)
            put("label", "Voice")
            put("device_key", deviceKey())
            if (parentId != null) put("parent_id", parentId) else put("parent_id", JsonNull)
        }
        return api().post(ApiPath.STREAMING_INIT, body, StreamingInitResponse::from)
    }

    override suspend fun claimSession(sessionId: String): StreamingClaimResponse =
        api().post(ApiPath.streamingClaim(sessionId), buildJsonObject { put("device_key", deviceKey()) }, StreamingClaimResponse::from)

    override fun uploadUrl(sessionId: String): String = ApiPath.streamingChunk(sessionId)

    override suspend fun finalize(
        sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?, gaveWay: Boolean,
    ) {
        val body = buildJsonObject {
            put("total_chunks", totalChunks)
            put("label", "Voice")
            put("device_key", deviceKey())
            if (parentId != null) put("parent_id", parentId)
            if (model != null) put("model", model)
            if (entry != null) put("entry", entry)
            if (gaveWay) put("gave_way", true)
        }
        api().send(ApiRequest.json("POST", ApiPath.streamingFinalize(sessionId), body).copy(timeoutSeconds = FINALIZE_TIMEOUT_SECONDS))
    }

    override suspend fun sessionStatus(sessionId: String): StreamingSessionStatus =
        api().get(ApiPath.streamingStatus(sessionId), poll = true, read = StreamingSessionStatus::from)

    override suspend fun legacyVoice(
        content: String,
        model: String?,
        aiUsage: String?,
        parentId: Int?,
        sessionId: String?,
        entry: String?,
    ): VoiceSessionResponse {
        val body = buildJsonObject {
            put("content", content)
            if (model != null) put("model", model)
            if (aiUsage != null) put("ai_usage", aiUsage)
            if (parentId != null) put("parent_id", parentId)
            if (sessionId != null) put("session_id", sessionId)
            if (entry != null) put("entry", entry)
        }
        return api().post(ApiPath.VOICE, body, VoiceSessionResponse::from)
    }

    override suspend fun llmStatus(nodeId: Int): LLMStatus = api().get(ApiPath.llmStatus(nodeId), poll = true, read = LLMStatus::from)

    /** `{}`: the server's default glean model (the Voice screen has no picker, #473). */
    override suspend fun startGlean(nodeId: Int, source: String?): GleanStartResponse =
        api().post(GleanSources.path(source, nodeId), JsonObject(emptyMap()), GleanStartResponse::from)

    override suspend fun requestTTS(nodeId: Int): TTSTriggerOutcome {
        val client = api()
        val path = ApiPath.nodeTTS(nodeId)
        val response = client.execute(ApiRequest.json("POST", path, null))
        val url = client.decode(response.body, path) { it.string("tts_url") }
        return if (response.status == 200 && url != null) TTSTriggerOutcome.Ready(url) else TTSTriggerOutcome.Started
    }

    override suspend fun ttsStatus(nodeId: Int): TTSStatus = api().get(ApiPath.nodeTTSStatus(nodeId), poll = true, read = TTSStatus::from)

    /** Tracks chunk indices so a dropped connection resumes after the last one. */
    override fun ttsStream(nodeId: Int, lastChunk: Int?): Flow<SseMessage> {
        val tracker = LastChunkTracker()
        val initial = lastChunk?.let { listOf("last_chunk" to "$it") } ?: emptyList()
        return sse().subscribe(VoicePaths.sseNodeTTS(nodeId), initial, sseOptions, resumeQuery = tracker::resumeQuery)
            .onEach { message -> if (message is SseMessage.Event) tracker.observe(message.event) }
    }

    override suspend fun discard(sessionId: String) {
        quietly { api().send(ApiRequest("DELETE", ApiPath.streamingDiscard(sessionId))) }
    }

    override suspend fun release(sessionId: String) {
        quietly { api().send(streamingRelease(sessionId)) }
    }

    override suspend fun pendingApprovals(nodeId: Int): List<ToolApproval> =
        api().get(ApiPath.TOOL_APPROVALS, listOf("node" to "$nodeId")) { ToolApproval.list(it["pending"] as? JsonArray) }

    override suspend fun approvalAnnouncement(nodeId: Int): ApprovalAnnouncement =
        api().get(ApiPath.VOICE_APPROVAL_ANNOUNCEMENT, listOf("node" to "$nodeId"), read = ApprovalAnnouncement::from)

    override suspend fun timingClock(): Double =
        api().get(VoicePaths.TIMING_CLOCK, poll = true) { it.double("t") ?: throw IllegalArgumentException("missing t") }

    override suspend fun postTiming(nodeId: Int, marks: Map<String, Double>, offsetMs: Double, rttMs: Double) {
        val body = buildJsonObject {
            put("node_id", nodeId)
            put("marks", buildJsonObject { marks.forEach { (k, v) -> put(k, v) } })
            put("offset_ms", offsetMs)
            put("rtt_ms", rttMs)
        }
        quietly { api().send(ApiRequest.json("POST", VoicePaths.TIMING, body)) }
    }

    // The Voice screen's own checks (VoiceView.swift).

    /** `GET /api/voice/availability?parent=<id>`: null when there is no answer (not a block). */
    override suspend fun availability(threadId: Int): VoiceAvailability? = try {
        api().get(ApiPath.VOICE_AVAILABILITY, listOf("parent" to "$threadId"), read = VoiceAvailability::from)
    } catch (e: ApiError) {
        null
    }

    /** `GET /api/drafts/interrupted`, newest first; empty when there is no answer. */
    override suspend fun interruptedDrafts(): List<InterruptedDraft> = try {
        val response = api().execute(ApiRequest("GET", ApiPath.INTERRUPTED_DRAFTS))
        InterruptedDraft.list(response.body)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        emptyList()
    }

    /**
     * `GET /api/voice/refusal/<code>.mp3`: the refusal's sentence in the
     * replies' voice (`AudioCenter.refusalClip`), for [RefusalVoice.fetch]; null
     * when offline, refused, not made, empty, or slower than [SpokenRefusal.CLIP_WAIT].
     */
    suspend fun refusalClip(refusal: SpokenRefusal): ByteArray? =
        withTimeoutOrNull((SpokenRefusal.CLIP_WAIT * 1000).toLong()) {
            val client = api()
            val request = ApiRequest("GET", refusal.clipPath, accept = "audio/mpeg")
            try {
                client.clientFor(request).newCall(client.buildRequest(request)).await().use { response ->
                    if (response.code != 200) return@use null
                    withContext(Dispatchers.IO) { response.body.bytes() }.takeIf { it.isNotEmpty() }
                }
            } catch (e: IOException) {
                null
            }
        }

    /**
     * The question a first reflection without an invitation opens with (PR 883,
     * `GET /api/free-period/question.mp3`, one file made once for everyone), or
     * null: offline, not there (404), or slower than 20 s. Never asks for speech.
     */
    suspend fun firstQuestionClip(): ByteArray? =
        withTimeoutOrNull(FIRST_QUESTION_WAIT_MS) {
            val client = api()
            val request = ApiRequest("GET", ApiPath.FREE_PERIOD_QUESTION_AUDIO, accept = "audio/mpeg")
            try {
                client.clientFor(request).newCall(client.buildRequest(request)).await().use { response ->
                    if (response.code != 200) return@use null
                    withContext(Dispatchers.IO) { response.body.bytes() }.takeIf { it.isNotEmpty() }
                }
            } catch (e: IOException) {
                null
            }
        }

    /** `POST …/release` for a recording this phone left mid-way (#753), with its device key. */
    fun streamingRelease(sessionId: String): ApiRequest =
        ApiRequest.json("POST", ApiPath.streamingRelease(sessionId), buildJsonObject { put("device_key", deviceKey()) })
            .copy(timeoutSeconds = RELEASE_TIMEOUT_SECONDS)

    private suspend fun quietly(block: suspend () -> Unit) {
        try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Ignored, as the iPhone's `try?`: these answers change nothing.
        }
    }

    companion object {
        /** `finalize` waits up to two minutes (the server assembles the session). */
        const val FINALIZE_TIMEOUT_SECONDS = 120L

        /** The first question's audio waits at most this long (the iPhone's request timeout, 20 s). */
        const val FIRST_QUESTION_WAIT_MS = 20_000L

        /**
         * A release waits at most this long (`AudioCenter.releaseTimeout`): a
         * session left offline is offered for recovery after the server's live
         * window instead.
         */
        const val RELEASE_TIMEOUT_SECONDS = 5L
    }
}
