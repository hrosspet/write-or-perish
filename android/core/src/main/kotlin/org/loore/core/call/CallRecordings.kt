package org.loore.core.call

import org.loore.core.json.int
import org.loore.core.json.string
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64
import java.util.TreeMap
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Small things about sound as numbers: 16-bit samples at 24 kHz (the web's
 * `call/pcm.js`).
 */
object CallPcm {
    private fun littleEndian(size: Int) = ByteBuffer.allocate(size).order(ByteOrder.LITTLE_ENDIAN)

    fun base64(samples: ShortArray, from: Int = 0, to: Int = samples.size): String {
        val bytes = littleEndian((to - from) * 2)
        bytes.asShortBuffer().put(samples, from, to - from)
        return Base64.getEncoder().encodeToString(bytes.array())
    }

    fun joined(pieces: List<ShortArray>): ShortArray {
        val all = ShortArray(pieces.sumOf { it.size })
        var at = 0
        for (piece in pieces) {
            piece.copyInto(all, at)
            at += piece.size
        }
        return all
    }

    /** The samples at half the rate (each pair's mean, rounded as JavaScript does). */
    fun halved(samples: ShortArray): ShortArray = ShortArray(samples.size / 2) { i ->
        floor((samples[2 * i].toDouble() + samples[2 * i + 1]) / 2 + 0.5).toInt().toShort()
    }

    /** 24 kHz to the recorder's 48: between two samples their mean. The last one is kept for the next frame. */
    class Doubler {
        private var last = 0

        fun doubled(samples: ShortArray): ShortArray {
            val twice = ShortArray(2 * samples.size)
            for (i in samples.indices) {
                val now = samples[i].toInt()
                twice[2 * i] = ((last + now) / 2).toShort()
                twice[2 * i + 1] = samples[i]
                last = now
            }
            return twice
        }
    }

    /**
     * Samples at [rate] brought to [CallVoice.RATE]: speech files come at 24, 44.1
     * or 48 kHz. Each new sample from its neighbours, and nothing above half the
     * new rate, which would sound as a hiss.
     */
    fun resampled(samples: FloatArray, rate: Int): FloatArray {
        if (rate == CallVoice.RATE || samples.isEmpty()) return samples
        val step = rate.toDouble() / CallVoice.RATE
        val narrow = minOf(1.0, 1 / step) * 0.95
        val reach = (RESAMPLE_REACH / narrow).toInt() + 1
        return FloatArray((samples.size / step).toInt()) { i ->
            val at = i * step
            val middle = at.toInt()
            var sum = 0.0
            var weights = 0.0
            for (k in maxOf(0, middle - reach)..minOf(samples.size - 1, middle + reach)) {
                val x = (k - at) * narrow
                if (abs(x) >= RESAMPLE_REACH) continue
                val window = 0.5 + 0.5 * cos(PI * x / RESAMPLE_REACH)
                val weight = if (abs(x) < 1e-9) 1.0 else sin(PI * x) / (PI * x) * window
                sum += samples[k] * weight
                weights += weight
            }
            (sum / weights).toFloat()
        }
    }

    private const val RESAMPLE_REACH = 12.0

    /** A WAV file: 44 bytes of header, then the samples. */
    fun wav(samples: ShortArray, rate: Int, channels: Int = 1): ByteArray {
        val size = samples.size * 2
        val file = littleEndian(44 + size)
        file.put("RIFF".toByteArray()).putInt(36 + size).put("WAVEfmt ".toByteArray()).putInt(16)
        file.putShort(1).putShort(channels.toShort()) // PCM
        file.putInt(rate).putInt(rate * 2 * channels).putShort((2 * channels).toShort()).putShort(16)
        file.put("data".toByteArray()).putInt(size)
        file.asShortBuffer().put(samples)
        return file.array()
    }

    /** The samples of a WAV file with 16-bit mono sound at 24 kHz; null for any other file. */
    fun samplesOfWav(file: ByteArray): ShortArray? {
        val bytes = ByteBuffer.wrap(file).order(ByteOrder.LITTLE_ENDIAN)
        fun name(at: Int) = String(file, at, 4, Charsets.ISO_8859_1)
        if (file.size < 44 || name(0) != "RIFF" || name(8) != "WAVE") return null
        var at = 12
        var isOurs = false
        while (at + 8 <= file.size) {
            val size = bytes.getInt(at + 4)
            val from = at + 8
            when (name(at)) {
                "fmt " -> isOurs = from + 16 <= file.size && bytes.getShort(from).toInt() == 1 &&
                    bytes.getShort(from + 2).toInt() == 1 && bytes.getInt(from + 4) == CallVoice.RATE &&
                    bytes.getShort(from + 14).toInt() == 16
                "data" -> {
                    // A file that was written as it was spoken doesn't know its length.
                    val count = (if (size < 0 || size > file.size - from) file.size - from else size) / 2
                    return if (isOurs) ShortArray(count) { bytes.getShort(from + 2 * it) } else null
                }
            }
            if (size < 0) return null
            at = from + size + size % 2
        }
        return null
    }
}

/**
 * The sound of a call's entries (the web's `call/recordings.js`). Kept in
 * memory until the entry is complete, then sent after its turn, one at a time.
 * Never written to the phone's storage.
 */
class CallRecordings {
    private val segments = TreeMap<Int, ArrayList<ShortArray>>()

    fun append(number: Int, samples: ShortArray) {
        segments.getOrPut(number) { ArrayList() } += samples
    }

    private fun sound(numbers: List<Int>): ShortArray? =
        numbers.flatMap { segments[it] ?: emptyList() }.takeIf { it.isNotEmpty() }?.let(CallPcm::joined)

    /**
     * The sound of these segments, or about the last `seconds` of it, from a
     * quiet place on. Null when there is none.
     */
    fun end(numbers: List<Int>, seconds: Double?): ShortArray? {
        val samples = sound(numbers) ?: return null
        if (seconds == null || samples.size <= seconds * CallVoice.RATE) return samples
        return samples.copyOfRange(quietPlace(samples, seconds), samples.size)
    }

    /** The sound of these segments as one file; null when there is none. */
    fun file(numbers: List<Int>): ByteArray? {
        val samples = sound(numbers) ?: return null
        return if (samples.size > LARGE) {
            CallPcm.wav(CallPcm.halved(samples), CallVoice.RATE / 2)
        } else {
            CallPcm.wav(samples, CallVoice.RATE)
        }
    }

    /**
     * Their entry is complete: they are let go, and those before them, which
     * held no words.
     */
    fun forget(numbers: List<Int>) {
        segments.headMap(numbers.maxOrNull() ?: 0, true).clear()
    }

    companion object {
        /**
         * INTRODUCED HEURISTIC (the web's): from here on (about seven minutes of
         * speech) half the rate is sent.
         */
        const val LARGE = 7 * 60 * CallVoice.RATE

        /** The quietest place about `seconds` before the end: between two words. */
        fun quietPlace(samples: ShortArray, seconds: Double): Int {
            val each = CallVoice.RATE / 50 // 20 ms
            val from = maxOf(0, samples.size - ((seconds + 0.5) * CallVoice.RATE).roundToInt())
            val to = samples.size - ((seconds - 1) * CallVoice.RATE).roundToInt()
            var place = from
            var quietest = Double.POSITIVE_INFINITY
            var at = from
            while (at + 4 * each <= to) {
                var sum = 0.0
                for (i in at until at + 4 * each) sum += samples[i].toDouble() * samples[i]
                if (sum < quietest) {
                    quietest = sum
                    place = at + 2 * each
                }
                at += each
            }
            return place
        }
    }
}

/**
 * Sends the recordings, one after the other, also after the call's screen was
 * left. The words are saved already: a recording that cannot be sent is given
 * up quietly.
 */
class CallRecordingQueue(private val network: CallNetwork, private val time: CallTime) {
    private class Waiting(val upload: CallUpload, val done: (Boolean) -> Unit)

    private val waiting = ArrayDeque<Waiting>()
    private var isSending = false

    /** Called when the last one is saved or given up. */
    var onEmpty: (() -> Unit)? = null
    val isEmpty: Boolean get() = !isSending && waiting.isEmpty()

    /** [done]: it is saved (true), or given up. */
    fun send(upload: CallUpload, done: (Boolean) -> Unit = {}) {
        waiting += Waiting(upload, done)
        if (!isSending) next()
    }

    private fun next() {
        val next = waiting.removeFirstOrNull()
        isSending = next != null
        if (next != null) attempt(next, 0) else onEmpty?.invoke()
    }

    private fun attempt(next: Waiting, i: Int) {
        network.upload(next.upload) { answer ->
            if (answer is CallAnswer.Failed && answer.failure.mayPass && i < RETRY_MS.size) {
                time.after(RETRY_MS[i]) { attempt(next, i + 1) }
            } else {
                next.done(answer is CallAnswer.Ok)
                next()
            }
        }
    }

    data class Heard(
        val replyId: Int? = null, val text: String? = null, val failure: CallFailure? = null, val then: String? = null,
    )

    /**
     * The live words were not usable: the entry's words come from its recording.
     * Goes ahead of the queue; the person waits for it. [wantsReply] is asked at
     * every try: false once the call has ended.
     */
    fun transcribe(upload: CallUpload, wantsReply: () -> Boolean, done: (Heard) -> Unit) {
        fun attempt(i: Int) {
            network.upload(upload.copy(transcribe = true, reply = wantsReply())) { answer ->
                when {
                    // 202: the transcript takes longer. Asked again, the server waits on.
                    answer is CallAnswer.Ok && answer.body.string("code") == "still_transcribing" ->
                        if (i >= RETRY_MS.size) done(Heard()) else attempt(i + 1)
                    answer is CallAnswer.Ok ->
                        done(
                            Heard(
                                answer.body.int("reply_id"), answer.body.string("text")?.ifEmpty { null },
                                then = answer.body.string("then"),
                            ),
                        )
                    answer is CallAnswer.Failed ->
                        if (!answer.failure.mayPass || i >= RETRY_MS.size) {
                            done(Heard(failure = answer.failure))
                        } else {
                            time.after(RETRY_MS[i]) { attempt(i + 1) }
                        }
                }
            }
        }
        attempt(0)
    }

    private companion object {
        // INTRODUCED HEURISTIC (the web's).
        val RETRY_MS = doubleArrayOf(2000.0, 6000.0, 20_000.0, 60_000.0)
    }
}
