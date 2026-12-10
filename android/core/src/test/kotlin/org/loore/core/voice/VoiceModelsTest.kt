package org.loore.core.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.loore.core.audio.UploadOutcome
import org.loore.core.fixture
import org.loore.core.json.LooreJson
import org.loore.core.model.LLMStatus
import org.loore.core.model.TaskStatus
import org.loore.core.model.ThreadLength
import org.loore.core.net.SseEvent

/**
 * The voice turn's payloads (ports of the voice cases of `ModelDecodingTests`,
 * `SSETests`, `GleanTests`, `ThreadLengthTests`, `ResumedSessionTotalsTests`
 * and `VoiceTurnTests.testChapterTitlesMatchTheWeb`), against the shared
 * fixtures where the iPhone has one.
 */
class VoiceModelsTest {
    private fun obj(json: String) = LooreJson.parseObject(json)

    @Test
    fun llmStatusCarriesTheTTSFields() {
        val status = LLMStatus.from(obj(fixture("llm_status_completed.json")))
        assertEquals(201088, status.nodeId)
        assertEquals(TaskStatus.COMPLETED, status.status)
        assertFalse(status.ttsStreaming)
        assertNull(status.ttsTaskStatus)

        val batch = LLMStatus.from(
            obj("""{"node_id": 3, "status": "processing", "progress": 0, "stage": "batch", "tts_streaming": true, "continuation_node_id": 4, "warnings": ["w"]}"""),
        )
        assertTrue(batch.ttsStreaming)
        assertEquals(4, batch.continuationNodeId)
        val pending = LLMStatus.from(obj("""{"node_id":7,"status":"processing","tts_task_status":"pending"}"""))
        assertEquals(TaskStatus.PENDING, pending.ttsTaskStatus)
        // A mistyped flag is its default, not a failed payload.
        assertFalse(LLMStatus.from(obj("""{"node_id":7,"tts_streaming":"yes"}""")).ttsStreaming)
    }

    @Test
    fun draftsAndRecording() {
        assertTrue(InterruptedDraft.list(fixture("drafts_interrupted.json")).isEmpty())

        val status = StreamingSessionStatus.from(
            obj(
                """
                {"session_id": "abc", "draft_id": 4, "streaming_status": "finalizing", "streaming_mime_type": "audio/mp4",
                 "total_chunks": null, "completed_chunks": 1, "failed_chunks": 0,
                 "chunks": [{"chunk_index": 0, "status": "completed", "text": "hi", "error": null},
                            {"chunk_index": 2, "status": "stored", "text": null, "error": null}],
                 "content": "hi"}
                """.trimIndent(),
            ),
        )
        assertEquals(StreamingStatus.FINALIZING, status.streamingStatus)
        assertEquals("resume at max(chunk_index)+1, not the row count", 3, status.nextChunkIndex)
        assertNull(status.llmNodeId)

        val skipped = StreamingSessionStatus.from(
            obj("""{"streaming_status":"completed","content":"hi","warning":"saved","warning_code":"thread_too_long"}"""),
        )
        assertEquals(ThreadLength.CODE, skipped.warningCode)
        assertNull(StreamingSessionStatus.from(obj("""{"content":"hi","warning":"saved"}""")).warningCode)
        assertEquals(StreamingStatus("odd"), StreamingSessionStatus.from(obj("""{"streaming_status":"odd"}""")).streamingStatus)
    }

    @Test
    fun interruptedDraftsNeedTheirIds() {
        val drafts = InterruptedDraft.list(
            """[{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,
                "streaming_mime_type":"audio/mp4","created_at":"2026-12-01T10:00:00Z"}]""",
        )
        val draft = drafts.single()
        assertEquals("old", draft.sessionId)
        assertEquals(9, draft.parentId)
        assertEquals(4, draft.chunkCount)
        assertEquals("audio/mp4", draft.streamingMimeType)
        assertTrue(draft.createdAt != null)
        // All or nothing, as the iPhone's array decode: one without its session empties the list.
        assertTrue(InterruptedDraft.list("""[{"id":3,"session_id":"a"},{"id":4}]""").isEmpty())
        assertTrue(InterruptedDraft.list("{}").isEmpty())
    }

    @Test
    fun turnStartsAndReplies() {
        assertEquals("sid-1", StreamingInitResponse.from(obj("""{"session_id":"sid-1","draft_id":7,"sse_url":"/x"}""")).sessionId)
        try {
            StreamingInitResponse.from(obj("""{"draft_id":7}"""))
            fail("a session without its id does not decode")
        } catch (e: IllegalArgumentException) {
        }
        assertEquals(6, StreamingClaimResponse.from(obj("""{"next_chunk_index":6}""")).nextChunkIndex)
        assertNull(StreamingClaimResponse.from(obj("{}")).nextChunkIndex)
        val legacy = VoiceSessionResponse.from(obj("""{"llm_node_id": 101, "user_node_id": 100}"""))
        assertEquals(101, legacy.llmNodeId)
        assertEquals(100, legacy.userNodeId)

        // GleanTests: the gleaning, else the prompt node (ids may come as strings).
        val answer = GleanStartResponse.from(obj("""{"llm_node_id": 41, "task_id": "abc"}"""))
        assertEquals(41, answer.openId)
        val promptOnly = GleanStartResponse.from(obj("""{"prompt_node_id": "40"}"""))
        assertNull(promptOnly.llmNodeId)
        assertEquals(40, promptOnly.openId)
    }

    @Test
    fun ttsStatusAndStreamEvents() {
        val done = TTSStatus.from(obj("""{"node_id":101,"status":"completed","progress":100,"node":{"id":101,"audio_tts_url":"/media/t.mp3"}}"""))
        assertEquals(TaskStatus.COMPLETED, done.status)
        assertEquals("/media/t.mp3", done.audioTtsUrl)
        assertNull(TTSStatus.from(obj("""{"node_id":101,"status":"failed","progress":0}""")).audioTtsUrl)

        val chunk = TTSStreamEvent.from(
            SseEvent("chunk_ready", """{"chunk_index":3,"audio_url":"/media/x.mp3?v=1","status":"ready","duration":4.2,"section_index":1,"section_title":null}"""),
        )
        val c = (chunk as TTSStreamEvent.ChunkReady).chunk
        assertEquals(3, c.chunkIndex)
        assertEquals(4.2, c.duration!!, 0.0)
        assertEquals(1, c.sectionIndex)
        assertEquals(
            TTSStreamEvent.AllComplete(TTSStreamEvent.Complete("/media/t.mp3", null, "p")),
            TTSStreamEvent.from(SseEvent("all_complete", """{"message":"m","tts_url":"/media/t.mp3","continuation_node_id":null,"preview":"p"}""")),
        )
        assertEquals(TTSStreamEvent.Error("TTS generation failed"), TTSStreamEvent.from(SseEvent("error", """{"error":"TTS generation failed"}""")))
        assertEquals(TTSStreamEvent.Error("Voice down"), TTSStreamEvent.from(SseEvent("error", """{"message":"Voice down","error":"x"}""")))
        assertEquals(TTSStreamEvent.Close, TTSStreamEvent.from(SseEvent("close", "{}")))
        assertEquals(TTSStreamEvent.Heartbeat, TTSStreamEvent.from(SseEvent("heartbeat", """{"timestamp":1}""")))
        // A chunk without its file is not played.
        assertEquals(TTSStreamEvent.Other("chunk_ready"), TTSStreamEvent.from(SseEvent("chunk_ready", """{"chunk_index":3}""")))
    }

    @Test
    fun lastChunkTracker() {
        val tracker = LastChunkTracker()
        assertEquals(emptyList<Pair<String, String>>(), tracker.resumeQuery())
        tracker.observe(SseEvent("chunk_ready", """{"chunk_index": 2}"""))
        tracker.observe(SseEvent("chunk_ready", """{"chunk_index": 1}"""))
        tracker.observe(SseEvent("heartbeat", """{"timestamp": 1}"""))
        assertEquals(listOf("last_chunk" to "2"), tracker.resumeQuery())
    }

    @Test
    fun chapterTitlesMatchTheWeb() {
        assertEquals("Hello world", ChapterTitle.from("## Hello *world*"))
        assertNull(ChapterTitle.from("  # "))
        val long = "The river carried the ice past the bridge and on toward the sea at dusk"
        assertEquals("The river carried the ice past the bridge…", ChapterTitle.from(long))
        assertEquals("III", ChapterTitle.numeral(2))
        assertEquals("10", ChapterTitle.numeral(9))
    }

    @Test
    fun timeFormats() {
        assertEquals("0:00", AudioTimeFormat.clock(Double.NaN))
        assertEquals("1:05", AudioTimeFormat.clock(65.9))
        assertEquals("00:00", AudioTimeFormat.recording(-1.0))
        assertEquals("61:01", AudioTimeFormat.recording(3661.0))
    }

    @Test
    fun aResumedSessionCountsTheChunksAlreadyStored() {
        assertEquals(3, UploadOutcome(produced = 2, stored = 2, failed = emptyList(), prior = 1).totalForFinalize)
        assertEquals(6, UploadOutcome(produced = 3, stored = 2, failed = listOf(5), prior = 4).totalForFinalize)
    }
}
