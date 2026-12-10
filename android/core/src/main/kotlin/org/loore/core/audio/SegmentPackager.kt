package org.loore.core.audio

/**
 * Turns the writer's segment stream into the chunks the server expects
 * (port of `SegmentPackager.swift`):
 *
 * - chunk 0 = the initialization segment (`ftyp` + `moov`) followed by the
 *   first media segment (`moof` + `mdat`);
 * - chunks 1…N = each following media segment alone;
 * - if a new writer starts later (after an encoder failure), its
 *   initialization segment is put before its first media segment, so that
 *   chunk starts with `ftyp` and the server opens a subsession (#124).
 *
 * Not thread-safe: the writer that owns it serialises access.
 */
class SegmentPackager(firstIndex: Int = 0) {
    enum class SegmentKind { INITIALIZATION, MEDIA }

    var nextIndex: Int = firstIndex
        private set

    private var pendingInit: ByteArray? = null

    /** Feeds one segment; returns the chunk it completes, if any. */
    fun add(data: ByteArray, kind: SegmentKind, duration: Double = 0.0): RecordedChunk? {
        when (kind) {
            SegmentKind.INITIALIZATION -> {
                pendingInit = data
                return null
            }
            SegmentKind.MEDIA -> {
                if (data.isEmpty()) return null
                val init = pendingInit
                pendingInit = null
                val bytes = if (init != null) init + data else data
                val chunk = RecordedChunk(nextIndex, bytes, duration)
                nextIndex += 1
                return chunk
            }
        }
    }

    /** True while an initialization segment waits for its first media segment. */
    val hasPendingInit: Boolean get() = pendingInit != null
}

/**
 * A minimal ISO-BMFF top-level box walker (port of `MP4Boxes`), used by tests
 * and by the debug check that mirrors the server's `extract_mp4_init_segment`.
 */
object Mp4Boxes {
    data class Box(val type: String, val offset: Int, val size: Int)

    class WalkError(message: String) : Exception(message)

    enum class InitParseError { MISSING_MOOV, NO_FRAGMENT }

    class InitParseException(val reason: InitParseError) : Exception(reason.name)

    /** Top-level boxes of [data] in order. */
    fun topLevel(data: ByteArray): List<Box> {
        val boxes = mutableListOf<Box>()
        var offset = 0
        while (offset + 8 <= data.size) {
            var size = readUInt32(data, offset)
            val type = String(data, offset + 4, 4, Charsets.US_ASCII)
            when {
                size == 1L -> {
                    if (offset + 16 > data.size) throw WalkError("truncated at $offset")
                    size = readUInt64(data, offset + 8)
                    if (size < 16) throw WalkError("bad size at $offset")
                }
                size == 0L -> size = (data.size - offset).toLong()
                size < 8 -> throw WalkError("bad size at $offset")
            }
            boxes += Box(type, offset, size.toInt())
            offset += size.toInt()
        }
        return boxes
    }

    /**
     * The server's chunk-0 rule: a `moov` before the first `moof`/`mdat`, and
     * at least one `moof`/`mdat`. Returns the init-segment length (bytes
     * before the first `moof`/`mdat`) or throws the reason the server would give.
     */
    fun serverInitSegmentLength(data: ByteArray): Int {
        var sawMoov = false
        for (box in topLevel(data)) {
            if (box.type == "moof" || box.type == "mdat") {
                if (!sawMoov) throw InitParseException(InitParseError.MISSING_MOOV)
                return box.offset
            }
            if (box.type == "moov") sawMoov = true
        }
        throw InitParseException(InitParseError.NO_FRAGMENT)
    }

    /** The server's subsession test (`chunk_is_init_bearing`): bytes 4…8 are `ftyp`. */
    fun startsWithFtyp(data: ByteArray): Boolean =
        data.size >= 8 && String(data, 4, 4, Charsets.US_ASCII) == "ftyp"

    internal fun readUInt32(b: ByteArray, o: Int): Long =
        ((b[o].toLong() and 0xff) shl 24) or ((b[o + 1].toLong() and 0xff) shl 16) or
            ((b[o + 2].toLong() and 0xff) shl 8) or (b[o + 3].toLong() and 0xff)

    internal fun readUInt64(b: ByteArray, o: Int): Long = (0 until 8).fold(0L) { acc, i -> (acc shl 8) or (b[o + i].toLong() and 0xff) }
}
