package org.loore.core.net

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.channels.ProducerScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.model.TaskStatus
import java.io.IOException
import java.util.concurrent.TimeUnit

/** One server-sent event. */
data class SseEvent(val event: String, val data: String, val id: String? = null) {
    val json: JsonObject? get() = runCatching { LooreJson.parseObject(data) }.getOrNull()
}

/**
 * The `text/event-stream` field parser (port of `SSEParser`): `event`,
 * `data` (joined with newlines), `id`; comments and other fields ignored; an
 * event without data is not dispatched.
 */
class SseParser {
    private var eventName = ""
    private val dataLines = mutableListOf<String>()
    private var lastId: String? = null
    private var hasField = false

    /** Feeds one line (without its line ending); returns an event at a blank line. */
    fun feed(rawLine: String): SseEvent? {
        val line = rawLine.removeSuffix("\r")
        if (line.isEmpty()) return dispatch()
        if (line.startsWith(":")) return null
        val colon = line.indexOf(':')
        val field = if (colon >= 0) line.substring(0, colon) else line
        var value = if (colon >= 0) line.substring(colon + 1) else ""
        if (value.startsWith(" ")) value = value.substring(1)
        when (field) {
            "event" -> {
                eventName = value
                hasField = true
            }
            "data" -> {
                dataLines += value
                hasField = true
            }
            "id" -> lastId = value
        }
        return null
    }

    /** The end of the stream: an event still open is dispatched. */
    fun finish(): SseEvent? = dispatch()

    private fun dispatch(): SseEvent? {
        val event = if (hasField && dataLines.isNotEmpty()) {
            SseEvent(eventName.ifEmpty { "message" }, dataLines.joinToString("\n"), lastId)
        } else {
            null
        }
        eventName = ""
        dataLines.clear()
        hasField = false
        return event
    }
}

/** Splits bytes into lines at `\n`, `\r\n` or `\r`, decoding each line as UTF-8 (port of `SSELineSplitter`). */
class SseLineSplitter {
    private val buffer = java.io.ByteArrayOutputStream()
    private var lastWasCR = false

    fun append(byte: Byte): String? {
        if (byte == '\n'.code.toByte()) {
            if (lastWasCR) {
                lastWasCR = false
                return null
            }
            return flush()
        }
        if (byte == '\r'.code.toByte()) {
            lastWasCR = true
            return flush()
        }
        lastWasCR = false
        buffer.write(byte.toInt())
        return null
    }

    fun flushRemainder(): String? = if (buffer.size() == 0) null else flush()

    private fun flush(): String {
        val line = buffer.toString(Charsets.UTF_8)
        buffer.reset()
        return line
    }
}

sealed interface SseMessage {
    data class Event(val event: SseEvent) : SseMessage
    /** The server answered with something other than a stream (a JSON answer): the stream ends. */
    data class Response(val status: Int, val body: String) : SseMessage
    data class Reconnecting(val attempt: Int) : SseMessage
}

/**
 * Server-sent events over the app's client (port of `SSEClient`): one GET
 * with `Accept: text/event-stream`, reconnecting after a dropped stream
 * (3 s apart, at most 5 times in a row without an event); a terminal event
 * ends it; an HTTP error ends it with that error; a stream silent for
 * [Options.stallTimeoutMs] counts as dropped. Collecting it opens it;
 * cancelling the collector closes the connection.
 */
class SseClient(private val api: ApiClient) {
    data class Options(
        val stallTimeoutMs: Long = 45_000,
        val reconnectDelayMs: Long = 3_000,
        val maxReconnects: Int = 5,
        val terminalEvents: Set<String> = setOf("done", "all_complete", "error", "close"),
    )

    private sealed interface End {
        data object Terminal : End
        data object JsonAnswer : End
        data class Dropped(val error: Throwable?, val sawEvent: Boolean) : End
    }

    fun subscribe(
        path: String,
        query: List<Pair<String, String>> = emptyList(),
        options: Options = Options(),
        resumeQuery: (() -> List<Pair<String, String>>)? = null,
    ): Flow<SseMessage> = channelFlow {
        var failures = 0
        var attempt = 0
        var isReconnect = false
        while (currentCoroutineContext().isActive) {
            var items = query
            if (isReconnect) {
                val extra = resumeQuery?.invoke().orEmpty()
                val names = extra.map { it.first }.toSet()
                items = items.filterNot { it.first in names } + extra
            }
            val end = connect(ApiRequest("GET", path, items, accept = "text/event-stream",
                extraHeaders = mapOf("Cache-Control" to "no-cache")), options)
            when (end) {
                End.Terminal, End.JsonAnswer -> return@channelFlow
                is End.Dropped -> {
                    if (end.sawEvent) failures = 0
                    val error = end.error
                    if (error is ApiError && error.status != null) throw error
                    failures += 1
                    attempt += 1
                    if (failures > options.maxReconnects) {
                        throw error ?: ApiError.Transport(ApiError.TransportKind.OFFLINE, "Stream lost")
                    }
                    send(SseMessage.Reconnecting(attempt))
                    delay(options.reconnectDelayMs)
                    isReconnect = true
                }
            }
        }
    }

    private suspend fun ProducerScope<SseMessage>.connect(request: ApiRequest, options: Options): End {
        val client = api.http.newBuilder()
            .readTimeout(options.stallTimeoutMs, TimeUnit.MILLISECONDS)
            .callTimeout(0, TimeUnit.MILLISECONDS)
            .build()
        val call = client.newCall(api.buildRequest(request))
        var sawEvent = false
        // The read below blocks a thread: cancelling the collector closes the call, which ends it.
        val closer = launch {
            try {
                awaitCancellation()
            } finally {
                call.cancel()
            }
        }
        try {
            return withContext(Dispatchers.IO) {
                call.execute().use { response ->
                    val contentType = response.header("Content-Type")?.lowercase() ?: ""
                    if (!response.isSuccessful) {
                        return@withContext End.Dropped(ApiError.from(response.code, contentType, response.body.string()), false)
                    }
                    if (!contentType.contains("text/event-stream")) {
                        send(SseMessage.Response(response.code, response.body.string()))
                        return@withContext End.JsonAnswer
                    }
                    val source = response.body.source()
                    val splitter = SseLineSplitter()
                    val parser = SseParser()
                    while (!source.exhausted()) {
                        val line = splitter.append(source.readByte()) ?: continue
                        val event = parser.feed(line) ?: continue
                        sawEvent = true
                        send(SseMessage.Event(event))
                        if (event.event in options.terminalEvents) return@withContext End.Terminal
                    }
                    splitter.flushRemainder()?.let { line ->
                        parser.feed(line)?.let { event ->
                            send(SseMessage.Event(event))
                            if (event.event in options.terminalEvents) return@withContext End.Terminal
                        }
                    }
                    parser.finish()?.let { event ->
                        send(SseMessage.Event(event))
                        if (event.event in options.terminalEvents) return@withContext End.Terminal
                    }
                    End.Dropped(null, sawEvent)
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: IOException) {
            if (!currentCoroutineContext().isActive) throw CancellationException("closed")
            return End.Dropped(ApiError.fromTransport(e), sawEvent)
        } finally {
            closer.cancel()
        }
    }
}

/** An event of `GET /api/sse/nodes/<id>/llm-stream` (port of `LLMStreamEvent`). */
sealed interface LLMStreamEvent {
    data class Snapshot(val text: String) : LLMStreamEvent
    data class Delta(val text: String) : LLMStreamEvent
    data class Done(val status: TaskStatus?, val continuationNodeId: Int?, val error: String?) : LLMStreamEvent
    data class Error(val message: String) : LLMStreamEvent
    data object Heartbeat : LLMStreamEvent
    data object Close : LLMStreamEvent
    data class Other(val name: String) : LLMStreamEvent

    companion object {
        fun from(event: SseEvent): LLMStreamEvent {
            val o = event.json
            return when (event.event) {
                "snapshot" -> Snapshot(o?.string("text") ?: "")
                "delta" -> Delta(o?.string("text") ?: "")
                "done" -> Done(o?.string("status")?.let(::TaskStatus), o?.int("continuation_node_id"), o?.string("error"))
                "error" -> Error(o?.string("error") ?: o?.string("message") ?: "Stream error")
                "heartbeat" -> Heartbeat
                "close" -> Close
                else -> Other(event.event)
            }
        }
    }
}
