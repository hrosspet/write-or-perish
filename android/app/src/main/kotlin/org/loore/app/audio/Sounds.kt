package org.loore.app.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import org.loore.core.audio.ThinkingCueLevel
import org.loore.core.audio.ToneSynth

/**
 * Plays the generated sounds (design §3.16) with `AudioTrack` static
 * buffers, usage `MEDIA`, content `SONIFICATION`, so they follow the media
 * volume like the replies. The thinking cue loops until [stopCue], at the
 * level chosen in Account (Soft 0.5, Very soft 0.2, Off not at all), and at
 * most 10 minutes per wait (the caller's limit).
 */
class Sounds(private val level: () -> ThinkingCueLevel) {
    private val cuePcm by lazy { ToneSynth.thinkingCue() }
    private val errorPcm by lazy { ToneSynth.errorSound() }
    private val interruptionPcm by lazy { ToneSynth.interruptionAlert() }
    private val warningPcm by lazy { ToneSynth.longRecordingWarning() }
    private var cue: AudioTrack? = null

    val cuePlaying: Boolean get() = cue != null

    fun startCue() {
        if (cue != null) return
        val volume = level().volume
        if (volume <= 0f) return
        cue = track(cuePcm)?.apply {
            setLoopPoints(0, cuePcm.size, -1)
            setVolume(volume)
            play()
        }
    }

    fun stopCue() {
        cue?.let { runCatching { it.stop() }; it.release() }
        cue = null
    }

    /** A 2.5 s sample of [level] (Account → Voice, not during a turn). */
    fun sample(level: ThinkingCueLevel) {
        if (level.volume <= 0f) return
        val pcm = cuePcm.copyOf((2.5 * ToneSynth.SAMPLE_RATE).toInt())
        playOnce(pcm, level.volume)
    }

    fun playError() = playOnce(errorPcm)

    fun playInterruption() = playOnce(interruptionPcm)

    fun playLongRecordingWarning() = playOnce(warningPcm)

    private fun playOnce(pcm: ShortArray, volume: Float = 1f) {
        val t = track(pcm) ?: return
        t.setVolume(volume)
        t.setNotificationMarkerPosition(pcm.size)
        t.setPlaybackPositionUpdateListener(object : AudioTrack.OnPlaybackPositionUpdateListener {
            override fun onMarkerReached(track: AudioTrack) {
                track.release()
            }

            override fun onPeriodicNotification(track: AudioTrack) = Unit
        })
        t.play()
    }

    private fun track(pcm: ShortArray): AudioTrack? = runCatching {
        AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build(),
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(ToneSynth.SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .build(),
            )
            .setTransferMode(AudioTrack.MODE_STATIC)
            .setBufferSizeInBytes(pcm.size * 2)
            .build()
            .also { it.write(pcm, 0, pcm.size) }
    }.getOrNull()
}
