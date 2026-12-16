package org.loore.core.markdown

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.net.LooseUrl
import org.loore.core.state.AppEnvironment
import org.loore.core.text.JsText

/** Links to a node: `/node/<digits>` relative or on Loore's hosts (port of `NodeLinks`, the web's `nodeLinks.js`). */
object NodeLinks {
    val hosts = setOf("loore.org", "www.loore.org", "staging.loore.org")
    private val nodePath = Regex("^/node/(\\d+)/?$")

    /** The node a link points at, or null. [currentOrigin] (the frontend's) counts as Loore too. */
    fun nodeId(href: String?, currentOrigin: String? = null): Int? {
        if (href.isNullOrEmpty()) return null
        val path = if (href.startsWith("/")) {
            href
        } else {
            val url = LooseUrl.parse(href)
            val scheme = url.scheme ?: return null
            if (scheme != "http" && scheme != "https") return null
            val host = url.host ?: return null
            val sameOrigin = currentOrigin?.let { LooseUrl.parse(it) }?.let { o -> o.scheme == scheme && o.host == host && o.port == url.port } ?: false
            if (host !in hosts && !sameOrigin) return null
            url.path.ifEmpty { "/" }
        }
        return nodePath.find(path)?.groupValues?.get(1)?.toIntOrNull()
    }

    /** The link's visible text is its own URL (a pasted bare URL or `[url](url)`). */
    fun isBare(plainText: String, href: String): Boolean {
        fun dropSlash(s: String) = if (s.endsWith("/")) s.dropLast(1) else s
        return dropSlash(JsText.trim(plainText)) == dropSlash(href)
    }
}

/** What a bare node link shows (`GET /api/nodes/titles`). */
sealed interface NodeTitleRecord {
    data class Title(val text: String) : NodeTitleRecord
    data object Deleted : NodeTitleRecord
    data object Inaccessible : NodeTitleRecord
    data object Untitled : NodeTitleRecord
}

/** One entry of `{titles: {"<id>": {id, title, deleted} | null}}`. */
data class NodeTitle(val id: Int, val title: String?, val deleted: Boolean) {
    companion object {
        fun titles(o: JsonObject): Map<Int, NodeTitle?> {
            val map = o.obj("titles") ?: return emptyMap()
            return map.entries.mapNotNull { (key, value) ->
                val id = key.toIntOrNull() ?: return@mapNotNull null
                val entry = value as? JsonObject
                id to entry?.let { NodeTitle(it.int("id") ?: id, it.string("title"), it.bool("deleted", false)) }
            }.toMap()
        }
    }
}

/**
 * Titles of linked nodes for the session (port of `NodeTitleStore`):
 * lookups asked in the same turn of the main thread share one request (at most
 * 50 ids each); answers are kept; a failed lookup is not, so it is asked again.
 * [scope] must dispatch (not run immediately), so one turn's asks gather first.
 * Calls are expected on one thread.
 */
class NodeTitleStore(private val scope: CoroutineScope, var fetch: (suspend (List<Int>) -> Map<Int, NodeTitle?>)? = null) {
    private val _records = MutableStateFlow<Map<Int, NodeTitleRecord>>(emptyMap())
    val records: StateFlow<Map<Int, NodeTitleRecord>> = _records.asStateFlow()

    private val inFlight = mutableSetOf<Int>()
    private val queued = mutableListOf<Int>()
    private var flushScheduled = false
    private val waiters = mutableMapOf<Int, MutableList<CompletableDeferred<NodeTitleRecord?>>>()

    fun record(id: Int): NodeTitleRecord? {
        _records.value[id]?.let { return it }
        request(id)
        return null
    }

    fun request(id: Int) {
        if (id in _records.value || id in inFlight || id in queued) return
        queued += id
        scheduleFlush()
    }

    suspend fun lookup(id: Int): NodeTitleRecord? {
        _records.value[id]?.let { return it }
        val done = CompletableDeferred<NodeTitleRecord?>()
        waiters.getOrPut(id) { mutableListOf() } += done
        request(id)
        return done.await()
    }

    fun reset() {
        _records.value = emptyMap()
        inFlight.clear()
        queued.clear()
    }

    private fun scheduleFlush() {
        if (flushScheduled) return
        flushScheduled = true
        scope.launch { flush() }
    }

    private suspend fun flush() {
        flushScheduled = false
        val ids = queued.toList()
        queued.clear()
        if (ids.isEmpty()) return
        inFlight += ids
        for (batch in ids.chunked(BATCH_SIZE)) {
            val answer = try {
                fetch?.invoke(batch) ?: throw ApiError.Transport(ApiError.TransportKind.CANCELLED, "no fetch")
            } catch (e: ApiError) {
                batch.forEach { id ->
                    inFlight -= id
                    resume(id, null)
                }
                continue
            }
            for (id in batch) {
                val entry = answer[id]
                val record = when {
                    entry == null -> NodeTitleRecord.Inaccessible
                    entry.deleted -> NodeTitleRecord.Deleted
                    !entry.title.isNullOrEmpty() -> NodeTitleRecord.Title(entry.title)
                    else -> NodeTitleRecord.Untitled
                }
                _records.update { it + (id to record) }
                inFlight -= id
                resume(id, record)
            }
        }
    }

    private fun resume(id: Int, record: NodeTitleRecord?) {
        waiters.remove(id)?.forEach { it.complete(record) }
    }

    companion object {
        const val BATCH_SIZE = 50
    }
}

/** Which markdown images load without a tap (#441; port of `MarkdownImageSource`, the web's `markdownImages.js`). */
sealed interface MarkdownImageSource {
    /** Loore's own media on a Loore host: loads by itself. */
    data class Own(val url: String) : MarkdownImageSource
    /** Anything else: a placeholder naming the host until tapped. */
    data class Remote(val url: String, val host: String) : MarkdownImageSource
    data object None : MarkdownImageSource

    companion object {
        private val mediaPath = Regex("^/media/[A-Za-z0-9_\\-./]+$")

        fun classify(source: String, environment: AppEnvironment): MarkdownImageSource {
            val trimmed = source.trim()
            if (trimmed.isEmpty()) return None
            val resolved = if (trimmed.startsWith("/") && !trimmed.startsWith("//")) environment.url(trimmed) else trimmed
            val url = LooseUrl.parse(resolved)
            val scheme = url.scheme ?: return None
            if (scheme != "http" && scheme != "https") return None
            val host = url.host?.takeIf { it.isNotEmpty() } ?: return None
            if (host in environment.ownHosts && isOwnMediaPath(url.path)) return Own(resolved)
            return Remote(resolved, host + (url.port?.let { ":$it" } ?: ""))
        }

        private fun isOwnMediaPath(path: String): Boolean {
            if (!mediaPath.matches(path)) return false
            return path.split('/').none { it == "." || it == ".." }
        }
    }
}

/**
 * Repairs the clipper's linked images (port of `MarkdownLinkedImages`, the
 * web's `markdownLinkedImages.js`): `[` blank line `![alt](src)` blank line
 * `](href)` becomes `[![alt](src)](href)`, so it renders as a linked image
 * instead of stray brackets. Fenced code is left as it is.
 */
object MarkdownLinkedImages {
    // ICU's `\s` (Unicode white space), spelled out: Android's regex engine has no `(?U)`.
    private const val SPACE = "\\t\\n\\u000B\\f\\r \\u0085\\u00A0\\u1680\\u2000-\\u200A\\u2028\\u2029\\u202F\\u205F\\u3000"
    private const val SPACE_NO_NL = "\\t\\u000B\\f\\r \\u0085\\u00A0\\u1680\\u2000-\\u200A\\u2028\\u2029\\u202F\\u205F\\u3000"

    // The alt excludes "[" so a run of "[![" cannot make the scan quadratic.
    private val imageLink = Regex(
        "\\[([$SPACE]*)(!\\[[^\\[\\]\\n]*\\]\\([^()$SPACE]+(?:[ \\t]+\"[^\"\\n]*\")?\\))([$SPACE]*)\\]\\(([^()$SPACE]+)\\)",
    )
    private val blankLine = Regex("\\n[$SPACE_NO_NL]*\\n")
    private val trigger = Regex("\\[[$SPACE]*!\\[")

    fun normalize(text: String): String {
        if (!text.contains("](") || !trigger.containsMatchIn(text)) return text
        val out = StringBuilder()
        var segStart = 0
        var fence: Pair<Char, Int>? = null
        var pos = 0
        while (pos < text.length) {
            val nl = text.indexOf('\n', pos)
            val end = if (nl < 0) text.length else nl + 1
            val line = text.substring(pos, end)
            val open = fence
            if (open != null) {
                val f = fenceRun(line, closing = true)
                if (f != null && f.first == open.first && f.second >= open.second) {
                    out.append(text, segStart, end)
                    segStart = end
                    fence = null
                }
            } else {
                val f = fenceRun(line, closing = false)
                if (f != null) {
                    out.append(repair(text.substring(segStart, pos)))
                    segStart = pos
                    fence = f
                }
            }
            pos = end
        }
        val rest = text.substring(segStart)
        out.append(if (fence == null) repair(rest) else rest)
        return out.toString()
    }

    private fun fenceRun(line: String, closing: Boolean): Pair<Char, Int>? {
        var i = 0
        while (i < 4 && i < line.length && line[i] == ' ') i++
        if (i > 3 || i >= line.length) return null
        val first = line[i]
        if (first != '`' && first != '~') return null
        var run = 0
        while (i + run < line.length && line[i + run] == first) run++
        if (run < 3) return null
        if (closing && !line.substring(i + run).all { it == ' ' || it == '\t' || it == '\n' || it == '\r' }) return null
        return first to run
    }

    private fun repair(segment: String): String {
        val out = StringBuilder()
        var last = 0
        for (m in imageLink.findAll(segment)) {
            val before = m.groupValues[1]
            val after = m.groupValues[3]
            if (!blankLine.containsMatchIn(before) && !blankLine.containsMatchIn(after)) continue
            out.append(segment, last, m.range.first)
            out.append("[").append(m.groupValues[2]).append("](").append(m.groupValues[4]).append(")")
            last = m.range.last + 1
        }
        return out.append(segment.substring(last)).toString()
    }
}
