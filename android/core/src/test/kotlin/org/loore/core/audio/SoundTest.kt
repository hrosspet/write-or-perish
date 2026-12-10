package org.loore.core.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.log10

/** The generated sounds (port of the iPhone's `SoundTests`). */
class SoundTest {
    @Test
    fun theThinkingCueIsSoftAndLoopsCleanly() {
        val pcm = ToneSynth.thinkingCue()
        assertEquals(4 * ToneSynth.SAMPLE_RATE, pcm.size)
        assertEquals(-24.0, ToneSynth.peakDbfs(pcm), 0.5)
        // Soft ≈ −30 dBFS, Very soft ≈ −38 dBFS after the player volume.
        assertEquals(-30.0, ToneSynth.peakDbfs(pcm) + 20 * log10(ThinkingCueLevel.SOFT.volume.toDouble()), 0.6)
        assertEquals(-38.0, ToneSynth.peakDbfs(pcm) + 20 * log10(ThinkingCueLevel.VERY_SOFT.volume.toDouble()), 0.6)
        // Starts and ends in silence so the loop has no click.
        assertEquals(listOf<Short>(0, 0), pcm.take(2))
        assertEquals(listOf<Short>(0, 0), pcm.takeLast(2))
    }

    @Test
    fun theChimesAreAudible() {
        assertTrue(ToneSynth.peakDbfs(ToneSynth.interruptionAlert()) > ToneSynth.peakDbfs(ToneSynth.errorSound()))
        assertTrue(ToneSynth.peakDbfs(ToneSynth.longRecordingWarning()) > -20)
        assertEquals((0.7 * ToneSynth.SAMPLE_RATE).toInt(), ToneSynth.errorSound().size)
    }

    @Test
    fun theCueLevelDefaultsToSoft() {
        assertEquals(ThinkingCueLevel.SOFT, ThinkingCueLevel.from(null))
        assertEquals(ThinkingCueLevel.SOFT, ThinkingCueLevel.from("loud"))
        assertEquals(ThinkingCueLevel.OFF, ThinkingCueLevel.from("off"))
        assertEquals(0f, ThinkingCueLevel.OFF.volume)
    }
}
