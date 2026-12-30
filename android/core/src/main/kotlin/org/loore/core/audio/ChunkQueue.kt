package org.loore.core.audio

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.loore.core.call.ReplyWave

/**
 * The media engine under the queue: on Android one ExoPlayer whose playlist
 * holds every entry (design §3.15). Indices are the queue's entry indices.
 */
interface QueueEngine {
    fun interface Listener {
        fun event(event: QueueEngineEvent)
    }

    var listener: Listener?

    /** Replaces the playlist with [urls], positioned at [index] + [offset] seconds, paused. */
    fun load(urls: List<String>, index: Int, offset: Double)

    fun add(url: String)
    fun removeAt(index: Int)
    fun seek(index: Int, offset: Double)
    fun play(rate: Float)
    fun pause()
    fun setRate(rate: Float)

    /** Releases the media but keeps nothing playing (the queue may load again). */
    fun clear()

    /** The entry playing and the seconds into it, or null. */
    fun position(): Pair<Int, Double>?

    /** What sounds at this moment; null: nothing does (paused, or loading). Only read, as often as the screen is drawn. */
    fun sounding(): ReplyWave.Sounding? = null
}

sealed interface QueueEngineEvent {
    /** Entry [index] played to its end after [played] seconds (the engine went on by itself). */
    data class Ended(val index: Int, val played: Double) : QueueEngineEvent

    /** Entry [index] could not be played. [network]: a transport or HTTP failure. */
    data class Failed(val index: Int, val network: Boolean) : QueueEngineEvent

    /** The engine knows entry [index]'s length. */
    data class Duration(val index: Int, val seconds: Double) : QueueEngineEvent

    /** Audio actually started (each transition to playing). */
    data object StartedPlaying : QueueEngineEvent
}

/**
 * The app's one audio queue, shared by Voice and the mini-player (port of
 * the iPhone's `ChunkQueuePlayer`, the web's `AudioContext`). One entry per
 * chunk with a durations list for total time, chapters and seeking
 * ([ChunkQueueMath]); server durations corrected from the engine when more
 * than 1 s off (0.5 s at an entry's end); a URL is never added twice; rates
 * 1, 1.25, 1.5, 2; [stop] keeps the queue (the mini-player can replay),
 * [close] removes it; play at the end replays from 0; a queue that runs dry
 * while audio is still generated waits and plays the next entry at once. A
 * failed entry is skipped, with one message per queue.
 *
 * Main-thread confined. [tick] runs every 0.1 s while playing (the app's timer).
 */
class ChunkQueue(
    private val engine: QueueEngine,
    /**
     * Makes a server path absolute (the iPhone's `urlResolver`). Found on the
     * emulator: the reply's audio comes as paths, which the player called
     * malformed ("Network error loading audio").
     */
    private val resolve: (String) -> String = { it },
) {
    data class Entry(val url: String, val duration: Double, val failed: Boolean = false)

    /** What the queue is playing, so a speaker icon can show its own state. */
    sealed interface Source {
        data object Voice : Source
        data class Node(val id: Int) : Source
        data class Profile(val id: Int) : Source
        data class Item(val id: Int) : Source
    }

    /** A snapshot for screens: everything they draw. */
    data class Snapshot(
        val loaded: Boolean = false,
        val playing: Boolean = false,
        val waitingForChunks: Boolean = false,
        val generating: Boolean = false,
        val title: String = "",
        val source: Source? = null,
        val time: Double = 0.0,
        val total: Double = 0.0,
        val chapters: List<QueueChapter> = emptyList(),
        val chapterIndex: Int? = null,
        val rate: Float = 1f,
        val entryCount: Int = 0,
    )

    companion object {
        val RATES = listOf(1f, 1.25f, 1.5f, 2f)
        const val NETWORK_MESSAGE = "Network error loading audio. Try again."
        const val PLAYBACK_MESSAGE = "Audio playback failed."
        const val WEBM_MESSAGE = "This recording is in WebM/Opus, which the app can't play."

        fun isWebM(url: String): Boolean = url.substringBefore('?').lowercase().let { it.endsWith(".webm") || it.endsWith(".webm.enc") }

        /** The web's `playbackErrorMessage`. */
        fun playbackErrorMessage(url: String?, network: Boolean): String = when {
            url != null && isWebM(url) -> WEBM_MESSAGE
            network -> NETWORK_MESSAGE
            else -> PLAYBACK_MESSAGE
        }

        /** Unknown durations read from the file fall back to 300 s (web `preloadChunkDurations`). */
        const val UNKNOWN_DURATION = 300.0
    }

    var entries: List<Entry> = emptyList()
        private set
    var currentIndex = 0
        private set
    var cumulativeTime = 0.0
        private set
    var chapters: List<QueueChapter> = emptyList()
        private set
    var title = ""
        private set
    var source: Source? = null
        private set
    var isLoaded = false
        private set
    var isPlaying = false
        private set
    var waitingForChunks = false
        private set
    var rate = 1f
        private set

    /** The sound of what is played here, for the line on the Voice screen; the app sets it. */
    var wave: ReplyWave? = null

    /** More chunks will be appended (the pulsing dot). Turning it off while waiting finishes the queue. */
    var generatingTTS: Boolean = false
        set(value) {
            val was = field
            field = value
            if (was && !value && waitingForChunks) {
                waitingForChunks = false
                finish()
            }
            publish()
        }

    var onDrained: (() -> Unit)? = null
    var onResumedAfterDrain: (() -> Unit)? = null
    var onFinished: (() -> Unit)? = null
    var onStartedPlaying: (() -> Unit)? = null
    var onTransport: ((Boolean) -> Unit)? = null
    var onPlaybackError: ((String) -> Unit)? = null
    var willPlay: (() -> Unit)? = null

    /** False while a live call has the sound: what is loaded then waits, paused. */
    var mayPlay: () -> Boolean = { true }

    private var failureReported = false
    private var onFirstPlaying: (() -> Unit)? = null
    private var dropAfterPlaying: String? = null
    private var engineHolds = false

    private val _state = MutableStateFlow(Snapshot())
    val state: StateFlow<Snapshot> = _state.asStateFlow()

    val math: ChunkQueueMath get() = ChunkQueueMath(entries.map { it.duration })
    val totalDuration: Double get() = math.total
    val hasAudio: Boolean get() = entries.isNotEmpty()
    val atEnd: Boolean get() = totalDuration > 0 && cumulativeTime >= totalDuration - 0.5
    val currentChapterIndex: Int? get() = math.chapterIndex(cumulativeTime, chapters)

    init {
        engine.listener = QueueEngine.Listener(::onEngine)
    }

    // Loading

    /** Replaces the queue and plays from the start. [durations]: server durations (null or 0 = unknown). */
    fun load(
        urls: List<String>,
        durations: List<Double?> = emptyList(),
        title: String,
        source: Source?,
        chapters: List<QueueChapter> = emptyList(),
        autoplay: Boolean = true,
        onPlaying: (() -> Unit)? = null,
    ) {
        engine.clear()
        dropAfterPlaying = null
        entries = urls.mapIndexed { i, u -> Entry(resolve(u), durations.getOrNull(i) ?: 0.0) }
        this.title = title
        this.source = source
        this.chapters = chapters
        currentIndex = 0
        cumulativeTime = 0.0
        waitingForChunks = false
        failureReported = false
        isLoaded = entries.isNotEmpty()
        onFirstPlaying = onPlaying
        rebuild(0, 0.0)
        if (autoplay) play() else publish()
    }

    /** Appends a chunk; plays it at once if the queue had drained. False for a duplicate URL. */
    fun append(path: String, duration: Double?, chapterTitle: String? = null): Boolean {
        val url = resolve(path)
        if (entries.any { it.url == url }) return false
        entries = entries + Entry(url, duration ?: 0.0)
        val index = entries.size - 1
        if (chapterTitle != null) chapters = chapters + QueueChapter(chapterTitle, index, math.start(index))
        if (!isLoaded) isLoaded = true
        if (waitingForChunks) {
            waitingForChunks = false
            currentIndex = index
            if (engineHolds) engine.add(url) else rebuild(index, 0.0)
            engine.seek(index, 0.0)
            if (isPlaying) engine.play(rate)
            onResumedAfterDrain?.invoke()
        } else if (engineHolds) {
            engine.add(url)
        }
        publish()
        return true
    }

    /** Takes the last chunk off when it is [url] (the approval announcement no longer needed). */
    fun dropTrailing(path: String) {
        val url = resolve(path)
        val last = entries.indices.lastOrNull() ?: return
        if (entries[last].url != url) return
        if (isPlaying && currentIndex == last && !waitingForChunks) {
            dropAfterPlaying = url
            return
        }
        removeEntry(last)
    }

    private fun dropPendingTrailing() {
        val url = dropAfterPlaying ?: return
        dropAfterPlaying = null
        val last = entries.indices.lastOrNull() ?: return
        if (entries[last].url == url) removeEntry(last)
    }

    private fun removeEntry(index: Int) {
        if (engineHolds) engine.removeAt(index)
        entries = entries.toMutableList().also { it.removeAt(index) }
        chapters = chapters.filter { it.chunkIndex != index }
        isLoaded = entries.isNotEmpty()
        currentIndex = minOf(currentIndex, maxOf(0, entries.size - 1))
        cumulativeTime = minOf(cumulativeTime, totalDuration)
        publish()
    }

    fun renameChapter(chunkIndex: Int, title: String) {
        chapters = chapters.map { if (it.chunkIndex == chunkIndex) it.copy(title = title) else it }
        publish()
    }

    fun setChapters(chapters: List<QueueChapter>) {
        this.chapters = chapters
        publish()
    }

    // Transport

    fun play() {
        if (!hasAudio) return
        if (!mayPlay()) return rest()
        willPlay?.invoke()
        if (atEnd && !engineHolds && !generatingTTS) {
            seek(0.0)
        } else if (!engineHolds && !waitingForChunks) {
            rebuild(currentIndex, maxOf(0.0, cumulativeTime - math.start(currentIndex)))
        }
        isPlaying = true
        if (!waitingForChunks) engine.play(rate)
        publish()
        onTransport?.invoke(true)
    }

    fun pause() {
        isPlaying = false
        engine.pause()
        publish()
        onTransport?.invoke(false)
    }

    /**
     * Pauses, and lets go of the media too, so that a headset's button or the lock
     * screen can't start them. [play] goes on from here.
     */
    fun rest() {
        if (isPlaying) pause()
        engine.clear()
        engineHolds = false
        publish()
    }

    fun togglePlayPause() = if (isPlaying) pause() else play()

    /** Web `stop()`: release the media, position 0; the player stays visible and replayable. */
    fun stop() {
        isPlaying = false
        engine.pause()
        dropPendingTrailing()
        engine.clear()
        engineHolds = false
        currentIndex = 0
        cumulativeTime = 0.0
        waitingForChunks = false
        publish()
    }

    /** Web `closePlayer()`: full teardown; the mini-player hides. */
    fun close() {
        stop()
        entries = emptyList()
        chapters = emptyList()
        title = ""
        source = null
        isLoaded = false
        generatingTTS = false
        onFirstPlaying = null
        publish()
    }

    fun seek(t: Double) {
        dropPendingTrailing()
        val spot = math.locate(t) ?: return
        if (spot.atEnd && !generatingTTS) {
            // Seeking to within 0.1 s of the end just shows the end.
            engine.pause()
            engine.clear()
            engineHolds = false
            currentIndex = spot.index
            cumulativeTime = totalDuration
            publish()
            return
        }
        currentIndex = spot.index
        cumulativeTime = math.cumulative(spot.index, spot.offset)
        waitingForChunks = false
        if (engineHolds) engine.seek(spot.index, spot.offset) else rebuild(spot.index, spot.offset)
        if (isPlaying) engine.play(rate)
        publish()
    }

    fun skip(seconds: Double) = seek((cumulativeTime + seconds).coerceIn(0.0, totalDuration))

    /** 1 → 1.25 → 1.5 → 2 → 1. */
    fun cycleRate() {
        val i = RATES.indexOf(rate).coerceAtLeast(0)
        setRate(RATES[(i + 1) % RATES.size])
    }

    fun setRate(newRate: Float) {
        rate = newRate
        engine.setRate(newRate)
        publish()
    }

    /** Every 0.1 s while loaded: the position and the engine's durations. */
    fun tick() {
        val (index, offset) = engine.position() ?: return
        if (index !in entries.indices) return
        currentIndex = index
        if (offset.isFinite()) cumulativeTime = math.cumulative(index, offset)
        publish()
    }

    // Internals

    private fun rebuild(index: Int, offset: Double) {
        if (index !in entries.indices) {
            engine.clear()
            engineHolds = false
            return
        }
        engine.load(entries.map { it.url }, index, offset)
        engineHolds = true
    }

    private fun onEngine(event: QueueEngineEvent) {
        when (event) {
            is QueueEngineEvent.Duration -> {
                val i = event.index
                if (i in entries.indices && !entries[i].failed && event.seconds > 0 &&
                    (entries[i].duration <= 0 || kotlin.math.abs(entries[i].duration - event.seconds) > 1)
                ) {
                    entries = entries.toMutableList().also { it[i] = it[i].copy(duration = event.seconds) }
                    publish()
                }
            }
            QueueEngineEvent.StartedPlaying -> {
                onStartedPlaying?.invoke()
                onFirstPlaying?.let {
                    onFirstPlaying = null
                    it()
                }
            }
            is QueueEngineEvent.Failed -> {
                val i = event.index
                if (i !in entries.indices) return
                entries = entries.toMutableList().also { it[i] = it[i].copy(failed = true, duration = 0.0) }
                if (!failureReported) {
                    failureReported = true
                    onPlaybackError?.invoke(playbackErrorMessage(entries[i].url, event.network))
                }
                ended(i, null)
            }
            is QueueEngineEvent.Ended -> ended(event.index, event.played)
        }
    }

    private fun ended(index: Int, played: Double?) {
        if (index !in entries.indices) return
        if (played != null && played > 0 && kotlin.math.abs(entries[index].duration - played) > 0.5 && !entries[index].failed) {
            entries = entries.toMutableList().also { it[index] = it[index].copy(duration = played) }
        }
        val next = index + 1
        when {
            next < entries.size -> {
                currentIndex = next
                cumulativeTime = math.start(next)
                // A failed entry: the engine is told to go on.
                if (entries[index].failed) {
                    engine.seek(next, 0.0)
                    if (isPlaying) engine.play(rate)
                }
            }
            generatingTTS -> {
                currentIndex = index
                cumulativeTime = totalDuration
                waitingForChunks = true
                onDrained?.invoke()
            }
            else -> {
                currentIndex = index
                finish()
            }
        }
        val pending = dropAfterPlaying
        if (pending != null && index < entries.size && entries[index].url == pending) dropPendingTrailing()
        publish()
    }

    private fun finish() {
        isPlaying = false
        cumulativeTime = totalDuration
        engine.pause()
        publish()
        onFinished?.invoke()
    }

    private fun publish() {
        _state.value = Snapshot(
            loaded = isLoaded, playing = isPlaying, waitingForChunks = waitingForChunks, generating = generatingTTS,
            title = title, source = source, time = cumulativeTime, total = totalDuration, chapters = chapters,
            chapterIndex = currentChapterIndex, rate = rate, entryCount = entries.size,
        )
    }
}
