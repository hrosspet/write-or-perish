package org.loore.core.net

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.model.TaskStatus

/** Port of `SSEParserTests`. */
class SseParserTest {
    private fun parse(text: String): List<SseEvent> {
        val splitter = SseLineSplitter()
        val parser = SseParser()
        val events = mutableListOf<SseEvent>()
        for (byte in text.toByteArray(Charsets.UTF_8)) {
            val line = splitter.append(byte) ?: continue
            parser.feed(line)?.let { events += it }
        }
        splitter.flushRemainder()?.let { line -> parser.feed(line)?.let { events += it } }
        parser.finish()?.let { events += it }
        return events
    }

    @Test
    fun backendWireFormat() {
        val events = parse(
            "event: chunk_ready\ndata: {\"chunk_index\": 0, \"audio_url\": \"/media/a.mp3\"}\n\nevent: heartbeat\ndata: {\"timestamp\": 1.5}\n\n",
        )
        assertEquals(2, events.size)
        assertEquals("chunk_ready", events[0].event)
        assertEquals(0, events[0].json?.int("chunk_index"))
        assertEquals("heartbeat", events[1].event)
    }

    @Test
    fun multiLineDataCommentsAndDefaults() {
        assertEquals(
            listOf(SseEvent("message", "line one\nline two"), SseEvent("message", "no-space", "7")),
            parse(": comment\ndata: line one\ndata: line two\n\nid: 7\ndata:no-space\n\n"),
        )
    }

    @Test
    fun crlfAndCrLineEndings() {
        assertEquals(listOf("delta", "done"), parse("event: delta\r\ndata: {\"text\":\"a\"}\r\n\r\nevent: done\rdata: {}\r\r").map { it.event })
    }

    @Test
    fun eventWithoutDataIsNotDispatched() {
        assertEquals(emptyList<SseEvent>(), parse("event: ping\n\n"))
    }

    @Test
    fun trailingEventWithoutBlankLineIsFlushed() {
        assertEquals(listOf("done"), parse("event: done\ndata: {}").map { it.event })
    }

    @Test
    fun fieldResetBetweenEvents() {
        assertEquals(listOf("snapshot", "message"), parse("event: snapshot\ndata: {\"text\":\"x\"}\n\ndata: plain\n\n").map { it.event })
    }

    @Test
    fun utf8SplitAcrossBytes() {
        assertEquals("čeština – ok", parse("event: delta\ndata: {\"text\":\"čeština – ok\"}\n\n").first().json?.string("text"))
    }

    @Test
    fun typedPayloads() {
        assertEquals(LLMStreamEvent.Delta("ab"), LLMStreamEvent.from(SseEvent("delta", """{"text":"ab"}""")))
        assertEquals(LLMStreamEvent.Snapshot("all"), LLMStreamEvent.from(SseEvent("snapshot", """{"text":"all"}""")))
        assertEquals(
            LLMStreamEvent.Done(TaskStatus.COMPLETED, 42, null),
            LLMStreamEvent.from(SseEvent("done", """{"status":"completed","continuation_node_id":42,"error":null}""")),
        )
        assertEquals(LLMStreamEvent.Error("Node not found"), LLMStreamEvent.from(SseEvent("error", """{"error":"Node not found"}""")))
    }
}

/** Port of `SSEClientTests` (stream, JSON answer, HTTP error). */
class SseClientTest {
    private val backend = TestBackend()

    @After
    fun close() = backend.close()

    @Test
    fun theStreamEndsAfterItsTerminalEvent() = runBlocking {
        backend.enqueue(
            MockResponse().setHeader("Content-Type", "text/event-stream").setChunkedBody(
                "event: snapshot\ndata: {\"text\":\"Hel\"}\n\nevent: delta\ndata: {\"text\":\"lo\"}\n\nevent: done\ndata: {\"status\":\"completed\"}\n\n",
                7,
            ),
        )
        val messages = withTimeout(10_000) { SseClient(backend.client).subscribe(ApiPath.sseLLMStream(5)).toList() }
        assertEquals(listOf("snapshot", "delta", "done"), messages.mapNotNull { (it as? SseMessage.Event)?.event?.event })
        val request = backend.take()
        assertEquals("text/event-stream", request.getHeader("Accept"))
        assertEquals("/api/sse/nodes/5/llm-stream", request.path)
        assertEquals(1, backend.server.requestCount)
    }

    @Test
    fun aJSONAnswerInsteadOfAStreamEndsIt() = runBlocking {
        backend.enqueue(backend.json(200, """{"status":"completed","tts_url":"/media/t.mp3"}"""))
        val messages = withTimeout(10_000) { SseClient(backend.client).subscribe("/api/sse/nodes/9/tts-stream").toList() }
        val answer = messages.single() as SseMessage.Response
        assertEquals(200, answer.status)
        assertTrue(answer.body.contains("/media/t.mp3"))
    }

    @Test
    fun anHTTPErrorEndsWithoutRetry() = runBlocking {
        backend.enqueue(backend.json(400, """{"error":"TTS not in progress for this node"}"""))
        try {
            withTimeout(10_000) { SseClient(backend.client).subscribe("/api/sse/nodes/9/tts-stream").toList() }
            fail()
        } catch (e: ApiError) {
            assertEquals(400, e.status)
        }
        assertEquals(1, backend.server.requestCount)
    }

    @Test
    fun aDroppedStreamReconnectsWithTheResumeQuery() = runBlocking {
        backend.enqueue(
            MockResponse().setHeader("Content-Type", "text/event-stream").setBody("event: chunk_ready\ndata: {\"chunk_index\":2}\n\n"),
        )
        backend.enqueue(
            MockResponse().setHeader("Content-Type", "text/event-stream").setBody("event: all_complete\ndata: {}\n\n"),
        )
        val messages = withTimeout(10_000) {
            SseClient(backend.client).subscribe(
                "/api/sse/drafts/s/transcription-stream",
                options = SseClient.Options(reconnectDelayMs = 10),
                resumeQuery = { listOf("last_chunk" to "2") },
            ).toList()
        }
        assertEquals(SseMessage.Reconnecting(1), messages[1])
        assertEquals("/api/sse/drafts/s/transcription-stream", backend.take().path)
        assertEquals("/api/sse/drafts/s/transcription-stream?last_chunk=2", backend.take().path)
    }
}

/** Port of `PollerTests`. */
class PollerTest {
    private class Script(private val items: MutableList<() -> TaskStatus>) {
        var calls = 0
        fun next(): TaskStatus {
            calls += 1
            val item = if (items.size > 1) items.removeAt(0) else items[0]
            return item()
        }
    }

    private val offline: () -> TaskStatus = { throw ApiError.Transport(ApiError.TransportKind.OFFLINE, "timed out") }

    private fun status(s: TaskStatus): () -> TaskStatus = { s }

    @Test
    fun stopsAtTerminalStatus() = runBlocking {
        val script = Script(mutableListOf(status(TaskStatus.PENDING), status(TaskStatus.PROCESSING), status(TaskStatus.COMPLETED)))
        val seen = mutableListOf<TaskStatus>()
        val outcome = Poller.runStatus(Poller.Options(intervalMs = 10), { it }, { script.next() }, { seen += it })
        assertEquals(Poller.Outcome.Finished(TaskStatus.COMPLETED), outcome)
        assertEquals(listOf(TaskStatus.PENDING, TaskStatus.PROCESSING, TaskStatus.COMPLETED), seen)
        assertEquals(3, script.calls)
    }

    @Test
    fun failedAndCancelledAreTerminal() = runBlocking {
        for (terminal in listOf(TaskStatus.FAILED, TaskStatus.CANCELLED)) {
            val outcome = Poller.runStatus(Poller.Options(intervalMs = 10), { it }, { terminal })
            assertTrue("$terminal", outcome is Poller.Outcome.Finished)
        }
    }

    @Test
    fun errorsDoNotStopPollingByDefault() = runBlocking {
        val script = Script(mutableListOf(offline, offline, status(TaskStatus.COMPLETED)))
        var errors = 0
        val outcome = Poller.run(Poller.Options(intervalMs = 10), fetch = { script.next() }, isTerminal = { it.isTerminal },
            onError = { errors += 1 })
        assertTrue(outcome is Poller.Outcome.Finished)
        assertEquals(2, errors)
    }

    @Test
    fun maxConsecutiveErrors() = runBlocking {
        val script = Script(mutableListOf(offline))
        val outcome = Poller.run(Poller.Options(intervalMs = 10, maxConsecutiveErrors = 3), fetch = { script.next() },
            isTerminal = { it.isTerminal })
        assertTrue(outcome is Poller.Outcome.Failed)
        assertEquals(3, script.calls)
    }

    @Test
    fun timesOut() = runBlocking {
        val outcome = Poller.runStatus(Poller.Options(intervalMs = 20, maxDurationMs = 100), { it }, { TaskStatus.PROCESSING })
        assertEquals(Poller.Outcome.TimedOut(TaskStatus.PROCESSING), outcome)
    }

    @Test
    fun aWakeSkipsTheWait() = runBlocking {
        val wake = MutableSharedFlow<Unit>()
        val script = Script(mutableListOf(status(TaskStatus.PROCESSING), status(TaskStatus.COMPLETED)))
        val start = System.currentTimeMillis()
        val poll = async(Dispatchers.Default) {
            Poller.run(Poller.Options(intervalMs = 30_000), wake = wake, fetch = { script.next() }, isTerminal = { it.isTerminal })
        }
        delay(200)
        wake.emit(Unit)
        assertTrue(poll.await() is Poller.Outcome.Finished)
        assertTrue(System.currentTimeMillis() - start < 5_000)
    }

    @Test
    fun cancellingTheCallerStopsThePoll() = runBlocking {
        var calls = 0
        val job = CoroutineScope(Dispatchers.Default).launch {
            Poller.runStatus(Poller.Options(intervalMs = 30_000), { it }, {
                calls += 1
                TaskStatus.PROCESSING
            })
        }
        delay(100)
        job.cancelAndJoin()
        assertEquals(1, calls)
    }
}
