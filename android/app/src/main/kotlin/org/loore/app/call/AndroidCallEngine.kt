package org.loore.app.call

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.AudioTimestamp
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AudioEffect
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import android.os.Process
import org.loore.core.call.CallMixer
import org.loore.core.call.CallPcm
import org.loore.core.call.CallSoundEngine
import org.loore.core.call.CallVoice

/**
 * The phone's microphone and player for a call (`docs/LIVE-CALL.md`,
 * "Android"): `VOICE_COMMUNICATION` with the phone's echo canceller, noise
 * suppressor and gain control, and Loore's voice as voice communication, both
 * at 24 kHz, each on its own thread. Used only between a call's start and its
 * end; every other recording keeps its own source (`MicrophoneSource`).
 */
class AndroidCallEngine(private val note: (String) -> Unit) : CallSoundEngine {
    private var record: AudioRecord? = null
    private var track: AudioTrack? = null
    private val effects = ArrayList<AudioEffect>()
    private var microphone: Thread? = null
    private var player: Thread? = null
    private var watch: AudioManager.AudioRecordingCallback? = null

    @Volatile private var isHearing = false
    @Volatile private var isPlaying = false
    @Volatile private var isMuted = false

    override fun start(mixer: CallMixer, heard: (ShortArray) -> Unit, silenced: (Boolean) -> Unit, broken: (String) -> Unit) {
        val record = openMicrophone().also { this.record = it }
        watch = object : AudioManager.AudioRecordingCallback() {
            // This recording's own state only; none while it is stopped.
            override fun onRecordingConfigChanged(configs: MutableList<AudioRecordingConfiguration>) =
                silenced(configs.isNotEmpty() && configs.all { it.isClientSilenced })
        }.also { record.registerAudioRecordingCallback(Runnable::run, it) }
        addEffects(record)
        val track = openPlayer().also { this.track = it }
        note("call: microphone ${record.sampleRate} Hz, ${effects.joinToString { it.javaClass.simpleName }.ifEmpty { "no effects" }}")
        isPlaying = true
        player = Thread({ play(track, mixer, broken) }, "loore-call-out").apply { start() }
        isHearing = true
        microphone = Thread({ listen(record, heard, broken) }, "loore-call-in").apply { start() }
    }

    // The microphone

    @SuppressLint("MissingPermission") // asked before a call starts (CallController)
    private fun openMicrophone(): AudioRecord {
        // Android brings any input to 24 kHz; a phone that can't is asked for twice as much.
        for (rate in listOf(CallVoice.RATE, 2 * CallVoice.RATE)) {
            val least = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            if (least <= 0) continue
            val record = try {
                AudioRecord.Builder()
                    .setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
                    .setAudioFormat(
                        AudioFormat.Builder().setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build(),
                    )
                    .setBufferSizeInBytes(maxOf(2 * least, rate * 2 / 5)) // 200 ms
                    .build()
            } catch (_: UnsupportedOperationException) {
                continue
            }
            if (record.state == AudioRecord.STATE_INITIALIZED) return record
            record.release()
        }
        error("the microphone could not be opened")
    }

    /** Many phones have them in this source already; asking for them does no harm there. */
    private fun addEffects(record: AudioRecord) {
        val session = record.audioSessionId
        listOfNotNull(
            if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(session) else null,
            if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(session) else null,
            if (AutomaticGainControl.isAvailable()) AutomaticGainControl.create(session) else null,
        ).forEach { effect ->
            runCatching { effect.enabled = true }
            effects += effect
        }
    }

    private fun listen(record: AudioRecord, heard: (ShortArray) -> Unit, broken: (String) -> Unit) {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
        val frame = ShortArray(CallVoice.FRAME * record.sampleRate / CallVoice.RATE)
        var filled = 0
        var isOn = false
        try {
            while (isHearing) {
                // Muted, the microphone is really off, and the phone's sign for it goes out.
                if (isMuted) {
                    if (isOn) record.stop()
                    isOn = false
                    Thread.sleep(MUTED_LOOK_MS)
                    continue
                }
                if (!isOn) {
                    record.startRecording()
                    check(record.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "the microphone did not start" }
                    isOn = true
                    filled = 0
                }
                val count = record.read(frame, filled, frame.size - filled, AudioRecord.READ_BLOCKING)
                check(count >= 0) { "microphone error $count" }
                filled += count
                if (filled < frame.size) continue
                heard(if (frame.size == CallVoice.FRAME) frame.copyOf() else CallPcm.halved(frame))
                filled = 0
            }
        } catch (e: IllegalStateException) {
            if (isHearing) broken(e.message ?: "the microphone stopped")
        }
    }

    override fun mute(on: Boolean) {
        isMuted = on
    }

    override fun stopMicrophone() {
        isHearing = false
        val record = record ?: return
        this.record = null
        watch?.let { runCatching { record.unregisterAudioRecordingCallback(it) } }
        watch = null
        runCatching { record.stop() } // a read that waits returns
        microphone?.join(JOIN_MS)
        microphone = null
        effects.forEach { runCatching { it.release() } }
        effects.clear()
        record.release()
    }

    // Loore's voice

    private fun openPlayer(): AudioTrack {
        val least = AudioTrack.getMinBufferSize(CallVoice.RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_FLOAT)
        check(least > 0) { "the player could not be opened" }
        val track = AudioTrack.Builder()
            .setAudioAttributes(ATTRIBUTES)
            .setAudioFormat(
                AudioFormat.Builder().setSampleRate(CallVoice.RATE).setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_FLOAT).build(),
            )
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(maxOf(least, BUFFER_FRAMES * 4))
            .build()
        if (track.state != AudioTrack.STATE_INITIALIZED) {
            track.release()
            error("the player could not be opened")
        }
        return track
    }

    private fun play(track: AudioTrack, mixer: CallMixer, broken: (String) -> Unit) {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
        val block = FloatArray(CallVoice.RATE / 100) // 10 ms: how fine the rules' "quieter" and "wait" are
        val stamp = AudioTimestamp()
        var written = 0L
        var blocks = 0
        mixer.latency = track.bufferSizeInFrames / CallMixer.RATE
        try {
            track.play()
            while (isPlaying) {
                mixer.render(block)
                var at = 0
                while (at < block.size && isPlaying) {
                    val count = track.write(block, at, block.size - at, AudioTrack.WRITE_BLOCKING)
                    check(count >= 0) { "player error $count" }
                    if (count == 0) Thread.sleep(2)
                    at += count
                }
                written += block.size
                blocks += 1
                if (blocks % LOOK_EVERY == 0) latency(track, written, stamp)?.let { mixer.latency = it }
            }
        } catch (e: IllegalStateException) {
            if (isPlaying) broken(e.message ?: "the player stopped")
        }
    }

    /** Seconds from leaving the mixer to being heard, a headset's way included where the phone knows it. */
    private fun latency(track: AudioTrack, written: Long, stamp: AudioTimestamp): Double? {
        val played = if (track.getTimestamp(stamp)) {
            stamp.framePosition + (System.nanoTime() - stamp.nanoTime) * CallMixer.RATE / 1e9
        } else {
            (track.playbackHeadPosition.toLong() and 0xffffffffL).toDouble()
        }
        return ((written - played) / CallMixer.RATE).takeIf { it in 0.0..MOST_LATENCY }
    }

    override fun stop() {
        stopMicrophone()
        isPlaying = false
        val track = track ?: return
        this.track = null
        runCatching { track.pause() } // a write that waits returns
        player?.join(JOIN_MS)
        player = null
        track.release()
    }

    companion object {
        /** What the phone is told about a call's sound: also for the audio focus. */
        val ATTRIBUTES: AudioAttributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()

        // INTRODUCED HEURISTICS.
        const val BUFFER_FRAMES = CallVoice.RATE * 60 / 1000 // 60 ms, or the phone's least
        const val LOOK_EVERY = 25 // four times a second
        const val MOST_LATENCY = 0.8 // a stamp that says more is wrong
        const val MUTED_LOOK_MS = 20L
        const val JOIN_MS = 500L
    }
}
