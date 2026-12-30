package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.LooreJson
import org.loore.core.json.obj
import org.loore.core.json.string
import kotlin.math.roundToInt

/**
 * The live transcription of a call: a connection from the phone straight to the
 * service, opened with a short-lived secret Loore's server made (the web's
 * `call/transcriber.js`). Sound goes in, words come out, per segment
 * ([CallEngine]). The sound of a segment is kept until its final words are in:
 * when the connection breaks, a new one is opened with a fresh secret and gets
 * it again, so nothing spoken is lost.
 *
 * [dispatch] takes [CallEvent.Words], [CallEvent.Offline] and [CallEvent.Online], that one
 * also for the first connection. Before [ready] nothing is opened, and the sound is kept.
 */
class CallTranscriber(
    private val time: CallTime,
    ready: CallLater<Boolean>,
    private val getSecret: ((CallSecret?) -> Unit) -> Unit,
    private val openSocket: (CallSecret) -> CallSocket,
    private val dispatch: (CallEvent) -> Unit,
) {
    private class Segment(val number: Int) {
        val sound = ArrayList<ShortArray>()
        var samples = 0
        var itemId: String? = null
        var text = ""
        var shown = ""
        var committed = false
        var committedAt: Double? = null
        var unanswered = 0
    }

    private class Secret(val value: CallSecret, val since: Double) {
        var failed = 0
    }

    private class Attempt {
        var isCancelled = false
        var timer: CallTimer? = null
        var socket: CallSocket? = null
        var secret: Secret? = null
    }

    private var socket: CallSocket? = null // the one in use
    private var opening: Attempt? = null
    private var openedAt = 0.0
    private var isOffline = false
    private var failures = 0
    private var timer: CallTimer? = null
    private var isClosed = false
    private var kept: Secret? = null

    private var current = 1
    private val segments = ArrayList<Segment>() // those without their final words, in order
    private var sent = 0L // samples, for the bill

    private var isReady = false
    private var isFirst = true

    init {
        ready.then {
            isReady = it
            connect()
        }
    }

    // Sending

    private fun send(message: JsonObject) {
        socket?.send(message.toString())
    }

    private fun sendSound(samples: ShortArray) {
        // Pieces of at most a second: a kept sentence is several.
        for (start in samples.indices step CallVoice.RATE) {
            val end = minOf(start + CallVoice.RATE, samples.size)
            sent += end - start
            send(
                buildJsonObject {
                    put("type", "input_audio_buffer.append")
                    put("audio", CallPcm.base64(samples, start, end))
                },
            )
        }
    }

    private fun sendCommit(segment: Segment) {
        if (segment.samples < SHORTEST) sendSound(ShortArray(SHORTEST - segment.samples))
        send(buildJsonObject { put("type", "input_audio_buffer.commit") })
        segment.committedAt = time.now
    }

    // What comes back

    private fun finished(segment: Segment, text: String, lost: Boolean = false) {
        segments.removeAll { it === segment }
        dispatch(CallEvent.Words(segment.number, text, final = true, lost = lost))
    }

    /**
     * What was kept is sent at once, and understood one after another, about four times as
     * fast as it was spoken: those that wait for their turn, and the rest of this one, are not
     * late while words come.
     */
    private fun goesOn(segment: Segment) {
        for (s in segments) if (s.number >= segment.number && s.committedAt != null) s.committedAt = time.now
    }

    /** The service names a segment by its own id, in the order they were sent. */
    private fun segmentOf(itemId: String?): Segment? {
        if (itemId != null) segments.firstOrNull { it.itemId == itemId }?.let { return it }
        return segments.firstOrNull { it.itemId == null }?.also { it.itemId = itemId }
    }

    private fun parsed(message: String): JsonObject? = runCatching { LooreJson.parseObject(message) }.getOrNull()

    private fun take(message: String) {
        val json = parsed(message) ?: return
        val type = json.string("type") ?: ""
        val item = json.string("item_id")
        when {
            type == "input_audio_buffer.committed" -> segmentOf(item)
            type.endsWith("input_audio_transcription.delta") -> {
                val segment = segmentOf(item) ?: return
                goesOn(segment)
                segment.text += json.string("delta") ?: ""
                // Sent again after a break, a segment's words begin anew: what was
                // understood before stays until there is more.
                if (segment.text.length > segment.shown.length) {
                    segment.shown = segment.text
                    dispatch(CallEvent.Words(segment.number, CallWords.trimmed(segment.text)))
                }
            }
            type.endsWith("input_audio_transcription.completed") -> {
                val segment = segmentOf(item) ?: return
                goesOn(segment)
                finished(segment, CallWords.trimmed(json.string("transcript") ?: ""))
            }
            type.endsWith("input_audio_transcription.failed") -> {
                val segment = segmentOf(item) ?: return
                finished(segment, CallWords.trimmed(segment.shown), lost = true)
            }
            type == "error" && json.obj("error")?.string("code") == "input_audio_buffer_commit_empty" -> {
                finished(segments.firstOrNull { it.committed && it.itemId == null } ?: return, "")
            }
        }
    }

    // The connection

    private fun drop(which: CallSocket?) {
        which?.onMessage = null
        which?.onClose = null
        which?.close()
    }

    private fun goOffline() {
        if (isOffline || isClosed) return
        isOffline = true
        dispatch(CallEvent.Offline())
    }

    private fun change(next: CallSocket) {
        drop(socket)
        socket = next
        opening = null
        openedAt = time.now
        for (segment in segments.toList()) {
            segment.itemId = null
            segment.text = ""
            sendSound(CallPcm.joined(segment.sound))
            if (segment.committed) sendCommit(segment)
        }
        if (isFirst || isOffline) dispatch(CallEvent.Online)
        isFirst = false
        isOffline = false
    }

    private fun retry() {
        if (isClosed || timer != null || opening != null) return
        val wait = RETRY_WAITS[minOf(failures, RETRY_WAITS.size - 1)]
        failures += 1
        timer = time.after(wait) {
            timer = null
            connect()
        }
    }

    private fun broken() {
        if (time.now - openedAt > GOOD_AFTER_MS) failures = 0
        drop(socket)
        socket = null
        goOffline()
        retry()
    }

    private fun giveUp(attempt: Attempt) {
        if (opening !== attempt) return
        attempt.isCancelled = true
        attempt.timer?.cancel()
        drop(attempt.socket)
        attempt.secret?.let { it.failed += 1 }
        opening = null
        if (socket == null) {
            goOffline()
            retry()
        } else {
            // The new one for the old: tried again in a minute.
            openedAt = time.now - RENEW_AFTER_MS + 60_000
        }
    }

    private fun connect() {
        if (isClosed || opening != null || !isReady) return
        val attempt = Attempt()
        opening = attempt
        attempt.timer = time.after(OPEN_TIMEOUT_MS) { giveUp(attempt) }
        val kept = kept
        if (kept != null && kept.failed < SECRET_TRIES && time.now - kept.since <= SECRET_LASTS_MS) {
            open(attempt, kept)
            return
        }
        val since = time.now
        getSecret { value ->
            if (value == null) {
                giveUp(attempt)
            } else {
                val fresh = Secret(value, value.since ?: since)
                this.kept = fresh
                open(attempt, fresh)
            }
        }
    }

    private fun open(attempt: Attempt, secret: Secret) {
        if (attempt.isCancelled || isClosed) return
        attempt.secret = secret
        val next = openSocket(secret.value)
        attempt.socket = next
        // The service greets a connection it takes (session.created). One that
        // opens and is closed without a word was refused.
        next.onMessage = greeting@{ data ->
            if (attempt.isCancelled || isClosed) return@greeting drop(next)
            if (parsed(data)?.string("type") == "error") return@greeting giveUp(attempt)
            attempt.timer?.cancel()
            secret.failed = 0
            next.onMessage = ::take
            next.onClose = {
                if (socket === next) {
                    socket = null
                    broken()
                }
            }
            change(next)
        }
        next.onClose = { giveUp(attempt) }
    }

    private val isOpen: Boolean get() = socket?.isOpen ?: false

    /**
     * The phone says the network is gone or back: no need to wait for the
     * connection to notice.
     */
    fun networkLost() {
        if (socket != null) broken()
    }

    fun networkBack() {
        if (isClosed || isOpen) return
        timer?.cancel()
        timer = null
        connect()
    }

    /**
     * The phone went from one network to another (from Wi-Fi to the mobile one):
     * the connection belongs to the old one and will fall silent. A new one is
     * opened beside it, and gets the sound that has no words yet.
     */
    fun networkChanged() {
        if (isClosed) return
        timer?.cancel()
        timer = null
        connect()
    }

    // The sound

    /**
     * Before the current segment's own sound: `samples`, sent before already,
     * once more, so that both are understood as one.
     */
    fun again(number: Int, samples: ShortArray) {
        if (isClosed || number != current || segments.any { it.number == number }) return
        append(samples)
        append(ShortArray(PAUSE))
    }

    /** More of the current segment's sound. */
    fun append(samples: ShortArray) {
        if (isClosed) return
        val segment = segments.firstOrNull { it.number == current } ?: Segment(current).also { segments += it }
        segment.sound += samples
        segment.samples += samples.size
        if (isOpen) sendSound(samples)
    }

    /** The segment is complete: its final words, please. */
    fun commit(number: Int) {
        if (isClosed || number != current) return
        current += 1
        val segment = segments.firstOrNull { it.number == number }
        if (segment == null) {
            dispatch(CallEvent.Words(number, "", final = true))
            return
        }
        segment.committed = true
        if (isOpen) sendCommit(segment)
    }

    /** Called several times a second. */
    fun tick() {
        if (isClosed || !isOpen) return
        val late = segments.filter { s -> s.committedAt?.let { time.now - it > NO_ANSWER_MS } ?: false }
        if (late.isNotEmpty()) {
            segments.forEach { it.committedAt = null }
            broken()
            for (segment in late) {
                segment.unanswered += 1
                if (segment.unanswered >= UNANSWERED) finished(segment, CallWords.trimmed(segment.shown), lost = true)
            }
        } else if (opening == null && segments.isEmpty() && time.now - openedAt > RENEW_AFTER_MS) {
            connect()
        }
    }

    /** The seconds of sound sent since the last time this was asked. */
    fun takeSeconds(): Double {
        val seconds = sent.toDouble() / CallVoice.RATE
        sent = 0
        return (seconds * 10).roundToInt() / 10.0
    }

    fun close() {
        isClosed = true
        timer?.cancel()
        opening?.let {
            it.isCancelled = true
            it.timer?.cancel()
            drop(it.socket)
        }
        opening = null
        drop(socket)
        socket = null
        segments.clear()
    }

    private companion object {
        /** Between a sound that is sent again and the new one. */
        const val PAUSE = CallVoice.RATE / 10

        /** The service takes no less than 0.1 s. */
        const val SHORTEST = CallVoice.RATE / 10

        // INTRODUCED HEURISTICS (the web's, explained there).
        const val NO_ANSWER_MS = 6000.0
        const val UNANSWERED = 2
        const val OPEN_TIMEOUT_MS = 10_000.0
        const val RENEW_AFTER_MS = 50.0 * 60 * 1000
        const val SECRET_LASTS_MS = 4.0 * 60 * 1000
        const val SECRET_TRIES = 3
        val RETRY_WAITS = doubleArrayOf(0.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 15_000.0, 30_000.0, 60_000.0)
        const val GOOD_AFTER_MS = 30.0 * 1000
    }
}
