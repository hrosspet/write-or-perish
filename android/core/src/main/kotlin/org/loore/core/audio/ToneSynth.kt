package org.loore.core.audio

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin

/**
 * Sounds generated in code (port of the iPhone's `ToneSynth`, design
 * §3.16): the thinking cue and the web's alert chimes, as 44.1 kHz 16-bit
 * mono PCM. No bundled recordings.
 */
object ToneSynth {
    const val SAMPLE_RATE = 44_100

    enum class Wave { SINE, SQUARE, TRIANGLE }

    data class Tone(val frequency: Double, val start: Double, val duration: Double, val gain: Double, val wave: Wave)

    /**
     * The web's chimes (Web Audio oscillators with `exponentialRampToValueAtTime(0.01)`).
     * Square waves are softened to their first three odd harmonics.
     */
    fun render(tones: List<Tone>, length: Double): ShortArray {
        val count = (length * SAMPLE_RATE).toInt()
        val samples = DoubleArray(count)
        for (tone in tones) {
            val first = (tone.start * SAMPLE_RATE).toInt()
            val n = (tone.duration * SAMPLE_RATE).toInt()
            val ratio = 0.01 / tone.gain
            for (i in 0 until n) {
                if (first + i >= count) break
                val t = i.toDouble() / SAMPLE_RATE
                val env = tone.gain * ratio.pow(t / tone.duration)
                val ph = 2 * PI * tone.frequency * t
                val v = when (tone.wave) {
                    Wave.SINE -> sin(ph)
                    Wave.SQUARE -> (sin(ph) + sin(3 * ph) / 3 + sin(5 * ph) / 5) * 4 / PI
                    Wave.TRIANGLE -> (sin(ph) - sin(3 * ph) / 9 + sin(5 * ph) / 25) * 8 / (PI * PI)
                }
                // 5 ms attack so the tone does not click.
                val attack = min(1.0, t / 0.005)
                samples[first + i] += v * env * attack
            }
        }
        return pcm(samples)
    }

    /**
     * The looping thinking cue: a slow, soft swell on a low fifth (G3 + D4),
     * 4 s per loop. Peak −24 dBFS; the player's volume sets the level. Starts
     * and ends at silence so it loops without a click.
     */
    fun thinkingCue(): ShortArray {
        val count = 4 * SAMPLE_RATE
        val peak = 10.0.pow(-24.0 / 20)
        val samples = DoubleArray(count) { i ->
            val t = i.toDouble() / SAMPLE_RATE
            val swell = if (t < 2.4) sin(PI * t / 2.4).pow(2) else 0.0
            val tone = 0.6 * sin(2 * PI * 196 * t) + 0.4 * sin(2 * PI * 293.66 * t)
            tone * swell * peak
        }
        return pcm(samples)
    }

    /** Seconds [errorSound] lasts. */
    const val ERROR_SOUND_LENGTH = 0.7

    /** Web `playErrorSound`: 660 → 440 → 330 Hz square, gain 0.15. */
    fun errorSound(): ShortArray = render(motif(0.15), ERROR_SOUND_LENGTH)

    /** Web `playInterruptionAlert`: the error motif once, gain 0.25. */
    fun interruptionAlert(): ShortArray = render(motif(0.25), 0.7)

    /** Web `playWarningSound` (59 minutes): G5 → C6 triangle, twice, gain 0.2. */
    fun longRecordingWarning(): ShortArray = render(
        listOf(
            Tone(784.0, 0.0, 0.18, 0.2, Wave.TRIANGLE),
            Tone(1047.0, 0.20, 0.24, 0.2, Wave.TRIANGLE),
            Tone(784.0, 0.52, 0.18, 0.2, Wave.TRIANGLE),
            Tone(1047.0, 0.72, 0.30, 0.2, Wave.TRIANGLE),
        ),
        1.1,
    )

    private fun motif(gain: Double) = listOf(
        Tone(660.0, 0.0, 0.15, gain, Wave.SQUARE),
        Tone(440.0, 0.18, 0.15, gain, Wave.SQUARE),
        Tone(330.0, 0.36, 0.25, gain, Wave.SQUARE),
    )

    private fun pcm(samples: DoubleArray): ShortArray =
        ShortArray(samples.size) { (max(-1.0, min(1.0, samples[it])) * 32_767).toInt().toShort() }

    /** Peak level in dBFS (tests). */
    fun peakDbfs(pcm: ShortArray): Double {
        val peak = pcm.maxOfOrNull { abs(it.toInt()) } ?: 0
        return if (peak == 0) Double.NEGATIVE_INFINITY else 20 * log10(peak / 32_767.0)
    }
}

/**
 * The thinking cue's level (Account → Voice, "Sound while Loore thinks"),
 * per device in `loore_thinking_cue`. On Android Off shows no warning: the
 * foreground service and a wake lock keep the app running while it waits,
 * not the cue (design §3.16).
 */
enum class ThinkingCueLevel(val raw: String, val title: String, val volume: Float) {
    SOFT("soft", "Soft", 0.5f),
    VERY_SOFT("very_soft", "Very soft", 0.2f),
    OFF("off", "Off", 0f),
    ;

    companion object {
        const val PREFS_KEY = "loore_thinking_cue"
        val DEFAULT = SOFT

        fun from(raw: String?): ThinkingCueLevel = entries.firstOrNull { it.raw == raw } ?: DEFAULT
    }
}
