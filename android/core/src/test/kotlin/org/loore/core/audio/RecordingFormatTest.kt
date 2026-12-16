package org.loore.core.audio

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * The fMP4 chunk contract (design §3.11; port of `RecordingFormatTests`):
 * chunk 0 = init segment + first media segment; later chunks are bare media
 * segments (no `ftyp`). The iPhone's real-encoder cases run here on the
 * writer with stand-in AAC frames; the encoder itself is checked on the
 * emulator against `ffprobe` (PROGRESS.md).
 */
class RecordingFormatTest {
    private fun box(type: String, payload: Int = 8): ByteArray {
        val size = 8 + payload
        return byteArrayOf((size shr 24).toByte(), (size shr 16).toByte(), (size shr 8).toByte(), size.toByte()) +
            type.toByteArray(Charsets.US_ASCII) + ByteArray(payload)
    }

    // Packager (pure)

    @Test
    fun chunkZeroIsInitPlusFirstMediaSegment() {
        val packager = SegmentPackager()
        val initSeg = box("ftyp") + box("moov", 40)
        val media1 = box("moof", 20) + box("mdat", 100)
        val media2 = box("moof", 20) + box("mdat", 90)

        assertNull(packager.add(initSeg, SegmentPackager.SegmentKind.INITIALIZATION))
        assertTrue(packager.hasPendingInit)
        val c0 = packager.add(media1, SegmentPackager.SegmentKind.MEDIA, 15.0)!!
        assertEquals(0, c0.index)
        assertArrayEquals(initSeg + media1, c0.data)
        assertEquals(15.0, c0.duration, 0.0)
        val c1 = packager.add(media2, SegmentPackager.SegmentKind.MEDIA)!!
        assertEquals(1, c1.index)
        assertArrayEquals(media2, c1.data)
        assertFalse(Mp4Boxes.startsWithFtyp(c1.data))
        assertTrue(Mp4Boxes.startsWithFtyp(c0.data))
        assertEquals(initSeg.size, Mp4Boxes.serverInitSegmentLength(c0.data))
    }

    @Test
    fun aNewWritersInitOpensASubsessionChunk() {
        val packager = SegmentPackager(firstIndex = 7)
        packager.add(box("ftyp") + box("moov"), SegmentPackager.SegmentKind.INITIALIZATION)
        val chunk = packager.add(box("moof") + box("mdat"), SegmentPackager.SegmentKind.MEDIA)!!
        assertEquals(7, chunk.index)
        assertTrue("a later writer's first chunk opens a subsession", Mp4Boxes.startsWithFtyp(chunk.data))
    }

    @Test
    fun anEmptyMediaSegmentIsSkipped() {
        val packager = SegmentPackager()
        assertNull(packager.add(ByteArray(0), SegmentPackager.SegmentKind.MEDIA))
        assertEquals(0, packager.nextIndex)
    }

    @Test
    fun theServerRuleRejectsAMissingMoov() {
        try {
            Mp4Boxes.serverInitSegmentLength(box("ftyp") + box("moof") + box("mdat"))
            fail()
        } catch (e: Mp4Boxes.InitParseException) {
            assertEquals(Mp4Boxes.InitParseError.MISSING_MOOV, e.reason)
        }
        try {
            Mp4Boxes.serverInitSegmentLength(box("ftyp") + box("moov"))
            fail()
        } catch (e: Mp4Boxes.InitParseException) {
            assertEquals(Mp4Boxes.InitParseError.NO_FRAGMENT, e.reason)
        }
    }

    // Writer

    private val asc = byteArrayOf(0x11, 0x88.toByte())

    /** A stand-in AAC frame of [size] bytes. */
    private fun frame(size: Int = 180, fill: Int = 0x21) = ByteArray(size) { fill.toByte() }

    /** 40 s of 1024-sample packets with 15 s segments: 3 chunks in the server's shape. */
    @Test
    fun theWriterProducesServerCompatibleChunks() {
        val chunks = mutableListOf<RecordedChunk>()
        val writer = Fmp4Writer(asc, segmentSeconds = 15.0) { chunks += it }
        val packets = (40.0 * 48_000 / 1_024).toInt()
        repeat(packets) { writer.append(frame()) }
        writer.finish()

        assertEquals(listOf(0, 1, 2), chunks.map { it.index })
        assertTrue(Mp4Boxes.startsWithFtyp(chunks[0].data))
        val initLength = Mp4Boxes.serverInitSegmentLength(chunks[0].data)
        assertTrue(initLength > 0)
        val types0 = Mp4Boxes.topLevel(chunks[0].data).map { it.type }
        assertEquals(listOf("ftyp", "moov", "moof", "mdat"), types0)
        for (chunk in chunks.drop(1)) {
            assertFalse("chunk ${chunk.index} must not start with ftyp", Mp4Boxes.startsWithFtyp(chunk.data))
            assertEquals(listOf("moof", "mdat"), Mp4Boxes.topLevel(chunk.data).map { it.type })
        }
        assertEquals(40.0, chunks.sumOf { it.duration }, 0.03)
        assertEquals(15.0, chunks[0].duration, 0.03)
    }

    /** A pause flushes a short segment; timestamps stay continuous (no new init). */
    @Test
    fun aFlushCutsASegmentWithoutANewInit() {
        val chunks = mutableListOf<RecordedChunk>()
        val writer = Fmp4Writer(asc) { chunks += it }
        repeat(141) { writer.append(frame()) } // 3.0 s
        writer.flush()
        writer.flush() // nothing pending: no empty chunk
        repeat(188) { writer.append(frame()) } // 4.0 s
        writer.finish()
        assertEquals(2, chunks.size)
        assertFalse(Mp4Boxes.startsWithFtyp(chunks[1].data))
        assertEquals(3.0, chunks[0].duration, 0.03)
        assertEquals(4.0, chunks[1].duration, 0.03)
        assertEquals("the second segment starts where the first ended", 141L * 1024, baseDecodeTime(chunks[1].data))
        assertEquals(2L, sequenceNumber(chunks[1].data))
    }

    @Test
    fun theMediaSegmentPointsAtItsSamples() {
        val chunks = mutableListOf<RecordedChunk>()
        val writer = Fmp4Writer(asc) { chunks += it }
        val frames = listOf(frame(100, 1), frame(120, 2), frame(90, 3))
        frames.forEach(writer::append)
        writer.finish()
        val data = chunks.single().data
        val boxes = Mp4Boxes.topLevel(data)
        val moof = boxes.first { it.type == "moof" }
        val mdat = boxes.first { it.type == "mdat" }
        // trun's data offset is counted from the moof (default-base-is-moof) and lands on the mdat's payload.
        val trun = find(data, "trun", moof.offset, moof.offset + moof.size)
        val sampleCount = Mp4Boxes.readUInt32(data, trun + 12)
        val dataOffset = Mp4Boxes.readUInt32(data, trun + 16)
        assertEquals(3L, sampleCount)
        assertEquals((mdat.offset + 8 - moof.offset).toLong(), dataOffset)
        assertEquals(listOf(100L, 120L, 90L), (0 until 3).map { Mp4Boxes.readUInt32(data, trun + 20 + 4 * it) })
        assertArrayEquals(frames.reduce { a, b -> a + b }, data.copyOfRange(mdat.offset + 8, mdat.offset + mdat.size))
    }

    @Test
    fun theSampleEntryCarriesTheEncodersConfig() {
        val chunks = mutableListOf<RecordedChunk>()
        val writer = Fmp4Writer(asc) { chunks += it }
        writer.append(frame())
        writer.finish()
        val data = chunks.single().data
        val esds = find(data, "esds", 0, data.size)
        val tail = data.copyOfRange(esds, esds + Mp4Boxes.readUInt32(data, esds).toInt())
        // DecoderSpecificInfo: tag 5, four-byte length 2, then the AudioSpecificConfig.
        val at = indexOf(tail, byteArrayOf(0x05, 0x80.toByte(), 0x80.toByte(), 0x80.toByte(), 0x02))
        assertTrue(at > 0)
        assertArrayEquals(asc, tail.copyOfRange(at + 5, at + 7))
        assertTrue("timescale 48000 in mdhd", indexOf(data, byteArrayOf(0, 0, 0xBB.toByte(), 0x80.toByte())) > 0)
    }

    @Test
    fun aWriterAfterAFailureContinuesTheNumberingAsASubsession() {
        val chunks = mutableListOf<RecordedChunk>()
        Fmp4Writer(asc) { chunks += it }.apply { append(frame()); finish() }
        val second = Fmp4Writer(asc, firstChunkIndex = 1) { chunks += it }
        second.append(frame())
        second.flush()
        second.append(frame())
        second.finish()
        assertEquals(listOf(0, 1, 2), chunks.map { it.index })
        assertTrue(Mp4Boxes.startsWithFtyp(chunks[1].data))
        assertFalse(Mp4Boxes.startsWithFtyp(chunks[2].data))
        assertEquals(3, second.nextChunkIndex)
    }

    @Test
    fun nothingIsHandedOutAfterFinish() {
        val chunks = mutableListOf<RecordedChunk>()
        val writer = Fmp4Writer(asc) { chunks += it }
        writer.finish()
        writer.append(frame())
        writer.flush()
        assertTrue(chunks.isEmpty())
        assertEquals(0.0, writer.secondsWritten, 0.0)
    }

    /**
     * Format probe (not a regular test; port of `testDumpChunksForFormatProbe`):
     * with `LOORE_ADTS_FILE` (real AAC-LC 48 kHz mono in ADTS) and
     * `LOORE_CHUNK_DIR` set, wraps its frames and writes `chunk_N.mp4` files,
     * so `cat chunk_*.mp4 | ffprobe -` can check them.
     */
    @Test
    fun dumpChunksForAFormatProbe() {
        val adts = System.getenv("LOORE_ADTS_FILE") ?: return
        val dir = java.io.File(System.getenv("LOORE_CHUNK_DIR") ?: return).apply { mkdirs() }
        val bytes = java.io.File(adts).readBytes()
        val writer = Fmp4Writer(asc) { java.io.File(dir, "chunk_${it.index}.mp4").writeBytes(it.data) }
        var at = 0
        while (at + 7 <= bytes.size) {
            val length = ((bytes[at + 3].toInt() and 0x03) shl 11) or ((bytes[at + 4].toInt() and 0xff) shl 3) or
                ((bytes[at + 5].toInt() and 0xe0) shr 5)
            val header = if (bytes[at + 1].toInt() and 0x01 == 0) 9 else 7
            writer.append(bytes.copyOfRange(at + header, at + length))
            at += length
        }
        writer.finish()
    }

    private fun baseDecodeTime(data: ByteArray): Long {
        val tfdt = find(data, "tfdt", 0, data.size)
        return Mp4Boxes.readUInt64(data, tfdt + 12)
    }

    private fun sequenceNumber(data: ByteArray): Long = Mp4Boxes.readUInt32(data, find(data, "mfhd", 0, data.size) + 12)

    /** Offset of the first box of [type] (its size field) between [from] and [to]. */
    private fun find(data: ByteArray, type: String, from: Int, to: Int): Int {
        val at = indexOf(data.copyOfRange(from, to), type.toByteArray(Charsets.US_ASCII))
        check(at >= 4) { "$type not found" }
        return from + at - 4
    }

    private fun indexOf(haystack: ByteArray, needle: ByteArray): Int {
        outer@ for (i in 0..haystack.size - needle.size) {
            for (j in needle.indices) if (haystack[i + j] != needle[j]) continue@outer
            return i
        }
        return -1
    }
}
