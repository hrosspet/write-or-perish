package org.loore.core.call

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.string
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64
import java.util.Locale
import java.util.TreeMap
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.ln1p
import kotlin.math.sin
import kotlin.math.sqrt

/** Time that passes only when the test says so. */
class SimulatedTime : CallTime {
    private class Waiting(val at: Double, val timer: CallTimer, val then: () -> Unit)

    override var now = 1.8e12
        private set
    private val waiting = ArrayList<Waiting>() // the next one last

    override fun after(ms: Double, then: () -> Unit): CallTimer {
        val next = Waiting(now + maxOf(0.0, ms), CallTimer(), then)
        // From the end: most of them are soon.
        var i = waiting.size
        while (i > 0 && waiting[i - 1].at <= next.at) i -= 1
        waiting.add(i, next)
        return next.timer
    }

    fun pass(ms: Double) {
        val until = now + ms
        while (true) {
            val next = waiting.lastOrNull()?.takeIf { it.at <= until } ?: break
            waiting.removeAt(waiting.size - 1)
            now = maxOf(now, next.at)
            if (!next.timer.isCancelled) next.then()
        }
        now = until
    }
}

/**
 * A whole call without a phone: the app's side as it is (session, engine,
 * transcriber, recordings, server) against a simulated person, microphone,
 * recording that runs along, transcription, Loore server and loudspeaker, with
 * everything that can break.
 * The web's `call/simulation.js`, with a phone's own troubles beside (as in the
 * iPhone's `CallSimulation.swift`): another network, and a microphone that goes
 * away. Every spoken word carries its number in its sound, so that each can be
 * looked for in the thread afterwards.
 */
class CallSimulation(seed: Int, private val options: Options = Options()) {
    data class Options(
        /**
         * Not: a few words now and then, whatever Loore does. True: whole
         * sentences with breaths in them, the next ones after Loore has answered.
         */
        val conversation: Boolean = false,
        val transcriptionFails: Boolean = true,
        val networkFails: Boolean = true,
        val mutes: Boolean = true,
        /** The phone changes its network, and a phone call takes the microphone. */
        val phoneTroubles: Boolean = true,
        val leaves: Boolean = false, // the call ends because its screen goes
        val listening: Double = 0.15,
        val untilStop: Double = 0.1, // of these: that it was asked to only listen
        /** From here on an answer says that the live time is used up. */
        val limitAfterMs: Double? = null,
        val failed: Double = 0.08,
        val lateFinal: Double = 0.05,
    )

    class Result(
        val problems: List<String>, val log: List<String>, val waits: List<Double>, val turns: Int, val dropped: Int,
        val over: List<CallOutcome>,
    )

    // Chance, always the same for the same seed

    private var seed: Int = seed * 7919 + 13
    private fun random(): Double {
        seed += 0x6D2B79F5
        var t = (seed xor (seed ushr 15)) * (1 or seed)
        t = (t + ((t xor (t ushr 7)) * (61 or t))) xor t
        return (t xor (t ushr 14)).toUInt().toDouble() / 4294967296.0
    }

    private fun between(a: Double, b: Double) = a + random() * (b - a)
    private fun chance(share: Double) = random() < share
    private fun upTo(n: Int) = (random() * n).toInt()

    // Words

    private class Word(val id: Int, val from: Double, val first: Boolean, val last: Boolean) {
        var frames = 0
    }

    private class Heard(val id: Int) {
        var frames = 0
        var end = 0
    }

    // The transcription, with the times measured with the real model

    /**
     * It understands 3.7 times as fast as people speak, from 0.5 s after a
     * segment's first sound. A word is written when the next one was heard; the
     * last one, with its full stop, only after the commit.
     */
    private class Item(val id: String, val startsAt: Double) {
        val pieces = ArrayList<ShortArray>()
        var size = 0
        var understood = 0.0
        var told = 0
        var committedAt: Double? = null
        var falseStop: Boolean? = null
        var timer: CallTimer? = null
        val sound: ShortArray get() = CallPcm.joined(pieces)
    }

    private inner class Socket : CallSocket {
        override var onMessage: ((String) -> Unit)? = null
        override var onClose: (() -> Unit)? = null
        override var isOpen = false
        private var isClosed = false
        var isDead = serviceIsSilent
        var item: Item? = null

        init {
            sockets += this
            time.after(between(80.0, 400.0)) {
                if (isClosed || isDead) return@after
                if (serviceIsSilent) {
                    isDead = true
                } else if (!serviceIsUp) {
                    lose()
                } else {
                    isOpen = true
                    say { put("type", "session.created") }
                }
            }
        }

        fun say(message: JsonObjectBuilder.() -> Unit) {
            if (isOpen && !isDead) onMessage?.invoke(buildJsonObject(message).toString())
        }

        fun lose() {
            if (isClosed) return
            val told = onClose
            close()
            told?.invoke()
        }

        override fun close() {
            isClosed = true
            isOpen = false
            sockets.removeAll { it === this }
        }

        override fun send(message: String) {
            val json = LooreJson.parseObject(message)
            when (json.string("type")) {
                "input_audio_buffer.append" -> append(samples(Base64.getDecoder().decode(json.string("audio"))), this)
                "input_audio_buffer.commit" -> commit(this)
            }
        }
    }

    private val sockets = ArrayList<Socket>()
    private var serviceIsUp = true
    private var serviceIsSilent = false
    private var items = 0

    private fun append(audio: ShortArray, socket: Socket) {
        if (socket.isDead) return
        val item = socket.item ?: Item("i${++items}", time.now + 500).also { new ->
            socket.item = new
            new.timer = time.every(50.0) { understand(new, socket) }
        }
        item.pieces += audio
        item.size += audio.size
    }

    private fun commit(socket: Socket) {
        if (socket.isDead) return
        val item = socket.item
        if (item == null) {
            time.after(50.0) {
                socket.say {
                    put("type", "error")
                    putJsonObject("error") { put("code", "input_audio_buffer_commit_empty") }
                }
            }
            return
        }
        socket.item = null
        item.committedAt =
            time.now + between(250.0, 350.0) + (if (chance(options.lateFinal)) between(1500.0, 5000.0) else 0.0)
        socket.say {
            put("type", "input_audio_buffer.committed")
            put("item_id", item.id)
        }
    }

    private fun understand(item: Item, socket: Socket) {
        if (!socket.isOpen || socket.isDead) {
            item.timer?.cancel()
            return
        }
        if (time.now < item.startsAt) return
        item.understood = minOf(item.size.toDouble(), item.understood + 3.7 * RATE * 0.05)
        val words = words(item.sound)
        val isDone = item.committedAt?.let { time.now >= it && item.understood == item.size.toDouble() } ?: false
        val ready = if (isDone) words.size else words.dropLast(1).count { it.end + 0.25 * RATE <= item.understood }
        val text = words.mapIndexed { i, heard ->
            val word = spoken[heard.id - 1]
            val stop = word.last || (i == words.size - 1 && item.falseStop == true)
            (if (i == 0 && !word.first) "xe${heard.id}" else name(heard.id)) + if (stop) "." else ""
        }
        while (item.told < ready) {
            socket.say {
                put("type", "conversation.item.input_audio_transcription.delta")
                put("item_id", item.id)
                put("delta", (if (item.told > 0) " " else "") + text[item.told])
            }
            item.told += 1
        }
        if (item.committedAt == null && item.falseStop == null) item.falseStop = chance(0.6)
        if (!isDone) return
        item.timer?.cancel()
        time.after(between(250.0, 450.0)) {
            note("HEARD", "${item.id} ${text.joinToString(" ")}")
            socket.say {
                put("type", "conversation.item.input_audio_transcription.completed")
                put("item_id", item.id)
                put("transcript", text.joinToString(" "))
            }
        }
    }

    // Loore's server

    /** Deaf: it does what it is asked, and its answer is lost. */
    private enum class ServerIs { UP, GONE, HANGS, BROKEN, DEAF }

    private class Entry(val id: Int, var text: String, val parent: Int?, var waits: Boolean = false)

    private class Reply(val id: Int, val entryId: Int) {
        val events = ArrayList<Pair<String, String>>()
        val streams = ArrayList<Stream>()
        var isStopped = false
        var isDone = false

        /** Stopped before anything of it was heard. */
        var isUnheard = false
    }

    /** The recording that runs along, as the server has it: its chunks, and the entry it belongs to. */
    private class Running {
        var status = "recording"
        val chunks = TreeMap<Int, List<Int>>()
        var gone = 0
        var link: Int? = null
        var parent: Int? = 5

        fun take(index: Int, words: List<Int>) {
            if (status == "recording" && index >= gone) chunks[index] = words
        }
    }

    private class Stream(val news: (CallStreamNews) -> Unit) : CallStream {
        var told = 0
        var isOpen = false
        var isOver = false
        override fun cancel() {
            isOver = true
        }

        fun lose(refused: Boolean) {
            if (isOver) return
            isOver = true
            news(CallStreamNews.Closed(refused))
        }
    }

    private var serverIs = ServerIs.UP
    private var newest = 100
    private val entries = ArrayList<Entry>()
    private val answers = HashMap<String, JsonObject>()
    private val replies = LinkedHashMap<Int, Reply>()
    private val requests = ArrayList<Pair<Double, String>>()
    private val recording = Running()

    /** The turn that Stop sent, or the recording's own end: no turn comes after it. */
    private var final: String? = null

    private fun newReply(entryId: Int): Int {
        val reply = Reply(++newest, entryId)
        replies[reply.id] = reply
        fun say(type: String, data: JsonObjectBuilder.() -> Unit) {
            if (reply.isStopped) return
            reply.events += type to buildJsonObject(data).toString()
            reply.streams.toList().forEach { flush(it, reply) }
        }
        val kind = random()
        var at = between(900.0, 2200.0)
        if (kind < options.listening) {
            val isUntilStop = chance(options.untilStop)
            time.after(at) { say("listening") { if (isUntilStop) put("until_stop", true) } }
        } else if (kind < options.listening + options.failed) {
            time.after(at) { say("failed") { put("error", "Loore failed here.") } }
        } else {
            val parts = (0..upTo(3)).map { "Reply ${reply.id} part $it says something calm." }
            val text = parts.joinToString(" ")
            time.after(at) { say("text") { put("text", text) } }
            parts.forEachIndexed { index, part ->
                at += between(500.0, 1500.0)
                time.after(at) {
                    say("part") {
                        put("index", index)
                        put("url", "/m/${reply.id}/$index")
                        put("seconds", 2)
                        put("text", part)
                    }
                }
            }
            time.after(at + between(20.0, 300.0)) {
                reply.isDone = !reply.isStopped
                say("done") {
                    put("text", text)
                    put("speech", true)
                }
            }
        }
        return reply.id
    }

    private fun flush(stream: Stream, reply: Reply) {
        while (stream.isOpen && !stream.isOver && serverIs == ServerIs.UP && stream.told < reply.events.size) {
            val (type, data) = reply.events[stream.told]
            stream.told += 1
            stream.news(CallStreamNews.Event(type, data))
        }
    }

    private fun replaceReply(entryId: Int?) =
        replies.values.filter { it.entryId == entryId }.forEach {
            it.isStopped = true
            it.isUnheard = true
        }

    /** What the recording holds, joined with the entry it belongs to (`live_call_turns.words_of_recording`). */
    private fun finalize() {
        if (recording.status != "recording") return
        recording.status = "completed"
        final = "the recording"
        val frames = recording.chunks.values.flatten()
        val heard = frames.distinct().filter { id -> frames.count { it == id } >= HEARD_FRAMES }
        val entry = entries.firstOrNull { it.id == recording.link }
        note("FINALIZED", "entry ${recording.link} parent ${recording.parent} $heard")
        fun write(words: List<Int>, parent: Int?) {
            if (words.isNotEmpty()) entries += Entry(++newest, words.joinToString(" ", transform = ::name), parent)
        }
        if (entry == null) return write(heard, recording.parent)
        val known = numbers(entry.text)
        val answer = replies.values.firstOrNull { it.entryId == entry.id && !it.isStopped }
        if (answer != null && answer.isDone) return write(heard - known.toSet(), answer.id)
        replaceReply(entry.id)
        entry.text = (known.filter { it !in heard } + heard).joinToString(" ", transform = ::name)
        entry.waits = false
    }

    private fun takeTurn(body: JsonObject): JsonObject {
        val text = body.string("text") ?: ""
        val isMissing = body.bool("recording") == true
        val isFinal = body.bool("final") == true
        val replaces = body.int("replaces") ?: body.string("after")?.let { answers[it]?.int("entry_id") }
        val replaced = replaces?.let { id -> entries.firstOrNull { it.id == id } }
        val entry = replaced ?: Entry(++newest, text, body.int("parent_id")).also { entries += it }
        if (replaced != null) {
            replaceReply(entry.id)
            entry.text = text
        }
        if (isMissing) entry.waits = true
        if (body.string("session") != null && recording.status == "recording") {
            recording.link = entry.id
            if (isFinal) recording.status = "completed"
        }
        if (isFinal) final = body.string("key")
        val replyId = if (isMissing) null else newReply(entry.id)
        note("TURN", "${entry.id} reply $replyId $text${if (isMissing) " + recording" else ""}${if (isFinal) " at Stop" else ""}")
        return buildJsonObject {
            put("entry_id", entry.id)
            put("reply_id", replyId)
            if (isFinal) {
                put("closing", isClosing())
                put("aloud", true)
            }
            if (options.limitAfterMs != null && !isFinal && time.now - beganAt > options.limitAfterMs) put("then", "record")
        }
    }

    /** Whether Stop brings Loore's closing turn (`live_call_closing.is_closing`). */
    private fun isClosing() = replies.values.any { reply -> !reply.isUnheard && reply.events.any { it.first == "text" } }
    private var closings = 0

    /** Stop, and nothing is unanswered. */
    private fun takeStop(body: JsonObject): JsonObject {
        final = body.string("key")
        if (recording.status == "recording") recording.status = if (recording.link != null) "completed" else "dropped"
        closings += 1
        val replyId = if (isClosing()) ++newest else null
        note("CLOSES", "$replyId")
        return buildJsonObject {
            put("entry_id", null as Int?)
            put("reply_id", replyId)
            put("closing", replyId != null)
            if (replyId != null) put("aloud", true)
        }
    }

    private fun takeEnd(body: JsonObject): JsonObject {
        val text = body.string("text")
        val isMissing = body.bool("recording") == true
        val isUnsent = text != null || isMissing
        val parent = body.int("parent_id")
        val isThere = recording.status == "recording"
        val isUnheard = body.bool("unheard") == true || entries.isEmpty()
        if (isThere && if (isUnsent) recording.chunks.isNotEmpty() else isUnheard) {
            if (parent != null) recording.parent = parent
            note("END", "the recording is left; $text")
            return buildJsonObject {
                put("entry_id", null as Int?)
                put("recording", true)
            }
        }
        if (isThere && !isUnsent) recording.status = if (recording.link != null) "completed" else "dropped"
        val last = entries.lastOrNull()
        val id = when {
            !isUnsent -> null
            last != null && last.text == text && last.parent == parent -> last.id
            else -> Entry(++newest, text ?: "", parent, waits = isMissing).also { entries += it }.id
        }
        if (isThere && isUnsent) recording.link = id
        note("END", "$id $text${if (isMissing) " + recording" else ""} under $parent")
        return buildJsonObject { put("entry_id", id) }
    }

    private fun answer(path: String, body: JsonObject): CallAnswer {
        val key = body.string("key") ?: ""
        answers[key]?.let { return CallAnswer.Ok(it) }
        val answer = when (path) {
            CallPath.SECRET -> return CallAnswer.Ok(
                buildJsonObject {
                    put("value", "s")
                    put("url", "wss://x")
                },
            )
            CallPath.TURN -> {
                val hasWords = !body.string("text").isNullOrEmpty() || body["recording"] != null
                if (!hasWords && body.bool("final") != true) {
                    return failed(400) {
                        put("error", "There are no words.")
                        put("code", "empty")
                    }
                }
                if (final != null) return failed(404) { put("code", "call_over") }
                if (hasWords) takeTurn(body) else takeStop(body)
            }
            CallPath.STOP -> {
                replies[body.int("reply_id")]?.let {
                    it.isStopped = true
                    it.isUnheard = body.int("heard") == 0
                }
                JsonObject(emptyMap())
            }
            CallPath.RECORDING -> {
                if (recording.status != "recording") return failed(404)
                val before = body.int("before") ?: 0
                recording.gone = maxOf(recording.gone, before)
                recording.chunks.headMap(before).clear()
                recording.parent = body.int("parent_id")
                if (recording.link == body.int("entry_id")) recording.link = null
                note("LETS GO", "before $before of ${body.int("entry_id")}")
                JsonObject(emptyMap())
            }
            CallPath.END -> takeEnd(body)
            else -> JsonObject(emptyMap())
        }
        if (key.isNotEmpty()) answers[key] = answer
        return CallAnswer.Ok(answer)
    }

    private fun failed(status: Int?, body: JsonObjectBuilder.() -> Unit = {}) =
        CallAnswer.Failed(CallFailure(status, buildJsonObject(body)))

    /** The network between the app and the two servers. */
    private val network = object : CallNetwork {
        private fun isBroken(timeoutMs: Double, done: (CallAnswer) -> Unit): Boolean {
            when (serverIs) {
                ServerIs.UP, ServerIs.DEAF -> return false
                ServerIs.GONE -> time.after(between(5.0, 200.0)) { done(failed(null)) }
                ServerIs.HANGS -> time.after(timeoutMs) { done(failed(null)) }
                ServerIs.BROKEN -> time.after(between(20.0, 200.0)) { done(failed(502)) }
            }
            return true
        }

        override fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit) {
            requests += time.now to path
            if (isBroken(minOf(timeoutMs, 20_000).toDouble(), done)) return
            val ms = between(60.0, 500.0)
            val answer = answer(path, body)
            respond(ms, answer, done)
        }

        private fun respond(ms: Double, answer: CallAnswer, done: (CallAnswer) -> Unit) {
            time.after(ms) { done(if (serverIs == ServerIs.DEAF) failed(null) else answer) }
        }

        override fun upload(upload: CallUpload, done: (CallAnswer) -> Unit) {
            requests += time.now to "recording"
            if (isBroken(15_000.0, done)) return
            if (!upload.transcribe) {
                respond(300.0, CallAnswer.Ok(buildJsonObject { put("entry_id", upload.entryId) }), done)
                return
            }
            val text = words(samples(upload.file.copyOfRange(44, upload.file.size))).joinToString(" ") { name(it.id) }
            val entry = entries.firstOrNull { it.id == upload.entryId }
            if (text.isEmpty() || entry == null) {
                time.after(1000.0) {
                    done(
                        failed(422) {
                            put("error", "No words here.")
                            put("entry_id", upload.entryId)
                            put("code", "no_words")
                        },
                    )
                }
                return
            }
            // What the entry says that is not in the recording stays before it.
            val heard = numbers(text)
            val stays = numbers(entry.text).filter { it !in heard }
            if (entry.waits) {
                entry.text = (stays.map(::name) + text).joinToString(" ")
                entry.waits = false
            }
            val started = replies.values.firstOrNull { it.entryId == upload.entryId && !it.isStopped }?.id
            val replyId = if (upload.reply) started ?: if (final != null) null else newReply(upload.entryId) else null
            note("TRANSCRIBED", "${upload.entryId} $text")
            val answer = buildJsonObject {
                put("entry_id", upload.entryId)
                put("text", text)
                put("reply_id", replyId)
            }
            respond(between(1000.0, 3000.0), CallAnswer.Ok(answer), done)
        }

        override fun follow(replyId: Int, news: (CallStreamNews) -> Unit): CallStream {
            val stream = Stream(news)
            time.after(if (serverIs == ServerIs.UP) 50.0 else 100.0) {
                if (stream.isOver) return@after
                if (serverIs != ServerIs.UP) return@after stream.lose(refused = serverIs == ServerIs.BROKEN)
                stream.isOpen = true
                news(CallStreamNews.Open)
                val reply = replies[replyId] ?: return@after
                reply.streams += stream
                flush(stream, reply)
            }
            return stream
        }

        override fun socket(url: String, secret: String): CallSocket = Socket()
    }

    // The loudspeaker

    private class Part(val length: Double) {
        var isReady = false
    }

    private class Sound(val id: Int) {
        val parts = ArrayList<Part?>()
        var isBegun = false
        var isOut = false
        var isHeld = false
        var part = 0
        var at = 0.0
    }

    private inner class Player : CallVoicePlaying {
        override var onSounding: ((Int) -> Unit)? = null
        override var onHeard: ((Int, Int) -> Unit)? = null
        private var sound: Sound? = null
        var endedAt = 0.0

        override fun load(replyId: Int, index: Int, url: String) {
            val sound = sound?.takeIf { it.id == replyId } ?: Sound(replyId)
            this.sound = sound
            while (sound.parts.size <= index) sound.parts += null
            val part = Part(between(1500.0, 3500.0))
            sound.parts[index] = part
            time.after(between(60.0, 300.0)) { part.isReady = true }
        }

        override fun begin(replyId: Int) {
            val sound = sound ?: return
            if (sound.id != replyId || sound.isBegun) return
            sound.isBegun = true
            begins += time.now
            note("BEGIN", "$replyId")
        }

        fun step() {
            val sound = sound ?: return
            if (!sound.isBegun || sound.isHeld) return
            val part = sound.parts.getOrNull(sound.part)?.takeIf { it.isReady } ?: return
            if (!sound.isOut) {
                sound.isOut = true
                onSounding?.invoke(sound.id)
            }
            endedAt = time.now
            sound.at += CallVoice.FRAME_MS
            if (sound.at < part.length) return
            sound.part += 1
            sound.at = 0.0
            onHeard?.invoke(sound.id, sound.part - 1)
        }

        override fun quieter() = Unit
        override fun hold() {
            sound?.let { if (it.isOut) it.isHeld = true }
        }

        override fun louder() {
            val sound = sound?.takeIf { it.isHeld } ?: return
            sound.isHeld = false
            sound.at = maxOf(0.0, sound.at - 600)
        }

        override fun silence() {
            sound = null
        }

        override fun position(): CallPosition? {
            val sound = sound?.takeIf { it.isOut } ?: return null
            val part = sound.parts.getOrNull(sound.part)
            return CallPosition(minOf(sound.part, sound.parts.size - 1), part?.let { sound.at / it.length } ?: 1.0)
        }

        override val isSounding: Boolean get() = sound?.isOut ?: false
        override fun latest(count: Int) = FloatArray(0)
        override fun close() = silence()
    }

    // The recording that runs along

    /**
     * As the app has it: its chunks go out until the server has them, and a cut
     * begins a new one. It hears what the microphone hears, before the call does.
     */
    private inner class Tape : CallAlong {
        var isOn = true
            private set
        private var words = ArrayList<Int>()
        private var next = 0
        private var since = 0.0
        private var onTheWay = 0
        private val failed = ArrayList<Pair<Int, List<Int>>>()
        private val waiting = ArrayList<() -> Unit>()

        override val sessionId = "rec"

        fun hear(word: Int?) {
            if (!isOn) return
            if (word != null) words += word
            since += CallVoice.FRAME_MS
            if (since >= CHUNK_MS) cut()
        }

        private fun cut() {
            if (since > 0) {
                onTheWay += 1
                upload(next, words, 0)
                next += 1
            }
            words = ArrayList()
            since = 0.0
        }

        private fun upload(index: Int, words: List<Int>, i: Int) {
            val isHeard = serverIs == ServerIs.UP || serverIs == ServerIs.DEAF
            time.after(if (isHeard) between(100.0, 500.0) else 200.0) {
                if (isHeard) recording.take(index, words)
                when {
                    isHeard && serverIs == ServerIs.UP -> arrived()
                    i < UPLOAD_AGAIN_MS.size -> time.after(UPLOAD_AGAIN_MS[i]) { upload(index, words, i + 1) }
                    else -> {
                        failed += index to words
                        arrived()
                    }
                }
            }
        }

        private fun arrived() {
            onTheWay -= 1
            if (onTheWay > 0) return
            waiting.toList().also { waiting.clear() }.forEach { it() }
        }

        /** The network is back. */
        fun tryAgain() = failed.toList().also { failed.clear() }.forEach { (index, words) ->
            onTheWay += 1
            upload(index, words, 0)
        }

        override fun next(): Int {
            cut()
            return next
        }

        override fun stop(saved: () -> Unit) {
            if (isOn) cut()
            isOn = false
            if (onTheWay == 0) saved() else waiting += saved
        }

        override fun answered(before: Int) = Unit
        override fun left() = note("LEFT")
        override fun discard() {
            note("DISCARDED")
            recording.status = "dropped"
        }
    }

    // The call

    val time = SimulatedTime()
    private val beganAt = time.now
    private val log = ArrayList<String>()
    private val spoken = ArrayList<Word>()
    private val begins = ArrayList<Double>()
    private val tape = Tape()

    private fun note(what: String, data: String = "") {
        log += String.format(Locale.US, "%.2f %s %s", (time.now - beganAt) / 1000, what, data)
    }

    private fun say(start: Double, count: Int, isSentence: Boolean, pauseAfter: (Int) -> Double): Double {
        var from = start
        for (i in 0 until count) {
            spoken += Word(spoken.size + 1, from, first = i == 0, last = isSentence && i == count - 1)
            from += WORD_MS + if (i < count - 1) pauseAfter(i) else 0.0
        }
        return from
    }

    private fun about(middle: Double, spread: Double) =
        middle * exp(spread * sqrt(-2 * ln1p(-random())) * cos(2 * PI * random()))

    private class Exchange(val from: Double, val until: Double)

    private fun sayExchange(at: Double): Exchange {
        var from = at
        val sentences = 1 + upTo(4)
        for (i in 0 until sentences) {
            val count = 5 + upTo(9)
            val breath = if (chance(0.35)) 1 + upTo(count - 2) else -1
            from = say(from, count, isSentence = true) { if (it == breath) about(600.0, 0.4).coerceIn(300.0, 1300.0) else 40.0 }
            if (i < sentences - 1) from += about(700.0, 0.45).coerceIn(300.0, 2000.0)
        }
        return Exchange(at, from)
    }

    private fun service(up: Boolean, silent: Boolean) {
        note("TRANSCRIPTION", if (silent) "silent" else if (up) "up" else "closes")
        serviceIsUp = up
        serviceIsSilent = silent
        if (silent) sockets.forEach { it.isDead = true } else if (!up) sockets.toList().forEach { it.lose() }
    }

    private fun server(how: ServerIs) {
        note("SERVER", how.name)
        serverIs = how
        if (how == ServerIs.UP) return tape.tryAgain()
        for (reply in replies.values.toList()) {
            val streams = reply.streams.toList()
            reply.streams.clear()
            streams.forEach { it.lose(refused = false) }
        }
    }

    fun run(): Result {
        val plan = ArrayList<Pair<Double, () -> Unit>>()
        val exchanges = ArrayList<Exchange>()
        var endAt = Double.POSITIVE_INFINITY
        if (options.conversation) {
            exchanges += sayExchange(800.0)
        } else {
            var at = 600.0
            repeat(2 + upTo(6)) {
                at = say(at, 1 + upTo(6), isSentence = chance(0.5)) { if (chance(0.15)) between(150.0, 550.0) else 40.0 }
                at += if (chance(0.5)) between(400.0, 3000.0) else between(3000.0, 11_000.0)
            }
            val until = spoken.last().from + WORD_MS
            endAt = if (chance(0.35)) between(until * 0.3, until) else until + between(0.0, 9000.0)
        }

        fun breaks(kinds: List<() -> Unit>, up: () -> Unit) {
            val last = minOf(endAt, 60_000.0) + 5000
            var at = between(0.0, 15_000.0)
            while (at < last) {
                val ms = if (chance(0.5)) between(200.0, 3000.0) else between(3000.0, 25_000.0)
                plan += at to kinds[upTo(kinds.size)]
                plan += at + ms to up
                at += ms + between(3000.0, 30_000.0)
            }
        }
        if (options.transcriptionFails && chance(0.6)) {
            breaks(listOf({ service(false, false) }, { service(true, true) })) { service(true, false) }
        }
        if (options.networkFails && chance(0.5)) {
            breaks(
                listOf(ServerIs.GONE, ServerIs.HANGS, ServerIs.BROKEN, ServerIs.DEAF).map { how -> { server(how) } },
            ) { server(ServerIs.UP) }
        }

        val outcomes = ArrayList<CallOutcome>()
        var isMicrophoneOn = true
        var isMuted = false
        var isTaken = false // a phone call has the microphone
        var isEnded = false
        var isAlone = false // the recording goes on without the call
        val player = Player()

        // The app around the call: the usual Stop of a recording.
        fun stopRecording() {
            isAlone = false
            isMicrophoneOn = false
            note("FINALIZES")
            tape.stop {
                requests += time.now to "finalize"
                if (serverIs == ServerIs.UP || serverIs == ServerIs.DEAF) finalize()
            }
        }
        var state = ""
        val session = CallSession(
            time = time, network = network, server = CallServer(network, time), along = tape,
            queue = CallRecordingQueue(network, time), player = player, timing = CallTiming(time) { _, _ -> },
            starting = CallLater(kotlin.Result.success(CallStart("c", CallSecret("s", "wss://x")))), nodeId = 5, callKey = "k",
            onView = { view ->
                val next = view.state.raw + (view.note?.let { " (${it.take(30)})" } ?: "")
                if (next != state) note("state", next)
                state = next
            },
            onOver = {
                outcomes += it
                note("OVER", "$it")
                val how = it.how
                if (how is CallOver.Recording) if (how.why == CallAlone.FINALIZE) stopRecording() else isAlone = true
            },
        )
        session.onDeaf = { isMicrophoneOn = false }

        if (options.mutes && !options.conversation && chance(0.3)) {
            val at = between(0.0, endAt)
            plan += at to {
                isMuted = true
                note("MUTES")
                session.mute(true)
            }
            plan += at + between(500.0, 5000.0) to {
                isMuted = false
                note("UNMUTES")
                session.mute(false)
            }
        }
        if (options.phoneTroubles && !options.conversation) {
            if (chance(0.3)) {
                plan += between(0.0, endAt) to {
                    note("OTHER NETWORK")
                    session.networkChanged()
                }
            }
            if (chance(0.2)) {
                val at = between(0.0, endAt)
                plan += at to {
                    isTaken = true
                    note("PHONE CALL")
                    session.microphoneLost()
                }
                plan += at + between(2000.0, 12_000.0) to {
                    isTaken = false
                    note("PHONE CALL OVER")
                    session.microphoneBack()
                }
            }
        }

        var t = 0.0
        while (t < endAt + 9000) {
            for ((at, what) in plan) if (at > t - CallVoice.FRAME_MS && at <= t) what()
            if (options.conversation && !isEnded && t >= exchanges.last().until + 1000) {
                // The next exchange, when Loore has answered (or nothing comes).
                val until = exchanges.last().until
                val answered = begins.lastOrNull { it - beganAt > until }
                val isDone = answered?.let { time.now - maxOf(it, player.endedAt) >= 2000 } ?: (t >= until + 15_000)
                if (isDone && exchanges.size < 4) exchanges += sayExchange(t + 100) else if (isDone) endAt = t
            }
            if (!isEnded && t >= endAt) {
                isEnded = true
                note("ENDS")
                when {
                    options.leaves -> {
                        session.leave()
                        if (isAlone) {
                            isMicrophoneOn = false
                            tape.stop {}
                        }
                    }
                    isAlone -> stopRecording()
                    else -> session.stop()
                }
            }
            val word = spoken.firstOrNull { t >= it.from && t < it.from + WORD_MS }
            val loud = word?.let { 5000 + 6000 * abs(sin((t - it.from) / 40 + 0.4)) } ?: 12.0
            val samples = ShortArray(CallVoice.FRAME) { (loud * sin(it / 4.0)).toInt().toShort() }
            if (word != null) {
                if (t < word.from + CallVoice.FRAME_MS) note("says", name(word.id) + if (word.last) "." else "")
                samples[0] = MARK
                samples[1] = word.id.toShort()
                if (!isMuted && !isEnded && !isTaken) word.frames += 1
            }
            time.pass(CallVoice.FRAME_MS)
            player.step()
            if (isMicrophoneOn && !isTaken) {
                tape.hear(word?.id.takeIf { !isMuted })
                session.frame(if (isMuted) ShortArray(CallVoice.FRAME) else samples)
            }
            t += CallVoice.FRAME_MS
        }

        // Everything works again, and time passes.
        val isStillOn = isMicrophoneOn || tape.isOn
        val requestsDuring = requests.size
        service(true, false)
        server(ServerIs.UP)
        time.pass(200_000.0)
        val requestsThen = requests.size
        val socketsLeft = sockets.size
        time.pass(300_000.0)
        // What the app could not finish it offers when it is opened again.
        if (recording.status == "recording" && recording.chunks.isNotEmpty()) finalize()

        // What must be true.
        val problems = ArrayList<String>()
        for (word in spoken) {
            val at = entries.filter { word.id in numbers(it.text) }.map { it.id }
            val times = entries.sumOf { entry -> numbers(entry.text).count { it == word.id } }
            if (word.frames >= WORD_FRAMES && at.isEmpty()) problems += "LOST ${word.id}"
            if (times > 1) problems += "DOUBLED ${word.id} in $at"
        }
        val order = entries.flatMap { numbers(it.text) }
        if (order.zipWithNext().any { (a, b) -> a > b }) problems += "ORDER $order"
        if (isStillOn) problems += "MICROPHONE ON"
        if (socketsLeft > 0) problems += "SOCKET OPEN"
        if (requests.size != requestsThen) problems += "REQUESTS GO ON"
        if (requestsDuring > 45 + 14 * exchanges.size) problems += "REQUESTS $requestsDuring"
        if (outcomes.size != if (options.leaves && !isAlone) 0 else 1) problems += "OVER $outcomes"
        // One answer to an entry.
        val twice = replies.values.filter { !it.isStopped }.groupBy { it.entryId }.filter { it.value.size > 1 }.keys
        if (twice.isNotEmpty()) problems += "TWO REPLIES $twice"
        if (closings > 1) problems += "CLOSED $closings TIMES"

        // How well it went.
        val turns = requests.filter { it.second == CallPath.TURN }.map { it.first - beganAt }
        val waits = ArrayList<Double>()
        var dropped = 0
        exchanges.forEachIndexed { i, exchange ->
            val next = exchanges.getOrNull(i + 1)?.from ?: Double.POSITIVE_INFINITY
            val own = turns.filter { it > exchange.from && it < next }
            val began = begins.map { it - beganAt }.filter { it > exchange.from && it < next }
            dropped += maxOf(0, own.size - 1)
            own.lastOrNull { it >= exchange.until && it <= (began.lastOrNull() ?: Double.POSITIVE_INFINITY) }
                ?.let { waits += it - exchange.until }
        }
        return Result(problems, log, waits, exchanges.size, dropped, outcomes)
    }

    private companion object {
        const val RATE = CallVoice.RATE.toDouble()
        const val WORD_FRAMES = 22
        const val WORD_MS = WORD_FRAMES * CallVoice.FRAME_MS
        const val HEARD_FRAMES = 12 // of a word; with fewer it is not understood
        const val MARK: Short = 32001 // the next sample is a word's number
        const val CHUNK_MS = 15_000.0 // of the running recording
        val UPLOAD_AGAIN_MS = doubleArrayOf(2000.0, 4000.0, 8000.0, 16_000.0)
        val SYLLABLES = listOf("ba", "ko", "mi", "tu", "re", "sha", "lo", "ni", "pe", "gu", "va", "zo", "di")
        val NUMBERED = Regex("[a-z]+(\\d+)")

        fun name(id: Int) = "${SYLLABLES[id % SYLLABLES.size]}$id"
        fun numbers(text: String): List<Int> = NUMBERED.findAll(text).map { it.groupValues[1].toInt() }.toList()

        fun words(samples: ShortArray): List<Heard> {
            val found = ArrayList<Heard>()
            for (at in 0 until samples.size - 1 step CallVoice.FRAME) {
                if (samples[at] != MARK) continue
                val id = samples[at + 1].toInt()
                val heard = found.firstOrNull { it.id == id } ?: Heard(id).also { found += it }
                heard.frames += 1
                heard.end = at + CallVoice.FRAME
            }
            return found.filter { it.frames >= HEARD_FRAMES }
        }

        fun samples(bytes: ByteArray): ShortArray {
            val sound = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
            return ShortArray(sound.remaining()).also { sound.get(it) }
        }
    }
}
