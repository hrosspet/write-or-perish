package org.loore.core.call

import org.loore.core.audio.PcmSource

/**
 * The live conversation's microphone as the recorder's source: both hear the same.
 * It stays the recording's also when the conversation has given way to it.
 *
 * It listens from the press on Record on, while the recording begins only when the
 * server has opened it. What is said until then is kept, and the recorder gets it
 * first ([start]).
 */
class CallMicrophone(private val sound: CallSound) : PcmSource {
    override var onBuffer: ((ShortArray, Int) -> Unit)? = null
    override var onEnd: (() -> Unit)? = null
    override var onFailure: ((String) -> Unit)? = null

    private val lock = Any()

    /** Until the recorder has it; null from then on: what comes goes straight on. */
    private var kept: ArrayDeque<ShortArray>? = ArrayDeque()
    private var samplesKept = 0

    /** Nothing more is heard: Stop, or the end. */
    @Volatile
    var isClosed = false
        private set

    /** Of the sound that the recorder has not got yet. */
    val secondsKept: Double get() = synchronized(lock) { samplesKept.toDouble() / (2 * CallVoice.RATE) }

    /** The ordinary recording's microphone, once it has taken over ([goOnWith]). */
    private var ordinary: PcmSource? = null
    private var isRunning = false // the ordinary one
    private var isPaused = false

    @Volatile
    private var failure: String? = null

    init {
        val doubler = CallPcm.Doubler()
        sound.onSound = { frame ->
            val samples = doubler.doubled(frame)
            give(samples, samples.size)
        }
    }

    /** On the microphone's own thread, which never waits here for the recorder. */
    private fun give(samples: ShortArray, count: Int) {
        synchronized(lock) {
            if (isClosed) return
            val kept = kept
            if (kept != null) {
                if (samplesKept + count > MOST_KEPT) return
                samplesKept += count
                kept += samples.copyOf(count)
                return
            }
        }
        onBuffer?.invoke(samples, count)
    }

    /** All that was kept goes out before this returns, and what comes meanwhile after it. */
    override fun start() {
        val why = failure
        if (why != null && synchronized(lock) { kept.isNullOrEmpty() }) throw IllegalStateException(why)
        while (true) {
            val next = synchronized(lock) {
                val next = kept?.removeFirstOrNull()
                if (next == null) kept = null else samplesKept -= next.size
                next
            } ?: break
            onBuffer?.invoke(next, next.size)
        }
        if (why != null) onFailure?.invoke(why)
    }

    // The conversation opens and closes its own, and opens it again after a phone call.
    override fun pause() {
        isPaused = true
        ordinary?.pause()
    }

    override fun resume() {
        isPaused = false
        val ordinary = ordinary ?: return
        if (isRunning) return ordinary.resume()
        ordinary.start()
        isRunning = true
    }

    override fun stop() = close()

    /** Nothing more is heard; what was kept stays for the recorder. */
    fun close() {
        synchronized(lock) { isClosed = true }
        sound.onSound = null
        ordinary?.stop()
    }

    /** The conversation's sound brings nothing: the ordinary microphone, for the same recording. */
    fun goOnWith(ordinary: PcmSource) {
        if (synchronized(lock) { isClosed }) return
        sound.onSound = null
        this.ordinary = ordinary
        ordinary.onBuffer = ::give
        ordinary.onFailure = ::failed
        // A recording that is held waits for the person's "Resume".
        if (isPaused) return
        try {
            ordinary.start()
            isRunning = true
        } catch (e: Exception) {
            failed(e.message ?: "the microphone could not be opened")
        }
    }

    private fun failed(why: String) {
        failure = why
        if (synchronized(lock) { kept == null }) onFailure?.invoke(why)
    }

    companion object {
        /**
         * INTRODUCED HEURISTIC, the iPhone's: longer than the app waits for the server's
         * answer (60 s). The beginning is kept, and what comes after so much is not.
         */
        const val LONGEST_KEPT_MS = 90_000.0
        private const val MOST_KEPT = (LONGEST_KEPT_MS / 1000 * 2 * CallVoice.RATE).toInt()
    }
}
