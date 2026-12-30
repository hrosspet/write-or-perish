package org.loore.app.call

import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaDataSource
import android.media.MediaExtractor
import android.media.MediaFormat
import org.loore.core.call.CallPcm
import org.loore.core.call.CallVoice
import org.loore.core.call.ReplyWave
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * A part of Loore's speech as samples (one channel, 24 kHz). Decoded in memory:
 * a call's sound is never written to the phone's storage.
 */
object CallSpeech {
    /** Null when it isn't sound this phone knows. Not on the main thread. */
    fun samples(file: ByteArray): FloatArray? {
        CallPcm.samplesOfWav(file)?.let { samples -> return FloatArray(samples.size) { samples[it] / 32768f } }
        val pieces = ArrayList<FloatArray>()
        val rate = decoded(file) { piece, _ -> pieces += piece } ?: return null
        val all = FloatArray(pieces.sumOf { it.size })
        var at = 0
        for (piece in pieces) {
            piece.copyInto(all, at)
            at += piece.size
        }
        return CallPcm.resampled(all, rate)
    }

    /** What the line of a played reply is drawn from; the sound itself isn't kept, however long it is. */
    fun points(file: ByteArray): FloatArray? {
        CallPcm.samplesOfWav(file)?.let { samples -> return ReplyWave.pointsOf(FloatArray(samples.size) { samples[it] / 32768f }) }
        var points: ReplyWave.Points? = null
        decoded(file) { piece, rate -> (points ?: ReplyWave.Points(rate).also { points = it }).add(piece) } ?: return null
        return points?.all()
    }

    /** The sound in pieces of one channel, with their rate; the rate, or null when it isn't sound this phone knows. */
    private fun decoded(file: ByteArray, each: (FloatArray, Int) -> Unit): Int? = try {
        decode(file, each)
    } catch (_: Exception) {
        null
    }

    private class InMemory(private val file: ByteArray) : MediaDataSource() {
        override fun getSize() = file.size.toLong()
        override fun close() = Unit
        override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int {
            if (position >= file.size) return -1
            val count = minOf(size.toLong(), file.size - position).toInt()
            file.copyInto(buffer, offset, position.toInt(), position.toInt() + count)
            return count
        }
    }

    private fun decode(file: ByteArray, each: (FloatArray, Int) -> Unit): Int? {
        val extractor = MediaExtractor()
        var codec: MediaCodec? = null
        try {
            extractor.setDataSource(InMemory(file))
            val number = (0 until extractor.trackCount).firstOrNull { mime(extractor, it).startsWith("audio/") } ?: return null
            extractor.selectTrack(number)
            codec = MediaCodec.createDecoderByType(mime(extractor, number))
            codec.configure(extractor.getTrackFormat(number), null, null, 0)
            codec.start()
            return run(extractor, codec, each)
        } finally {
            codec?.release()
            extractor.release()
        }
    }

    private fun mime(extractor: MediaExtractor, number: Int) =
        extractor.getTrackFormat(number).getString(MediaFormat.KEY_MIME) ?: ""

    private fun run(extractor: MediaExtractor, codec: MediaCodec, each: (FloatArray, Int) -> Unit): Int {
        val info = MediaCodec.BufferInfo()
        var rate = CallVoice.RATE
        var channels = 1
        var isFloat = false
        var isRead = false
        while (true) {
            if (!isRead) {
                val into = codec.dequeueInputBuffer(WAIT_US)
                if (into >= 0) {
                    val count = codec.getInputBuffer(into)?.let { extractor.readSampleData(it, 0) } ?: -1
                    isRead = count < 0
                    if (isRead) {
                        codec.queueInputBuffer(into, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                    } else {
                        codec.queueInputBuffer(into, 0, count, extractor.sampleTime, 0)
                        extractor.advance()
                    }
                }
            }
            val from = codec.dequeueOutputBuffer(info, WAIT_US)
            if (from == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                val format = codec.outputFormat
                rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                isFloat = format.getInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT) ==
                    AudioFormat.ENCODING_PCM_FLOAT
            }
            if (from < 0) continue
            codec.getOutputBuffer(from)?.let { out ->
                out.position(info.offset).limit(info.offset + info.size)
                each(oneChannel(out, channels, isFloat), rate)
            }
            codec.releaseOutputBuffer(from, false)
            if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) break
        }
        return rate
    }

    private fun oneChannel(out: ByteBuffer, channels: Int, isFloat: Boolean): FloatArray {
        val bytes = out.slice().order(ByteOrder.nativeOrder())
        val get: (Int) -> Float
        val count: Int
        if (isFloat) {
            val samples = bytes.asFloatBuffer()
            count = samples.remaining()
            get = samples::get
        } else {
            val samples = bytes.asShortBuffer()
            count = samples.remaining()
            get = { samples.get(it) / 32768f }
        }
        return FloatArray(count / channels) { i -> (0 until channels).fold(0f) { sum, c -> sum + get(i * channels + c) } / channels }
    }

    private const val WAIT_US = 10_000L
}
