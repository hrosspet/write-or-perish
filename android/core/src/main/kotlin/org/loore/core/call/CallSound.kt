package org.loore.core.call

/**
 * The sound of a call: the microphone's frames in, Loore's voice ([CallMixer])
 * out. The phone's ([PhoneCallSound]), or in debug builds files ([FileCallSound]).
 */
interface CallSound {
    /** 20 ms of the person's sound ([CallVoice.FRAME] samples at 24 kHz). */
    var onFrame: ((ShortArray) -> Unit)?

    /**
     * The same frames for the recording that runs along ([CallMicrophone]), on the
     * microphone's own thread: whatever the call is doing, they are recorded.
     */
    var onSound: ((ShortArray) -> Unit)?

    /** The microphone is gone for the moment, and back. */
    var onLost: (() -> Unit)?
    var onBack: (() -> Unit)?

    /** It is gone now: for a call that is on only after the microphone was opened. */
    val isLost: Boolean

    /** It is gone, and no other app has it: it is being opened anew, and [onGaveUp] follows when that doesn't help. */
    val isTriedAgain: Boolean get() = false

    /** It brings nothing, whatever was tried, and has stopped: the ordinary microphone has to take over. */
    var onGaveUp: (() -> Unit)?
        get() = null
        set(value) {}

    /** The microphone has brought sound for a while. */
    val hasWorked: Boolean get() = true

    /** Throws when the phone gives no sound. */
    fun start(mixer: CallMixer)
    fun mute(on: Boolean)

    /** Another app has the sound (a phone call); and it is over. */
    fun hold()
    fun goOn()

    /**
     * The call ends: the microphone goes off at once, Loore's voice fades out.
     * [then]: nothing of the phone's sound is in use any more.
     */
    fun stop(then: () -> Unit)
}

/** The microphone and the player of one phone (`AndroidCallEngine`; the tests have pretended ones). */
interface CallSoundEngine {
    /**
     * Opens both; throws when it can't. [heard]: frames of [CallVoice.FRAME]
     * samples, on the microphone's own thread. [silenced]: the system gives it
     * silence, because another app has the microphone, and no longer. [broken]:
     * one of the two has stopped working. Both on any thread.
     */
    fun start(mixer: CallMixer, heard: (ShortArray) -> Unit, silenced: (Boolean) -> Unit, broken: (String) -> Unit)
    fun mute(on: Boolean)
    fun stopMicrophone()
    fun stop()
}

/**
 * The phone's microphone and loudspeaker. When one of them stops, or the
 * microphone brings nothing, both are opened anew, and Loore's voice goes on
 * where it stopped. Everything here runs on the call's thread ([onThread] leads to it).
 */
class PhoneCallSound(
    private val time: CallTime,
    private val onThread: (() -> Unit) -> Unit,
    private val note: (String) -> Unit = {},
    private val makeEngine: () -> CallSoundEngine,
) : CallSound {
    override var onFrame: ((ShortArray) -> Unit)? = null

    @Volatile
    override var onSound: ((ShortArray) -> Unit)? = null
    override var onLost: (() -> Unit)? = null
    override var onBack: (() -> Unit)? = null
    override var onGaveUp: (() -> Unit)? = null
    override val isTriedAgain: Boolean get() = isLost && !isHeld && !isSilenced
    override var hasWorked = false
        private set

    private var engine: CallSoundEngine? = null
    private var mixer: CallMixer? = null
    private var isMuted = false

    @Volatile
    private var isHeld = false

    @Volatile
    private var isStopped = false
    override var isLost = false
        private set

    @Volatile
    private var isSilenced = false

    @Volatile
    private var generation = 0 // of the engine: what an old one still sends is ignored
    private var retry: CallTimer? = null
    private var watch: CallTimer? = null
    private var lastFrameAt = 0.0
    private var startedAt = 0.0
    private var restarts = 0 // since the last frame

    override fun start(mixer: CallMixer) {
        this.mixer = mixer
        startEngine()
        lastFrameAt = time.now
        watch = time.every(LOOK_EVERY_MS) { lookForFrames() }
    }

    private fun startEngine() {
        val mixer = mixer ?: return
        stopEngine()
        generation += 1
        val number = generation
        isSilenced = false
        val engine = makeEngine()
        try {
            engine.start(
                mixer,
                heard = { frame ->
                    if (number == generation && !isStopped && !isHeld && !isSilenced) onSound?.invoke(frame)
                    onThread { take(frame, number) }
                },
                silenced = { on -> onThread { silenced(on, number) } },
                broken = { why -> onThread { broke(why, number) } },
            )
        } catch (e: Exception) {
            note("call: the sound did not start: ${e.javaClass.simpleName}: ${e.message}")
            engine.stop()
            throw e
        }
        this.engine = engine
        if (isMuted) engine.mute(true)
        startedAt = time.now
        note("call: sound started")
    }

    private fun stopEngine() {
        engine?.stop()
        engine = null
    }

    private fun take(frame: ShortArray, number: Int) {
        if (number != generation || isStopped || isHeld) return
        lastFrameAt = time.now
        restarts = 0
        if (isSilenced) return
        if (time.now - startedAt >= STEADY_AFTER_MS) hasWorked = true
        back()
        onFrame?.invoke(frame)
    }

    /** It stays open: only so the phone says when the microphone is free again. */
    private fun silenced(on: Boolean, number: Int) {
        if (number != generation || isStopped || isHeld || on == isSilenced) return
        note("call: ${if (on) "another app has the microphone" else "the microphone is back"}")
        isSilenced = on
        // Also when it was gone before: now another app has it.
        if (on && isLost) onLost?.invoke() else if (on) lost()
    }

    private fun broke(why: String, number: Int) {
        if (number != generation || isStopped || isHeld || retry != null) return
        note("call: the sound stopped: $why")
        restart()
    }

    private fun lookForFrames() {
        // Muted, the microphone is off.
        if (isStopped || isHeld || isMuted || time.now - lastFrameAt <= STALLED_AFTER_MS) return
        lost()
        // The silence of another app's microphone: the ordinary one would get the same.
        if (onGaveUp != null && !isSilenced && time.now - lastFrameAt >= GIVE_UP_AFTER_MS) return giveUp()
        if (retry != null || time.now - startedAt <= STALLED_AFTER_MS) return
        note("call: no sound from the microphone")
        restart()
    }

    private fun lost() {
        if (isLost) return
        isLost = true
        onLost?.invoke()
    }

    private fun back() {
        if (!isLost) return
        isLost = false
        onBack?.invoke()
    }

    /**
     * Both anew, at once: one of them has stopped, or the microphone brings nothing.
     * Those that start and stop again would go round for ever.
     */
    private fun restart() {
        if (retry != null) return
        if (time.now - startedAt > RAN_LONG_ENOUGH_MS) restarts = 0
        restarts += 1
        if (restarts <= AT_ONCE) return tryAgain(0)
        lost()
        retry = time.after(AGAIN_EVERY_MS) { tryAgain(0) }
    }

    private fun tryAgain(attempt: Int) {
        retry = null
        if (isStopped || isHeld) return
        if (runCatching { startEngine() }.isSuccess) {
            // Muted, no frame comes to say so.
            if (isMuted) back()
            return
        }
        if (attempt > 0) lost()
        retry = time.after(RESTART_DELAYS_MS.getOrElse(attempt) { AGAIN_EVERY_MS }) { tryAgain(attempt + 1) }
    }

    private fun giveUp() {
        note("call: the conversation's sound brings nothing, the ordinary microphone takes over")
        isStopped = true
        retry?.cancel()
        watch?.cancel()
        stopEngine()
        onGaveUp?.invoke()
    }

    override fun mute(on: Boolean) {
        isMuted = on
        lastFrameAt = time.now
        engine?.mute(on)
    }

    override fun hold() {
        if (isStopped) return
        isHeld = true
        isLost = true
        retry?.cancel()
        retry = null
        stopEngine()
        onLost?.invoke()
    }

    override fun goOn() {
        if (isStopped || !isHeld) return
        startEngine()
        isHeld = false
        lastFrameAt = time.now
        restarts = 0
        if (isMuted) back()
    }

    override fun stop(then: () -> Unit) {
        if (isStopped) return
        isStopped = true
        retry?.cancel()
        watch?.cancel()
        engine?.stopMicrophone()
        // Loore's voice fades out first.
        time.after(FADE_OUT_MS) {
            stopEngine()
            then()
        }
    }

    companion object {
        // INTRODUCED HEURISTICS, the iPhone's: the waits between tries (Bluetooth needs a
        // moment), and from then on; no sound for this long is a dead microphone.
        val RESTART_DELAYS_MS = listOf(500.0, 1000.0, 2000.0)
        const val AGAIN_EVERY_MS = 3000.0
        const val STALLED_AFTER_MS = 2000.0
        const val LOOK_EVERY_MS = 500.0

        // Nothing helped for this long: the ordinary microphone takes over. Sound this long
        // after a start shows that the microphone works.
        const val GIVE_UP_AFTER_MS = 6000.0
        const val STEADY_AFTER_MS = 1000.0

        // So many tries at once without a sound from the microphone between them; then
        // each has to wait (AGAIN_EVERY_MS). One that ran this long was no failure.
        const val AT_ONCE = 3
        const val RAN_LONG_ENOUGH_MS = 5000.0

        /** Silence is over by then ([CallMixer.FADE_SECONDS]); the player's own buffer comes on top. */
        const val FADE_OUT_MS = 200.0
    }
}
