package org.loore.core.voice

import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.audio.RecordingState
import org.loore.core.audio.SignsOfLife
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.TaskStatus
import org.loore.core.net.ApiError
import org.loore.core.net.SseClient
import org.loore.core.net.SseMessage

/**
 * [LiveVoiceBackend] against a local test server: each route's path, method
 * and body as the iPhone's `LiveVoiceBackend` sends them, and the answers it
 * reads. Nothing here reaches a real backend.
 */
class LiveVoiceBackendTest {
    private val backend = TestBackend()
    private val voice = LiveVoiceBackend(
        api = { backend.client },
        deviceKey = { "device-1" },
        sseOptions = SseClient.Options(reconnectDelayMs = 50),
    )

    @After
    fun close() = backend.close()

    private fun stream(body: String) = MockResponse().setHeader("Content-Type", "text/event-stream").setBody(body)

    @Test
    fun startAndClaimSendTheDeviceKey() = runBlocking {
        backend.stub { r ->
            when (r.call) {
                "POST /api/drafts/streaming/init" -> backend.json(201, """{"session_id":"s-1","draft_id":7,"sse_url":"/api/sse/drafts/s-1/transcription-stream"}""")
                "POST /api/drafts/streaming/s-1/claim" -> backend.json(200, """{"next_chunk_index":5}""")
                else -> backend.json(404, "{}")
            }
        }
        assertEquals("s-1", voice.startSession(null, "chat").sessionId)
        val init = backend.body("POST /api/drafts/streaming/init")!!
        assertEquals("private", init["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("chat", init["ai_usage"]?.jsonPrimitive?.content)
        assertEquals("Voice", init["label"]?.jsonPrimitive?.content)
        assertEquals("device-1", init["device_key"]?.jsonPrimitive?.content)
        assertEquals("a fresh conversation sends parent_id null", JsonNull, init["parent_id"])

        voice.startSession(50, "none")
        assertEquals(50, backend.body("POST /api/drafts/streaming/init")?.int("parent_id"))

        assertEquals(5, voice.claimSession("s-1").nextChunkIndex)
        assertEquals("device-1", backend.body("POST /api/drafts/streaming/s-1/claim")?.string("device_key"))
        assertEquals("/api/drafts/streaming/s-1/audio-chunk", voice.uploadUrl("s-1"))
    }

    @Test
    fun finalizeSendsOnlyWhatItHas() = runBlocking {
        backend.stub { backend.json(202, """{"message":"ok","task_id":"t"}""") }
        voice.finalize("s-1", 4, null, null, null)
        val bare = backend.body("POST /api/drafts/streaming/s-1/finalize")!!
        assertEquals(setOf("total_chunks", "label", "device_key"), bare.keys)
        assertEquals(4, bare.int("total_chunks"))
        voice.finalize("s-1", 4, 101, "gpt-6-luna", "glean")
        val full = backend.body("POST /api/drafts/streaming/s-1/finalize")!!
        assertEquals(101, full.int("parent_id"))
        assertEquals("gpt-6-luna", full.string("model"))
        assertEquals("glean", full.string("entry"))
    }

    @Test
    fun aRetriedFinalizesRefusalReachesTheController() = runBlocking {
        backend.stub { backend.json(400, """{"error":"Streaming session is not in recording state"}""") }
        try {
            voice.finalize("s-1", 4, null, null, null)
            fail()
        } catch (e: ApiError) {
            // The controller counts this one as finalized.
            assertEquals(400, e.status)
            assertTrue(e.userMessage("").contains("not in recording state"))
        }
    }

    @Test
    fun statusLegacyStartAndReplyStatus() = runBlocking {
        backend.stub { r ->
            when (r.call) {
                "GET /api/drafts/streaming/s-1/status" -> backend.json(200, """{"session_id":"s-1","streaming_status":"completed","content":"hi","chunks":[],"llm_node_id":101,"user_node_id":100}""")
                "POST /api/voice/" -> backend.json(202, """{"parent_id":50,"user_node_id":100,"llm_node_id":101,"task_id":"t"}""")
                "GET /api/nodes/101/llm-status" -> backend.json(200, """{"node_id":101,"status":"processing","tts_task_status":"pending","tts_streaming":true,"warnings":[]}""")
                else -> backend.json(404, "{}")
            }
        }
        val status = voice.sessionStatus("s-1")
        assertEquals(StreamingStatus.COMPLETED, status.streamingStatus)
        assertEquals(101, status.llmNodeId)
        assertEquals("no-cache", backend.server.takeRequest().getHeader("Cache-Control"))

        assertEquals(101, voice.legacyVoice("hi", null, "chat", 50, "s-1", null).llmNodeId)
        val legacy = backend.body("POST /api/voice/")!!
        assertEquals(setOf("content", "ai_usage", "parent_id", "session_id"), legacy.keys)

        val reply = voice.llmStatus(101)
        assertEquals(TaskStatus.PENDING, reply.ttsTaskStatus)
        assertTrue(reply.ttsStreaming)
    }

    @Test
    fun gleanGoesToTheSourcesRouteWithAnEmptyBody() = runBlocking {
        backend.stub { backend.json(202, """{"llm_node_id":900,"prompt_node_id":899}""") }
        assertEquals(900, voice.startGlean(7, null).llmNodeId)
        voice.startGlean(7, "people")
        voice.startGlean(7, "news")
        voice.startGlean(7, "world_risks")
        assertEquals(
            listOf(
                "POST /api/read/from-node/7",
                "POST /api/read/from-node/7",
                "POST /api/read/news/from-node/7",
                "POST /api/read/world-risks/from-node/7",
            ),
            backend.calls,
        )
        assertTrue("no model: the server's default", backend.seen.all { it.json?.isEmpty() == true })
    }

    @Test
    fun theTTSTriggerSaysWhetherTheFileIsReady() = runBlocking {
        var answer = backend.json(200, """{"message":"ready","tts_url":"/media/tts.mp3"}""")
        backend.stub { answer }
        assertEquals(TTSTriggerOutcome.Ready("/media/tts.mp3"), voice.requestTTS(101))
        answer = backend.json(202, """{"message":"started","task_id":"t","status":"pending"}""")
        assertEquals(TTSTriggerOutcome.Started, voice.requestTTS(101))
        answer = backend.json(200, """{"message":"in progress"}""")
        assertEquals(TTSTriggerOutcome.Started, voice.requestTTS(101))
        assertTrue(backend.calls.all { it == "POST /api/nodes/101/tts" })

        answer = backend.json(200, """{"node_id":101,"status":"completed","progress":100,"node":{"id":101,"audio_tts_url":"/media/t.mp3"}}""")
        assertEquals("/media/t.mp3", voice.ttsStatus(101).audioTtsUrl)
    }

    @Test
    fun aDroppedTTSStreamResumesAfterItsLastChunk() = runBlocking {
        var n = 0
        backend.stub {
            n += 1
            if (n == 1) {
                // Cut without a terminal event.
                stream("event: chunk_ready\ndata: {\"chunk_index\": 0, \"audio_url\": \"/a\"}\n\n")
            } else {
                stream("event: chunk_ready\ndata: {\"chunk_index\": 1, \"audio_url\": \"/b\"}\n\nevent: all_complete\ndata: {\"tts_url\": \"/t\"}\n\n")
            }
        }
        val messages = withTimeout(10_000) { voice.ttsStream(9, null).toList() }
        assertEquals(
            listOf("chunk_ready", "chunk_ready", "all_complete"),
            messages.mapNotNull { (it as? SseMessage.Event)?.event?.event },
        )
        assertEquals(1, messages.count { it is SseMessage.Reconnecting })
        assertEquals(listOf("/api/sse/nodes/9/tts-stream", "/api/sse/nodes/9/tts-stream"), backend.seen.map { it.path })
        assertNull(backend.seen[0].query)
        assertEquals("last_chunk=0", backend.seen[1].query)
    }

    @Test
    fun aReattachStartsAfterTheChunkItHas() = runBlocking {
        backend.stub { stream("event: all_complete\ndata: {\"tts_url\": \"/t\"}\n\n") }
        withTimeout(10_000) { voice.ttsStream(9, 3).toList() }
        assertEquals("last_chunk=3", backend.seen.single().query)
    }

    @Test
    fun discardAndTimingNeverThrow() = runBlocking {
        backend.stub { backend.json(500, """{"error":"boom"}""") }
        voice.discard("s-1")
        voice.postTiming(101, mapOf("rec_stop" to 1.0), 2.0, 3.0)
        assertEquals(listOf("DELETE /api/drafts/streaming/s-1/discard", "POST /api/voice/timing"), backend.calls)
        assertEquals("device_key=device-1", backend.seen.first().query)
        val timing = backend.body("POST /api/voice/timing")!!
        assertEquals(101, timing.int("node_id"))
        assertEquals("1.0", timing.obj("marks")?.get("rec_stop")?.jsonPrimitive?.content)
    }

    // A.247: a recording this phone let go of is told until the server has answered for good.
    @Test
    fun aReleaseIsSettledByAnAnswerNotByAFailure() = runBlocking {
        for ((status, settled) in listOf(200 to true, 409 to true, 404 to true, 401 to false, 500 to false, 503 to false)) {
            backend.stub { backend.json(status, "{}") }
            assertEquals("$status", settled, voice.release("s-1"))
        }
        assertEquals("device-1", backend.body("POST /api/drafts/streaming/s-1/release")?.string("device_key"))
        backend.close()
        assertFalse("no connection", voice.release("s-1"))
    }

    // A.247: "Continue here" says so, and a claim of a recording nobody holds does not.
    @Test
    fun aClaimTakesOverOnlyWhenAsked() = runBlocking {
        backend.stub { backend.json(200, """{"next_chunk_index":10000}""") }
        assertEquals(10_000, voice.claimSession("s-1", takeOver = false).nextChunkIndex)
        assertEquals("""{"device_key":"device-1"}""", backend.seen.last().body)
        voice.claimSession("s-1", takeOver = true)
        assertEquals("""{"device_key":"device-1","take_over":true}""", backend.seen.last().body)
    }

    // A.247: a sign of life, and what the server says about the recording.
    @Test
    fun aSignOfLifeIsAnswered() = runBlocking {
        backend.stub { backend.json(200, """{"recording":"open","again_in":60}""") }
        assertEquals(SignsOfLife.Answer(RecordingState.OPEN, null, 60_000), voice.alive("s-1", resumed = false, asleep = false))
        assertEquals("""{"device_key":"device-1"}""", backend.body("POST /api/drafts/streaming/s-1/alive").toString())
        voice.alive("s-1", resumed = true, asleep = true)
        assertEquals("""{"device_key":"device-1","resumed":true,"asleep":true}""", backend.body("POST /api/drafts/streaming/s-1/alive").toString())
        backend.stub { backend.json(200, """{"recording":"continued_elsewhere","message":"It goes on elsewhere.","again_in":null}""") }
        assertEquals(
            SignsOfLife.Answer(RecordingState.CONTINUED, "It goes on elsewhere.", null),
            voice.alive("s-1", resumed = false, asleep = false),
        )
        backend.stub { backend.json(404, "<html></html>") }
        assertNull("a server from before", voice.alive("s-1", resumed = false, asleep = false))
    }

    @Test
    fun approvalsAnnouncementAndClock() = runBlocking {
        backend.stub { r ->
            when (r.path) {
                "/api/tool-approvals" -> backend.json(200, """{"pending":[{"id":31,"node_id":77,"turn_node_id":77,"tool":"update_artifact","title":"Change your Memory","lines":[]},{"node_id":3}]}""")
                "/api/voice/approval-announcement" -> backend.json(200, """{"count":1,"url":"/clip.mp3","duration":4.5}""")
                "/api/voice/timing/clock" -> backend.json(200, """{"t":1765400000.25}""")
                else -> backend.json(404, "{}")
            }
        }
        assertEquals("an element without its id is skipped", listOf(31), voice.pendingApprovals(77).map { it.id })
        assertEquals("node=77", backend.seen.last().query)
        assertEquals(ApprovalAnnouncement(1, "/clip.mp3", 4.5), voice.approvalAnnouncement(77))
        assertEquals("node=77", backend.seen.last().query)
        assertEquals(1765400000.25, voice.timingClock(), 0.0)
    }

    @Test
    fun theRefusalClipIsAskedForByItsCode() = runBlocking {
        backend.stub { r ->
            if (r.path == "/api/voice/refusal/ai_usage_none.mp3") {
                MockResponse().setHeader("Content-Type", "audio/mpeg").setBody("ID3")
            } else {
                backend.json(503, """{"error":"The sentence is not available."}""")
            }
        }
        assertEquals("ID3", voice.refusalClip(SpokenRefusal.AI_USAGE)?.let { String(it) })
        assertNull("not made: the device says it", voice.refusalClip(SpokenRefusal.USAGE_LIMIT))
        assertEquals("audio/mpeg", backend.server.takeRequest().getHeader("Accept"))
    }

    @Test
    fun theScreensChecks() = runBlocking {
        backend.stub { r ->
            when (r.path) {
                "/api/voice/availability" -> backend.json(200, """{"allowed":false,"code":"ai_usage_none","scope":"thread"}""")
                "/api/drafts/interrupted" -> backend.json(200, """[{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}]""")
                else -> backend.json(404, "{}")
            }
        }
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), voice.availability(12)?.block)
        assertEquals("parent=12", backend.seen.last().query)
        assertEquals(listOf("old"), voice.interruptedDrafts().map { it.sessionId })
        assertEquals("this app knows those another device holds", "device_key=device-1", backend.seen.last().query)

        backend.stub { backend.json(503, """{"error":"busy"}""") }
        assertNull("no answer is not a block", voice.availability(12))
        assertFalse(voice.interruptedDrafts().isNotEmpty())
    }
}
