package org.loore.core.call

import java.io.File
import kotlin.math.abs
import kotlin.random.Random

/**
 * Debug builds with `loore.callSound <folder>`: the person is a folder of sound
 * files, and Loore's voice goes into one, so that a whole call runs on the
 * emulator without a microphone or a loudspeaker.
 *
 * The files (WAV, 24 kHz, mono) are said in the order of their names, each when
 * Loore has finished (`1.wav`), or over it, so many tenths of a second after it
 * began (`2-over-25.wav`). What both said is written to `call.wav` in the folder
 * when the call ends: the person left, Loore right.
 */
class FileCallSound(private val folder: File, private val time: CallTime) : CallSound {
    override var onFrame: ((ShortArray) -> Unit)? = null
    override var onSound: ((ShortArray) -> Unit)? = null
    override var onLost: (() -> Unit)? = null
    override var onBack: (() -> Unit)? = null

    /** [over]: seconds after Loore began, or null: when it has finished. */
    private class Clip(val samples: ShortArray, val over: Double?)

    private val clips = ArrayDeque<Clip>()
    private var mixer: CallMixer? = null
    private var timer: CallTimer? = null
    private var now: Clip? = null
    private var at = 0
    private var isMuted = false
    private var isHeld = false
    override val isLost: Boolean get() = isHeld
    private var clock = 0.0 // seconds
    private var quietSince = 0.0

    /** When Loore was first heard after the person's last file. */
    private var looreSince: Double? = 0.0 // the first file waits for nothing
    private var due = 0.0
    private val heard = ArrayList<ShortArray>()

    override fun start(mixer: CallMixer) {
        this.mixer = mixer
        val files = folder.listFiles { file -> file.extension == "wav" && file.name != "call.wav" }.orEmpty()
            .sortedBy { file -> file.name.takeWhile { it.isDigit() }.toIntOrNull() ?: 0 }
        for (file in files) {
            val samples = CallPcm.samplesOfWav(file.readBytes()) ?: continue
            val over = file.nameWithoutExtension.substringAfter("-over-", "").toDoubleOrNull()
            clips += Clip(samples, over?.let { it / 10 })
        }
        due = time.now
        next()
    }

    private fun next() {
        due += CallVoice.FRAME_MS
        timer = time.after(maxOf(0.0, due - time.now)) {
            if (timer == null) return@after
            step()
            if (timer != null) next()
        }
    }

    /** 20 ms: Loore's voice out, the person's in. */
    private fun step() {
        val mixer = mixer ?: return
        if (isHeld) return
        clock += CallVoice.FRAME_MS / 1000
        val loore = FloatArray(CallVoice.FRAME)
        mixer.render(loore)
        if (loore.any { abs(it) > CallMixer.SILENT_BELOW }) {
            quietSince = clock
            if (now == null && looreSince == null) looreSince = clock
        }
        val waiting = clips.firstOrNull()
        val since = looreSince
        if (now == null && since != null && waiting != null) {
            val isTime = if (waiting.over != null) clock - since >= waiting.over else clock - quietSince > PAUSE_SECONDS
            if (isTime) {
                now = clips.removeFirst()
                at = 0
            }
        }
        val frame = ShortArray(CallVoice.FRAME)
        val clip = now
        if (clip != null && !isMuted) {
            clip.samples.copyInto(frame, 0, at, minOf(at + CallVoice.FRAME, clip.samples.size))
            at += CallVoice.FRAME
            quietSince = clock
            if (at >= clip.samples.size) {
                now = null
                looreSince = null
            }
        }
        // A room is never quite silent.
        for (i in frame.indices) frame[i] = (frame[i] + Random.nextInt(-9, 10)).coerceIn(-32768, 32767).toShort()
        val both = ShortArray(2 * CallVoice.FRAME)
        for (i in frame.indices) {
            both[2 * i] = frame[i]
            both[2 * i + 1] = (loore[i].coerceIn(-1f, 1f) * 32767).toInt().toShort()
        }
        heard += both
        if (!isMuted) onSound?.invoke(frame)
        onFrame?.invoke(frame)
    }

    override fun mute(on: Boolean) {
        isMuted = on
    }

    override fun hold() {
        isHeld = true
        onLost?.invoke()
    }

    override fun goOn() {
        isHeld = false
        due = time.now
        onBack?.invoke()
    }

    override fun stop(then: () -> Unit) {
        val timer = timer ?: return
        timer.cancel()
        this.timer = null
        runCatching { File(folder, "call.wav").writeBytes(CallPcm.wav(CallPcm.joined(heard), CallVoice.RATE, 2)) }
        time.after(0.0, then)
    }

    private companion object {
        /** INTRODUCED (for tests only): a person thinks this long before they answer. */
        const val PAUSE_SECONDS = 1.4
    }
}
