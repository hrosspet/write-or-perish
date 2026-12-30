package org.loore.app.audio

import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import org.loore.core.audio.AacEncoder
import org.loore.core.audio.Fmp4Writer
import java.nio.ByteOrder

/**
 * AAC-LC, 48 kHz, mono, 64 kbps with `MediaCodec` (design §3.11). Input
 * timestamps come from the sample count. Synchronous mode on the capture
 * thread: each [encode] queues the samples and takes whatever access units
 * the codec has released; [drain] ends the stream. Any codec error marks the
 * encoder [failed]: the recorder makes a new one at once, whose first chunk
 * opens a subsession, as a writer failure does on the iPhone (#1089).
 */
class MediaCodecAacEncoder : AacEncoder {
    private val codec: MediaCodec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC)
    private val info = MediaCodec.BufferInfo()
    private var framesIn = 0L
    private var ended = false

    @Volatile
    override var failed: Boolean = false
        private set

    @Volatile
    override var error: String? = null
        private set

    /** The codec's AudioSpecificConfig, for the recording log's check against `11 88`. */
    var codecConfig: ByteArray? = null
        private set

    init {
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, Fmp4Writer.SAMPLE_RATE, 1).apply {
            setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC)
            setInteger(MediaFormat.KEY_BIT_RATE, Fmp4Writer.BIT_RATE)
            setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 16 * 1024)
            setInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
        }
        try {
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            codec.start()
        } catch (e: Exception) {
            codec.release()
            throw e
        }
    }

    private fun fail(e: Exception) {
        error = e.javaClass.simpleName + ": " + ((e as? MediaCodec.CodecException)?.diagnosticInfo ?: e.message)
        failed = true
    }

    override fun encode(pcm: ShortArray, count: Int): List<ByteArray> {
        if (failed || ended) return emptyList()
        val out = mutableListOf<ByteArray>()
        try {
            var offset = 0
            var stalls = 0
            while (offset < count) {
                val index = codec.dequeueInputBuffer(10_000)
                if (index < 0) {
                    collect(out, 0)
                    if (++stalls > 50) throw IllegalStateException("encoder takes no input")
                    continue
                }
                val buffer = codec.getInputBuffer(index) ?: throw IllegalStateException("no input buffer")
                buffer.clear()
                val n = minOf(count - offset, buffer.capacity() / 2)
                buffer.order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().put(pcm, offset, n)
                codec.queueInputBuffer(index, 0, n * 2, framesIn * 1_000_000L / Fmp4Writer.SAMPLE_RATE, 0)
                framesIn += n
                offset += n
                collect(out, 0)
            }
        } catch (e: Exception) {
            fail(e)
        }
        return out
    }

    override fun drain(): List<ByteArray> {
        if (failed || ended) return emptyList()
        val out = mutableListOf<ByteArray>()
        try {
            var tries = 0
            var index = codec.dequeueInputBuffer(10_000)
            while (index < 0 && tries++ < 50) {
                collect(out, 0)
                index = codec.dequeueInputBuffer(10_000)
            }
            if (index >= 0) {
                codec.queueInputBuffer(index, 0, 0, framesIn * 1_000_000L / Fmp4Writer.SAMPLE_RATE, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                tries = 0
                while (!ended && tries++ < 100) collect(out, 10_000)
            }
        } catch (e: Exception) {
            fail(e)
        }
        ended = true
        return out
    }

    private fun collect(out: MutableList<ByteArray>, timeoutUs: Long) {
        while (true) {
            val index = codec.dequeueOutputBuffer(info, timeoutUs)
            when {
                index == MediaCodec.INFO_TRY_AGAIN_LATER -> return
                index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                    codecConfig = codec.outputFormat.getByteBuffer("csd-0")?.let { b -> ByteArray(b.remaining()).also { b.get(it) } }
                }
                index >= 0 -> {
                    val buffer = codec.getOutputBuffer(index)
                    val config = info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0
                    if (buffer != null && !config && info.size > 0) {
                        buffer.position(info.offset)
                        buffer.limit(info.offset + info.size)
                        out += ByteArray(info.size).also { buffer.get(it) }
                    }
                    codec.releaseOutputBuffer(index, false)
                    if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) {
                        ended = true
                        return
                    }
                }
            }
        }
    }

    override fun release() {
        runCatching { codec.stop() }
        runCatching { codec.release() }
    }
}
