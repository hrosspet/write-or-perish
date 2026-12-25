package org.loore.core.audio

import java.io.IOException

/**
 * The server's half of the recordings as the phones meet it (A.247; the
 * reference is `backend/tests/recording_world.py`): it says which audio it
 * holds, every piece has one place, and one without a place in its recording
 * gets a recording of its own. Several phones can send to one.
 */
class KeepingServer {
    class Recording(val id: String, var writer: String, val made: Recording? = null) {
        /** Its text was made, or it was sent or discarded. */
        var ended = false
        var discardedBy: String? = null
        var released = false
        var stretch = 0

        /** The digest of each piece by its number. */
        val pieces = sortedMapOf<Int, String>()
    }

    companion object {
        const val MOVED = "This part is kept as a draft of its own."
        const val FULL = "This recording has reached the longest Loore takes."
        const val FULL_MOVED = "What came after that is kept as a draft of its own."
        const val CONTINUED = "This recording was continued on another device."
        const val ENDED = "This recording was ended on another device."
    }

    val recordings = linkedMapOf<String, Recording>()

    /** No request gets an answer. */
    var offline = false

    /** The next answers that are lost on their way, though the server did what was asked. */
    var answersLost = 0

    /** Each request that arrived, in order: `chunk s1 0`, `release s1`, `claim s1`. */
    val log = mutableListOf<String>()

    /** How many pieces one recording takes. */
    var longest = 1000

    fun start(id: String, device: String) {
        recordings[id] = Recording(id, device)
    }

    fun claim(id: String, device: String): Int {
        log += "claim $id"
        return recordings.getValue(id).run {
            writer = device
            released = false
            stretch += 1
            stretch * 10_000
        }
    }

    fun release(id: String, device: String): Boolean {
        if (offline) return false
        log += "release $id"
        val recording = recordings[id]
        if (recording?.writer == device && !recording.ended) recording.released = true
        return answered()
    }

    private fun answered(): Boolean = if (answersLost > 0) false.also { answersLost -= 1 } else true

    /** What the server calls [recording] to the one that sends to it. */
    private fun word(recording: Recording, device: String) = when {
        recording.ended -> "ended"
        recording.writer != device -> "continued_elsewhere"
        recording.pieces.size >= longest -> "full"
        else -> "open"
    }

    /** `POST …/audio-chunk`. */
    fun upload(request: ChunkUploader.UploadRequest): ChunkUploader.UploadAnswer {
        if (offline) throw IOException("no connection")
        val id = request.url.substringBeforeLast("/").substringAfterLast("/")
        val sent = Multipart.unpack(request.body)!!
        val number = sent.fields.getValue("chunk_index").toInt()
        val device = sent.fields.getValue("device_key")
        log += "chunk $id $number"
        val digest = Multipart.digest(sent.data)
        if (sent.fields["sha256"] != digest) return answer(400, """{"error":"Not the audio it names","code":"digest_mismatch"}""")
        val recording = recordings[id] ?: return answer(404, """{"error":"Session not found","code":"session_unknown"}""")
        if (recording.discardedBy == device) return answer(404, """{"error":"Discarded","code":"session_discarded"}""")
        val own = recordings.values.lastOrNull { it.made === recording && !it.ended }
        val had = listOfNotNull(recording, own).firstOrNull { it.pieces[number] == digest }
        val full = recording.pieces.size >= longest
        val place = had ?: when {
            !recording.ended && !full && number !in recording.pieces -> recording
            else -> own ?: Recording("$id-own", recording.writer, recording).also { recordings[it.id] = it }
        }
        place.pieces[number] = digest
        val word = word(recording, device)
        val message = when {
            place !== recording -> if (word == "full") FULL_MOVED else MOVED
            word == "full" -> FULL
            word == "continued_elsewhere" -> CONTINUED
            word == "ended" -> ENDED
            else -> null
        }
        if (!answered()) throw IOException("the answer was lost")
        return answer(
            if (had != null) 200 else 202,
            """{"chunk_index":$number,"status":"stored","sha256":"$digest","session_id":"${place.id}","recording":"$word"""" +
                (message?.let { ""","message":"$it"""" } ?: "") + "}",
        )
    }

    private fun answer(status: Int, body: String) = ChunkUploader.UploadAnswer(status, body.toByteArray())
}
