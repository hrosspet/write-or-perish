package org.loore.app.audio

import android.annotation.SuppressLint
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import org.loore.core.audio.FileLike
import org.loore.core.audio.Fmp4Writer
import org.loore.core.audio.PcmSource
import java.io.File
import java.io.RandomAccessFile

/**
 * The microphone through `AudioRecord` at 48 kHz, mono, 16-bit, always
 * (design §3.11): Android resamples when the input runs at another rate.
 * [audioSource] is `MIC` for the phone's microphone and
 * `VOICE_COMMUNICATION` when a headset is the communication device (§3.17).
 *
 * [pause] stops capture (a system interruption); [resume] starts it again.
 * The capture watchdog: a dead `AudioRecord` (`ERROR_DEAD_OBJECT`, a read
 * error) or no buffer for 2 s restarts capture; after 2 restarts without
 * audio the source gives up and reports [onFailure], and the recorder holds
 * as after an interruption.
 */
class MicrophoneSource(
    private val audioSource: Int = MediaRecorder.AudioSource.MIC,
    private val preferredDevice: AudioDeviceInfo? = null,
) : PcmSource {
    override var onBuffer: ((ShortArray, Int) -> Unit)? = null
    override var onEnd: (() -> Unit)? = null
    override var onFailure: ((String) -> Unit)? = null

    @Volatile
    private var running = false
    private var thread: Thread? = null
    private var record: AudioRecord? = null

    /** The `AudioRecord` of the current capture, for the recording-configuration callback (§3.17). */
    val audioSessionId: Int get() = record?.audioSessionId ?: 0

    override fun start() = open()

    override fun pause() = close()

    override fun resume() {
        if (!running) open()
    }

    override fun stop() = close()

    @SuppressLint("MissingPermission") // asked at the record tap, before init
    private fun makeRecord(): AudioRecord {
        val min = AudioRecord.getMinBufferSize(Fmp4Writer.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val r = AudioRecord.Builder()
            .setAudioSource(audioSource)
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(Fmp4Writer.SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .build(),
            )
            .setBufferSizeInBytes(maxOf(min * 2, BUFFER_SAMPLES * 2 * 4))
            .build()
        if (r.state != AudioRecord.STATE_INITIALIZED) {
            r.release()
            throw IllegalStateException("the microphone could not be opened")
        }
        preferredDevice?.let(r::setPreferredDevice)
        return r
    }

    private fun open() {
        val r = makeRecord()
        r.startRecording()
        record = r
        running = true
        thread = Thread({ capture() }, "loore-capture").apply { priority = Thread.MAX_PRIORITY; start() }
    }

    private fun close() {
        running = false
        thread?.let { if (it !== Thread.currentThread()) it.join(500) }
        thread = null
        record?.let { runCatching { it.stop() }; it.release() }
        record = null
    }

    private fun capture() {
        val buffer = ShortArray(BUFFER_SAMPLES)
        var restarts = 0
        var lastAudio = System.nanoTime()
        while (running) {
            val r = record ?: break
            val n = r.read(buffer, 0, buffer.size, AudioRecord.READ_BLOCKING)
            if (n > 0) {
                onBuffer?.invoke(buffer, n)
                lastAudio = System.nanoTime()
                restarts = 0
                continue
            }
            val silentFor = (System.nanoTime() - lastAudio) / 1_000_000_000.0
            if (n < 0 || silentFor > 2.0) {
                if (restarts >= 2) {
                    running = false
                    onFailure?.invoke("no audio after $restarts restarts")
                    break
                }
                restarts += 1
                lastAudio = System.nanoTime()
                // Restart capture: a dead object or a stalled input.
                runCatching {
                    r.stop()
                    r.release()
                    record = makeRecord().also { it.startRecording() }
                }.onFailure {
                    running = false
                    onFailure?.invoke("the microphone could not be restarted")
                }
            }
        }
    }

    private companion object {
        /** 20 ms at 48 kHz. */
        const val BUFFER_SAMPLES = 960
    }
}

/**
 * Debug builds only: feeds a WAV file (48 kHz mono 16-bit PCM) into the
 * recorder at real-time pace, as if it were the microphone (the iPhone's
 * `AudioFileSource`, `-LooreDebugAudioFile`). Calls [onEnd] when the file is
 * exhausted. Never made in release builds (`LaunchOptions` reads no extras there).
 */
class WavFileSource(private val file: File) : PcmSource, FileLike {
    override var onBuffer: ((ShortArray, Int) -> Unit)? = null
    override var onEnd: (() -> Unit)? = null
    override var onFailure: ((String) -> Unit)? = null

    @Volatile
    private var running = false

    @Volatile
    private var paused = false
    private var thread: Thread? = null

    override fun start() {
        val (dataOffset, dataLength) = dataChunk(file)
        running = true
        thread = Thread({ play(dataOffset, dataLength) }, "loore-file-source").apply { start() }
    }

    override fun pause() {
        paused = true
    }

    override fun resume() {
        paused = false
    }

    override fun stop() {
        running = false
        thread?.let { if (it !== Thread.currentThread()) it.join(500) }
        thread = null
    }

    private fun play(offset: Long, length: Long) {
        RandomAccessFile(file, "r").use { raf ->
            raf.seek(offset)
            val bytes = ByteArray(960 * 2)
            val samples = ShortArray(960)
            var left = length
            var next = System.nanoTime()
            while (running && left > 0) {
                if (paused) {
                    Thread.sleep(20)
                    next = System.nanoTime()
                    continue
                }
                val n = raf.read(bytes, 0, minOf(bytes.size.toLong(), left).toInt())
                if (n <= 0) break
                left -= n
                for (i in 0 until n / 2) samples[i] = ((bytes[2 * i + 1].toInt() shl 8) or (bytes[2 * i].toInt() and 0xff)).toShort()
                onBuffer?.invoke(samples, n / 2)
                next += 20_000_000L
                val wait = (next - System.nanoTime()) / 1_000_000
                if (wait > 0) Thread.sleep(wait)
            }
        }
        if (running) onEnd?.invoke()
    }

    companion object {
        /** The `data` chunk's offset and length of a RIFF/WAVE file. */
        fun dataChunk(file: File): Pair<Long, Long> {
            RandomAccessFile(file, "r").use { raf ->
                val header = ByteArray(12)
                raf.readFully(header)
                require(String(header, 0, 4) == "RIFF" && String(header, 8, 4) == "WAVE") { "not a WAV file" }
                val id = ByteArray(4)
                val size = ByteArray(4)
                while (raf.filePointer + 8 <= raf.length()) {
                    raf.readFully(id)
                    raf.readFully(size)
                    val n = (size[0].toLong() and 0xff) or ((size[1].toLong() and 0xff) shl 8) or
                        ((size[2].toLong() and 0xff) shl 16) or ((size[3].toLong() and 0xff) shl 24)
                    if (String(id) == "data") return raf.filePointer to minOf(n, raf.length() - raf.filePointer)
                    raf.seek(raf.filePointer + n + (n and 1))
                }
            }
            throw IllegalArgumentException("no data chunk")
        }
    }
}
