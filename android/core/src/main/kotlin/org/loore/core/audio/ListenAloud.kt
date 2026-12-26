package org.loore.core.audio

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.double
import org.loore.core.json.int
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiRequest
import org.loore.core.net.SseClient
import org.loore.core.net.SseMessage
import org.loore.core.voice.TTSStreamEvent

/** What a speaker icon plays: a node, a profile, or a saved reference (web `SpeakerIcon`). */
sealed interface ListenTarget {
    val id: Int

    data class Node(override val id: Int) : ListenTarget
    data class Profile(override val id: Int) : ListenTarget
    data class Item(override val id: Int) : ListenTarget

    val source: ChunkQueue.Source
        get() = when (this) {
            is Node -> ChunkQueue.Source.Node(id)
            is Profile -> ChunkQueue.Source.Profile(id)
            is Item -> ChunkQueue.Source.Item(id)
        }

    /** The web's per-entity base. */
    val base: String
        get() = when (this) {
            is Node -> "/api/nodes/$id"
            is Item -> "/api/external/items/$id"
            is Profile -> "/api/profile/$id"
        }

    val ttsStream: String
        get() = when (this) {
            is Node -> "/api/sse/nodes/$id/tts-stream"
            is Profile -> "/api/sse/profiles/$id/tts-stream"
            is Item -> "/api/sse/items/$id/tts-stream"
        }

    /** "Node 12" / "Reference 12" / "Profile 12" when the content has no heading. */
    val fallbackTitle: String
        get() = when (this) {
            is Node -> "Node $id"
            is Item -> "Reference $id"
            is Profile -> "Profile $id"
        }

    companion object {
        /** Web `extractMarkdownHeader`: the first line starting with `#`, without the hashes. */
        fun title(content: String?): String? {
            for (line in (content ?: "").split('\n')) {
                val trimmed = line.trim()
                if (trimmed.startsWith("#")) return trimmed.replace(Regex("^#+\\s*"), "").trim()
            }
            return null
        }
    }
}

/** `GET {base}/audio`. */
data class AudioUrls(val originalUrl: String?, val ttsUrl: String?, val hasAudioChunks: Boolean) {
    companion object {
        fun from(o: JsonObject) = AudioUrls(o.string("original_url"), o.string("tts_url"), o.bool("has_audio_chunks") ?: false)
    }
}

/**
 * Listen-aloud outside Voice (port of the iPhone's `ListenAloud`, design
 * §3.20): the original recording first (a chunked recording as a queue),
 * else the spoken file with its chapters; nothing yet and Voice mode on →
 * `POST {base}/tts`, then the chunks play as they stream in. A WebM
 * recording plays from the server's MP3. Failures: nothing arrived → the
 * error sound and a toast at once; part arrived → after that audio.
 * Main-thread confined.
 */
class ListenAloud(
    private val api: () -> ApiClient,
    private val sse: () -> SseClient,
    private val queue: ChunkQueue,
    private val scope: CoroutineScope,
    private val voiceModeEnabled: () -> Boolean,
    private val toast: (String, Double) -> Unit,
    private val playError: () -> Unit,
    /** A file of the WebM recording's MP3 (`audio-download?format=mp3`), as a playable URL. */
    private val convertedRecording: suspend (nodeId: Int) -> String,
    /** The approval announcement at the end of a reply's spoken audio (2026-11-12). */
    private val appendAnnouncement: suspend (nodeId: Int) -> Unit = {},
) {
    companion object {
        const val NOTHING_ARRIVED_MESSAGE = "Loore couldn't read this aloud. Tap the speaker to try again."
        const val PARTIAL_MESSAGE = "Loore couldn't read the rest aloud. Tap the speaker to try again from the start."

        /**
         * The server's refusal of new speech while the account's Default AI usage is None
         * (`SPEECH_REFUSED_ACCOUNT_MESSAGE`, web `ACCOUNT_SPEECH_REFUSED_TEXT`, the iPhone's
         * `ListenFailure.accountRefusedMessage`).
         */
        const val ACCOUNT_REFUSED_MESSAGE = "Your Default AI usage is set to None, so no speech can be generated. " +
            "You can change it in Account settings."

        /**
         * The refusal for an entry, a reply or a profile version whose own AI usage is None
         * (`SPEECH_REFUSED_MESSAGE`, web `ROW_SPEECH_REFUSED_TEXT`).
         */
        const val ROW_REFUSED_MESSAGE = "AI usage is set to none here, so no speech can be generated."

        /**
         * Why new speech for [target] is refused before it is asked for (the server's
         * `speech_allowed`), or null: the entry's, reply's or profile version's own AI usage
         * is None (a saved reference has none of its own), or the account's Default AI usage
         * is. Unknown values (null) are left to the server. Peter, 2026-12-14: "account ai
         * usage None means no AI requests go out. Already created AI content should be able
         * to be viewed / heard".
         */
        fun newSpeechRefusal(target: ListenTarget, aiUsage: org.loore.core.model.AIUsage?, accountAIUsage: org.loore.core.model.AIUsage?): String? {
            // A saved reference has no AI usage of its own: only the account's decides.
            if (target !is ListenTarget.Item && aiUsage != null && !aiUsage.allowsAI) return ROW_REFUSED_MESSAGE
            if (accountAIUsage != null && !accountAIUsage.allowsAI) return ACCOUNT_REFUSED_MESSAGE
            return null
        }

        /** The server's words of a 403 to `POST …/tts` (a refusal the app could not foresee), or null. */
        fun refusalWords(error: Throwable): String? {
            val e = error as? ApiError.Server ?: return null
            if (e.statusCode != 403) return null
            return e.serverMessage?.takeIf { it.isNotEmpty() }
        }

        /** The toast when the server's MP3 of a WebM recording could not be fetched: the server's words for a coded refusal. */
        fun convertedRecordingMessage(error: Throwable): String {
            val e = error as? ApiError
            val words = e?.serverMessage
            return if (e?.code != null && words != null) words else ChunkQueue.WEBM_MESSAGE
        }
    }

    private data class CacheKey(val target: ListenTarget, val content: String)
    private data class CacheEntry(val urls: List<String>, val durations: List<Double?>, val chapters: List<QueueChapter>, val tts: Boolean = false)

    private val cache = mutableMapOf<CacheKey, CacheEntry>()
    private var task: Job? = null
    private var pendingFailure: ChunkQueue.Source? = null

    private val _loading = MutableStateFlow<ChunkQueue.Source?>(null)

    /** The target whose audio is being fetched (the speaker's spinner). */
    val loading: StateFlow<ChunkQueue.Source?> = _loading.asStateFlow()

    fun isLoading(target: ListenTarget): Boolean = _loading.value == target.source

    fun isPlaying(target: ListenTarget): Boolean = queue.source == target.source && queue.isPlaying

    /**
     * Speaker-icon tap (web `SpeakerIcon.handleClick`). [refusal]: why no new
     * speech may be made for it ([newSpeechRefusal]); then only what is stored
     * plays, and the sentence is shown where nothing is.
     */
    fun listen(target: ListenTarget, content: String?, refusal: String? = null, onTtsGenerated: (() -> Unit)? = null) {
        if (_loading.value != null) return
        val title = ListenTarget.title(content) ?: target.fallbackTitle
        val key = CacheKey(target, content ?: "")
        cache[key]?.let { cached ->
            queue.load(cached.urls, cached.durations, title, target.source, cached.chapters)
            announceWaitingChanges(target, cached.tts)
            return
        }
        _loading.value = target.source
        pendingFailure = null
        task?.cancel()
        task = scope.launch {
            try {
                run(target, title, key, refusal, onTtsGenerated)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Nothing played; the speaker can be tapped again.
            } finally {
                if (_loading.value == target.source && !queue.generatingTTS) _loading.value = null
            }
        }
    }

    /** Nothing that has not begun to play yet begins any more (a live call starts). */
    fun stopLoading() {
        if (_loading.value == null) return
        task?.cancel()
        _loading.value = null
    }

    private suspend fun run(target: ListenTarget, title: String, key: CacheKey, refusal: String?, onTtsGenerated: (() -> Unit)?) {
        val urls = runCatching { api().get("${target.base}/audio", read = AudioUrls::from) }.getOrNull()
        if (target is ListenTarget.Node && (urls?.hasAudioChunks == true || (urls?.originalUrl == null && urls?.ttsUrl == null))) {
            val chunks = runCatching {
                api().get("${target.base}/audio-chunks") { o -> o.objects("chunks").mapNotNull { c -> c.string("url")?.let { it to (c.double("duration") ?: 0.0) } } }
            }.getOrNull().orEmpty()
            if (chunks.isNotEmpty()) {
                if (chunks.any { ChunkQueue.isWebM(it.first) }) {
                    playConverted(target, title, key)
                    return
                }
                val entry = CacheEntry(chunks.map { it.first }, chunks.map { it.second }, emptyList())
                cache[key] = entry
                queue.load(entry.urls, entry.durations, title, target.source)
                return
            }
        }
        val original = urls?.originalUrl
        if (original != null && ChunkQueue.isWebM(original)) {
            playConverted(target, title, key)
            return
        }
        val path = original ?: urls?.ttsUrl
        if (path != null) {
            // Chapters only for spoken audio (a recording has no sections, #145).
            val spoken = original == null
            val chapters = if (spoken) chapters(target, singleFile = true) else emptyList()
            val entry = CacheEntry(listOf(path), listOf(null), chapters, tts = spoken)
            cache[key] = entry
            queue.load(listOf(path), title = title, source = target.source, chapters = chapters)
            announceWaitingChanges(target, spoken)
            return
        }
        // Nothing exists: only Voice-mode users may have it spoken.
        if (!voiceModeEnabled()) return
        // No new speech here (the stored speech is gone, or only part of a run was
        // made): nothing is sent, and the server's reason is said (web `SpeakerIcon`).
        if (refusal != null) {
            toast(refusal, 6.0)
            return
        }
        try {
            api().send(ApiRequest("POST", "${target.base}/tts"))
        } catch (e: ApiError) {
            // A refusal the app could not foresee (another person's account set to
            // None, a setting changed elsewhere): the server's words.
            refusalWords(e)?.let { toast(it, 6.0) }
            return
        }
        streamGenerated(target, title, key, onTtsGenerated)
    }

    private suspend fun streamGenerated(target: ListenTarget, title: String, key: CacheKey, onTtsGenerated: (() -> Unit)?) {
        val received = mutableSetOf<Int>()
        var first = true
        var lastSection: Int? = null
        queue.generatingTTS = true
        try {
            sse().subscribe(target.ttsStream).collect { message ->
                val event = (message as? SseMessage.Event)?.event ?: return@collect
                when (val e = TTSStreamEvent.from(event)) {
                    is TTSStreamEvent.ChunkReady -> {
                        val chunk = e.chunk
                        if (!received.add(chunk.chunkIndex)) return@collect
                        if (first) {
                            first = false
                            _loading.value = null
                            lastSection = chunk.sectionIndex
                            queue.load(listOf(chunk.audioUrl), listOf(chunk.duration), title, target.source)
                            queue.generatingTTS = true
                            scope.launch { queue.setChapters(chapters(target, singleFile = false)) }
                        } else if (queue.source == target.source) {
                            queue.append(chunk.audioUrl, chunk.duration)
                            val section = chunk.sectionIndex
                            if (section != null && section != lastSection) {
                                lastSection = section
                                scope.launch { queue.setChapters(chapters(target, singleFile = false)) }
                            }
                        }
                    }
                    is TTSStreamEvent.AllComplete -> {
                        // One fetch serves the playing chunks and the cached single file.
                        val streamed = chapters(target, singleFile = false)
                        if (queue.source == target.source) {
                            if (target is ListenTarget.Node) appendAnnouncement(target.id)
                            queue.generatingTTS = false
                            queue.setChapters(streamed)
                        }
                        e.complete.ttsUrl?.let { url ->
                            cache[key] = CacheEntry(listOf(url), listOf(null), streamed.map { it.copy(chunkIndex = null) }, tts = true)
                        }
                        onTtsGenerated?.invoke()
                        throw StreamDone
                    }
                    is TTSStreamEvent.Error -> {
                        reportFailure(target, anythingArrived = !first)
                        throw StreamDone
                    }
                    else -> Unit
                }
            }
        } catch (_: StreamDone) {
            // Ended by its terminal event.
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            reportFailure(target, anythingArrived = !first)
        } finally {
            if (queue.source == target.source || first) queue.generatingTTS = false
            _loading.value = null
        }
    }

    private object StreamDone : Exception() {
        private fun readResolve(): Any = StreamDone
    }

    /** Nothing arrived → the error sound and a toast now; part arrived → after that audio (`finishedQueue`). */
    private fun reportFailure(target: ListenTarget, anythingArrived: Boolean) {
        if (anythingArrived) {
            if (queue.source == target.source) pendingFailure = target.source
        } else {
            announceFailure(NOTHING_ARRIVED_MESSAGE)
        }
    }

    private fun announceFailure(message: String) {
        playError()
        toast(message, 6.0)
    }

    /** The queue ended: true when it announced a failed read-aloud. */
    fun finishedQueue(): Boolean {
        val pending = pendingFailure
        pendingFailure = null
        if (pending == null || pending != queue.source) return false
        announceFailure(PARTIAL_MESSAGE)
        return true
    }

    private suspend fun playConverted(target: ListenTarget, title: String, key: CacheKey) {
        if (target !is ListenTarget.Node) return
        try {
            val url = convertedRecording(target.id)
            val entry = CacheEntry(listOf(url), listOf(null), emptyList())
            cache[key] = entry
            queue.load(entry.urls, title = title, source = target.source)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            toast(convertedRecordingMessage(e), 6.0)
        }
    }

    /** `GET …/tts-chapters` (empty unless more than one section). */
    private suspend fun chapters(target: ListenTarget, singleFile: Boolean): List<QueueChapter> = runCatching {
        api().get("${target.base}/tts-chapters") { o ->
            o.objects("chapters").mapNotNull { c ->
                val title = c.string("title") ?: return@mapNotNull null
                QueueChapter(title, if (singleFile) null else c.int("chunk_index"), c.double("start_time") ?: 0.0)
            }
        }
    }.getOrDefault(emptyList())

    private fun announceWaitingChanges(target: ListenTarget, spoken: Boolean) {
        if (!spoken || target !is ListenTarget.Node) return
        scope.launch { appendAnnouncement(target.id) }
    }

    /** Sign-out: nothing of the old sign-in is replayed. */
    fun reset() {
        task?.cancel()
        cache.clear()
        pendingFailure = null
        _loading.value = null
    }

}
