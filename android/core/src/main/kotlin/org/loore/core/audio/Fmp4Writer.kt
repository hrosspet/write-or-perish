package org.loore.core.audio

import java.io.ByteArrayOutputStream

/**
 * Wraps AAC-LC access units (48 kHz mono, 1024 samples each) in fragmented
 * MP4 and hands out upload-ready chunks (design §3.11; the counterpart of the
 * iPhone's `FMP4SegmentWriter`, whose AVAssetWriter does this part there).
 *
 * - An own writer because `MediaMuxer` writes no fragments, and segments
 *   must be cut on demand: every [segmentSeconds] of audio, and on pause,
 *   interruption and stop ([flush]).
 * - Init segment: `ftyp`, `moov` (`mvhd`, one `trak` with an `mp4a`/`esds`
 *   sample entry and empty sample tables, `mvex`/`trex`). Each media segment:
 *   `moof` (`mfhd`, `traf` with `tfhd`, `tfdt`, `trun`) + `mdat`. Timescale
 *   48000, sample duration 1024.
 * - Timestamps come from the packet count, so a pause leaves no gap and needs
 *   no new initialization segment: one recording is one stream for the server.
 * - Segments go through [SegmentPackager] (chunk 0 = init + first media segment).
 *
 * Thread-safe; [onChunk] runs on the caller's thread, outside the lock.
 *
 * @param audioSpecificConfig the encoder's `csd-0` (AAC-LC 48 kHz mono: `11 88`).
 * @param firstChunkIndex index of the first chunk this writer produces: a
 *   writer made after an encoder failure continues the numbering, and its
 *   first chunk starts with `ftyp`, which the server takes as a new subsession.
 */
class Fmp4Writer(
    private val audioSpecificConfig: ByteArray,
    firstChunkIndex: Int = 0,
    segmentSeconds: Double = 15.0,
    private val onChunk: (RecordedChunk) -> Unit,
) {
    companion object {
        const val SAMPLE_RATE = 48_000
        const val FRAMES_PER_PACKET = 1_024
        const val BIT_RATE = 64_000
        private const val TRACK_ID = 1
    }

    private val lock = Any()
    private val packager = SegmentPackager(firstChunkIndex)
    private val segmentPackets = Math.ceil(segmentSeconds * SAMPLE_RATE / FRAMES_PER_PACKET).toInt()
    private val pending = ArrayList<ByteArray>()
    private var packetsWritten = 0L
    private var sequence = 1
    private var initQueued = false
    private var finished = false

    /** Seconds of audio in the segments handed out and the one being filled. */
    val secondsWritten: Double
        get() = synchronized(lock) { (packetsWritten + pending.size).toDouble() * FRAMES_PER_PACKET / SAMPLE_RATE }

    /** The index the next chunk will get. */
    val nextChunkIndex: Int get() = synchronized(lock) { packager.nextIndex }

    /** Appends one AAC access unit; cuts a segment once it holds [segmentSeconds] of audio. */
    fun append(accessUnit: ByteArray) {
        val chunk = synchronized(lock) {
            if (finished || accessUnit.isEmpty()) return
            pending += accessUnit
            if (pending.size >= segmentPackets) cutLocked() else null
        }
        chunk?.let(onChunk)
    }

    /** Closes the current segment now (pause, interruption, stop). Nothing pending: nothing happens. */
    fun flush() {
        val chunk = synchronized(lock) { if (finished) null else cutLocked() }
        chunk?.let(onChunk)
    }

    /** Ends the recording: the last segment is handed out before this returns. */
    fun finish() {
        val chunk = synchronized(lock) {
            if (finished) return
            finished = true
            cutLocked()
        }
        chunk?.let(onChunk)
    }

    private fun cutLocked(): RecordedChunk? {
        if (pending.isEmpty()) return null
        if (!initQueued) {
            packager.add(initSegment(), SegmentPackager.SegmentKind.INITIALIZATION)
            initQueued = true
        }
        val samples = pending.toList()
        pending.clear()
        val media = mediaSegment(samples, baseDecodeTime = packetsWritten * FRAMES_PER_PACKET, sequence = sequence)
        sequence += 1
        packetsWritten += samples.size
        val duration = samples.size.toDouble() * FRAMES_PER_PACKET / SAMPLE_RATE
        return packager.add(media, SegmentPackager.SegmentKind.MEDIA, duration)
    }

    // Boxes

    internal fun initSegment(): ByteArray {
        val ftyp = box("ftyp") {
            ascii("iso6"); u32(0)
            ascii("iso6"); ascii("isom"); ascii("mp41")
        }
        val moov = box("moov") {
            bytes(fullBox("mvhd", 0, 0) {
                u32(0); u32(0); u32(SAMPLE_RATE.toLong()); u32(0)
                u32(0x00010000); u16(0x0100); u16(0); u32(0); u32(0)
                matrix()
                repeat(6) { u32(0) }
                u32((TRACK_ID + 1).toLong())
            })
            bytes(box("trak") {
                bytes(fullBox("tkhd", 0, 0x000007) {
                    u32(0); u32(0); u32(TRACK_ID.toLong()); u32(0); u32(0)
                    u32(0); u32(0)
                    u16(0); u16(0); u16(0x0100); u16(0)
                    matrix()
                    u32(0); u32(0)
                })
                bytes(box("mdia") {
                    bytes(fullBox("mdhd", 0, 0) {
                        u32(0); u32(0); u32(SAMPLE_RATE.toLong()); u32(0)
                        u16(0x55C4) // "und"
                        u16(0)
                    })
                    bytes(fullBox("hdlr", 0, 0) {
                        u32(0); ascii("soun"); u32(0); u32(0); u32(0)
                        bytes("SoundHandler".toByteArray(Charsets.US_ASCII)); u8(0)
                    })
                    bytes(box("minf") {
                        bytes(fullBox("smhd", 0, 0) { u16(0); u16(0) })
                        bytes(box("dinf") {
                            bytes(fullBox("dref", 0, 0) {
                                u32(1)
                                bytes(fullBox("url ", 0, 1) {})
                            })
                        })
                        bytes(box("stbl") {
                            bytes(fullBox("stsd", 0, 0) {
                                u32(1)
                                bytes(box("mp4a") {
                                    repeat(6) { u8(0) }
                                    u16(1) // data_reference_index
                                    u32(0); u32(0)
                                    u16(1) // channel count
                                    u16(16) // sample size
                                    u16(0); u16(0)
                                    u32(SAMPLE_RATE.toLong() shl 16)
                                    bytes(esds())
                                })
                            })
                            bytes(fullBox("stts", 0, 0) { u32(0) })
                            bytes(fullBox("stsc", 0, 0) { u32(0) })
                            bytes(fullBox("stsz", 0, 0) { u32(0); u32(0) })
                            bytes(fullBox("stco", 0, 0) { u32(0) })
                        })
                    })
                })
            })
            bytes(box("mvex") {
                bytes(fullBox("trex", 0, 0) {
                    u32(TRACK_ID.toLong()); u32(1); u32(FRAMES_PER_PACKET.toLong()); u32(0); u32(0)
                })
            })
        }
        return ftyp + moov
    }

    /** `esds` with the ES, decoder-config, decoder-specific (AudioSpecificConfig) and SL descriptors. */
    private fun esds(): ByteArray {
        val decoderSpecific = descriptor(0x05, audioSpecificConfig)
        val decoderConfig = descriptor(0x04, Writer().apply {
            u8(0x40) // MPEG-4 Audio
            u8(0x15) // audio stream
            u8(0); u16(0) // buffer size
            u32(BIT_RATE.toLong()); u32(BIT_RATE.toLong())
            bytes(decoderSpecific)
        }.toByteArray())
        val sl = descriptor(0x06, byteArrayOf(0x02))
        val es = descriptor(0x03, Writer().apply {
            u16(0) // ES_ID
            u8(0) // flags
            bytes(decoderConfig)
            bytes(sl)
        }.toByteArray())
        return fullBox("esds", 0, 0) { bytes(es) }
    }

    private fun descriptor(tag: Int, payload: ByteArray): ByteArray = Writer().apply {
        u8(tag)
        // Four-byte length, as most muxers write it.
        val n = payload.size
        u8(0x80 or ((n shr 21) and 0x7f)); u8(0x80 or ((n shr 14) and 0x7f)); u8(0x80 or ((n shr 7) and 0x7f)); u8(n and 0x7f)
        bytes(payload)
    }.toByteArray()

    internal fun mediaSegment(samples: List<ByteArray>, baseDecodeTime: Long, sequence: Int): ByteArray {
        fun moof(dataOffset: Int) = box("moof") {
            bytes(fullBox("mfhd", 0, 0) { u32(sequence.toLong()) })
            bytes(box("traf") {
                // default-base-is-moof + default-sample-duration
                bytes(fullBox("tfhd", 0, 0x020008) { u32(TRACK_ID.toLong()); u32(FRAMES_PER_PACKET.toLong()) })
                bytes(fullBox("tfdt", 1, 0) { u64(baseDecodeTime) })
                // data-offset-present + sample-size-present
                bytes(fullBox("trun", 0, 0x000201) {
                    u32(samples.size.toLong())
                    u32(dataOffset.toLong())
                    for (s in samples) u32(s.size.toLong())
                })
            })
        }
        val moofSize = moof(0).size
        val moof = moof(moofSize + 8)
        val mdat = box("mdat") { for (s in samples) bytes(s) }
        return moof + mdat
    }

    // Byte writing

    private class Writer {
        private val out = ByteArrayOutputStream()
        fun u8(v: Int) = out.write(v and 0xff)
        fun u16(v: Int) { u8(v shr 8); u8(v) }
        fun u32(v: Long) { u8((v shr 24).toInt()); u8((v shr 16).toInt()); u8((v shr 8).toInt()); u8(v.toInt()) }
        fun u64(v: Long) { u32(v ushr 32); u32(v and 0xffffffffL) }
        fun ascii(s: String) = out.write(s.toByteArray(Charsets.US_ASCII))
        fun bytes(b: ByteArray) = out.write(b)
        fun matrix() {
            for (v in longArrayOf(0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)) u32(v)
        }
        fun toByteArray(): ByteArray = out.toByteArray()
    }

    private fun box(type: String, body: Writer.() -> Unit): ByteArray {
        val payload = Writer().apply(body).toByteArray()
        return Writer().apply { u32((8 + payload.size).toLong()); ascii(type); bytes(payload) }.toByteArray()
    }

    private fun fullBox(type: String, version: Int, flags: Int, body: Writer.() -> Unit): ByteArray = box(type) {
        u8(version); u8(flags shr 16); u8(flags shr 8); u8(flags)
        body()
    }
}
