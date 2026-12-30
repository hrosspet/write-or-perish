package org.loore.core.call

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.double
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string

/** The conversation did not start. [status]: the server's answer, null when there was none. */
class CallNotStarted(val status: Int?) : Exception("the conversation did not start") {
    companion object {
        /** The connection was too slow, or gone. */
        fun isWithoutAnswer(start: Result<CallStart>): Boolean =
            (start.exceptionOrNull() as? CallNotStarted)?.let { it.status == null } == true
    }
}

/**
 * Why a request has no good answer: the server's status and words, or no
 * status when nothing came back.
 */
data class CallFailure(val status: Int?, val body: JsonObject = JsonObject(emptyMap())) {
    val entryId: Int? get() = body.int("entry_id")

    /** The server's own words, when it sent a sentence. */
    val text: String?
        get() {
            if (status == 401) return SIGNED_OUT_TEXT
            return body.string("error")?.takeIf { ' ' in it } ?: body.string("message")
        }

    /** The server's word for a refusal: its `code`, or the 402's `error`. */
    val code: String? get() = body.string("code") ?: body.string("error")?.takeIf { ' ' !in it }

    /**
     * Whether trying again may help: no answer, a busy server, a server error.
     * A refusal that names the entry has kept what was said, and stays.
     */
    val mayPass: Boolean
        get() = status == null || (entryId == null && (status == 408 || status == 429 || status >= 500))

    /**
     * Not now and not later in this call: spending, AI usage, a waiting
     * approval. Too many at once (429) passes, and so does a recording without
     * words (422).
     */
    val ends: Boolean get() = status != null && status < 500 && status !in listOf(408, 422, 429)

    companion object {
        const val SIGNED_OUT_TEXT = "You are signed out. Sign in again to speak with Loore."
    }
}

sealed interface CallAnswer {
    data class Ok(val body: JsonObject) : CallAnswer
    data class Failed(val failure: CallFailure) : CallAnswer
}

/** The recording of an entry. */
data class CallUpload(
    val callId: String,
    val entryId: Int,
    val file: ByteArray,
    /** Its words are wanted. */
    val transcribe: Boolean = false,
    /** And an answer to them. */
    val reply: Boolean = true,
    val silent: Boolean = false,
)

/** A reply's stream: [cancel] ends it, and nothing comes any more. */
fun interface CallStream {
    fun cancel()
}

sealed interface CallStreamNews {
    data object Open : CallStreamNews
    data class Event(val type: String, val data: String) : CallStreamNews

    /** It broke; `refused`: the server answered, but not with a stream. */
    data class Closed(val refused: Boolean) : CallStreamNews
}

/**
 * The connection to the transcription service. It opens at once; [onClose]
 * comes when it cannot, or when it breaks, not after [close].
 */
interface CallSocket {
    val isOpen: Boolean
    var onMessage: ((String) -> Unit)?
    var onClose: (() -> Unit)?
    fun send(message: String)
    fun close()
}

/**
 * What a call needs of the network: Loore's server and the transcription.
 * Every answer comes on the call's thread, and later than the question.
 */
interface CallNetwork {
    fun post(path: String, body: JsonObject, timeoutMs: Long, done: (CallAnswer) -> Unit)

    fun upload(upload: CallUpload, done: (CallAnswer) -> Unit)
    fun follow(replyId: Int, news: (CallStreamNews) -> Unit): CallStream
    fun socket(url: String, secret: String): CallSocket
}

object CallPath {
    /** The two that ask for a key to the transcription service. */
    const val START = "/api/call/start"
    const val SECRET = "/api/call/secret"
    const val TURN = "/api/call/turn"
    const val STOP = "/api/call/stop"

    /** What the running recording holds of an answered entry is let go of. */
    const val RECORDING = "/api/call/recording"
    const val END = "/api/call/end"
    fun reply(id: Int) = "/api/call/reply/$id"
    fun audio(entryId: Int) = "/api/call/entry/$entryId/audio"
}

/**
 * A short-lived key to the transcription service, made by Loore's server. [since]: when it came, if
 * that is known. [callId]: the conversation it came with.
 */
data class CallSecret(val value: String, val url: String, val since: Double? = null, val callId: String? = null) {
    companion object {
        fun of(json: JsonObject?): CallSecret? {
            return CallSecret(json?.string("value") ?: return null, json.string("url") ?: return null)
        }
    }
}

/**
 * A key opens connections for five minutes, and an account gets so many in an hour.
 * Every press on Record is a call, so the next one uses the last one's key again
 * while it is good. One per app, in memory only, and never from one account to the next.
 */
class CallSecrets(private val time: CallTime) {
    private var kept: CallSecret? = null

    /** Raised by every sign-out. Taken when a request goes out: its answer belongs to this sign-in only. */
    var epoch = 0
        private set

    /** The last one, while it opens a connection. */
    val good: CallSecret? get() = kept?.takeIf { it.since != null && time.now - it.since < KEPT_MS }

    /** [askedIn]: the [epoch] of the request. Null for an answer that comes after a sign-out: nothing of it is kept. */
    fun keep(secret: CallSecret, callId: String, askedIn: Int): CallSecret? {
        if (askedIn != epoch) return null
        return secret.copy(since = time.now, callId = callId).also { kept = it }
    }

    fun forget() {
        epoch += 1
        kept = null
    }

    companion object {
        /** INTRODUCED HEURISTIC (the web's): this long, so that a connection can still be opened. */
        const val KEPT_MS = 180_000.0
    }
}

/** The end of a call as the server is told (the web's `endBody`). */
data class CallEnd(
    val callId: String,
    val key: String,
    val text: String?,
    val parentId: Int?,
    val seconds: Double,
    /** Something was said whose words are not known here. */
    val recording: Boolean,
    /** Maybe something was, and live has no word of it. */
    val unheard: Boolean,
    /** The recording that ran along: it has them. */
    val session: String,
) {
    val body: JsonObject
        get() = buildJsonObject {
            put("call_id", callId)
            put("key", key)
            if (!text.isNullOrEmpty()) put("text", text)
            if (parentId != null) put("parent_id", parentId)
            if (seconds > 0) put("seconds", seconds)
            if (recording) put("recording", true)
            if (unheard) put("unheard", true)
            put("session", session)
        }
}

/** What came of a turn. */
data class CallTurnAnswer(
    val refused: Boolean = false,
    val entryId: Int? = null,
    val replyId: Int? = null,
    /** The entry's words, when they came from its recording. */
    val text: String? = null,
    val message: String? = null,
    val ends: Boolean = false,
    val code: String? = null,
    /** After this answer live is over: "record" or "close". */
    val then: String? = null,
    /** To Stop: the reply is Loore's closing turn, and whether its words are spoken. */
    val closing: Boolean = false,
    val aloud: Boolean = false,
) {
    companion object {
        fun refusal(failure: CallFailure) =
            CallTurnAnswer(refused = true, entryId = failure.entryId, message = failure.text, ends = failure.ends, code = failure.code)
    }
}

/** What a live call asks of Loore's server: the web's `call/server.js`. */
class CallServer(
    private val network: CallNetwork,
    private val time: CallTime,
    private val secrets: CallSecrets = CallSecrets(time),
) {
    /** In the press on Record. */
    private fun startCall(nodeId: Int?, timeoutMs: Long, done: (Result<CallStart>) -> Unit) {
        val have = secrets.good
        val body = buildJsonObject {
            if (nodeId != null) put("node_id", nodeId)
            if (have != null) {
                put("have_secret", true)
                // The server gives another account one of its own.
                put("secret_of", have.callId)
            }
        }
        val epoch = secrets.epoch
        network.post(CallPath.START, body, timeoutMs) { answer ->
            val started = (answer as? CallAnswer.Ok)?.takeIf { epoch == secrets.epoch }?.let { CallStart.of(it.body) }
            done(
                if (started != null) {
                    Result.success(started.copy(secret = started.secret?.let { secrets.keep(it, started.callId, epoch) } ?: have))
                } else {
                    Result.failure(CallNotStarted(if (answer is CallAnswer.Failed) answer.failure.status else ANSWERED))
                },
            )
        }
    }

    /**
     * The start of a conversation. What is said until its answer comes is kept ([CallSession]).
     * A request that got no answer at all is made once more, while [isWanted]; any answer of
     * the server ends the waiting.
     */
    fun askToStart(nodeId: Int?, isWanted: () -> Boolean, done: (Result<CallStart>) -> Unit) {
        var isDone = false
        fun answered(start: Result<CallStart>) {
            if (isDone) return
            isDone = true
            done(start)
        }
        val late = time.after(CallRules.START_WITHIN_MS) { answered(Result.failure(CallNotStarted(null))) }
        fun inTime(start: Result<CallStart>) {
            late.cancel()
            answered(start)
        }
        startCall(nodeId, CallRules.START_WITHIN_MS.toLong()) { first ->
            if (!CallNotStarted.isWithoutAnswer(first)) return@startCall inTime(first)
            time.after(CallRules.START_AGAIN_MS) {
                if (isDone || !isWanted()) return@after inTime(first)
                startCall(nodeId, CallRules.START_WITHIN_MS.toLong(), ::inTime)
            }
        }
    }

    /** [refused]: there will be none in a minute either. */
    fun freshSecret(callId: String, done: (secret: CallSecret?, refused: Boolean) -> Unit) {
        val epoch = secrets.epoch
        network.post(CallPath.SECRET, buildJsonObject { put("call_id", callId) }, 60_000) { answer ->
            when {
                // Signed out meanwhile.
                epoch != secrets.epoch -> done(null, true)
                answer is CallAnswer.Ok -> {
                    val secret = CallSecret.of(answer.body.obj("transcription") ?: answer.body)
                    done(secret?.let { secrets.keep(it, callId, epoch) }, false)
                }
                answer is CallAnswer.Failed -> done(null, !answer.failure.mayPass || answer.failure.status == 429)
            }
        }
    }

    /**
     * What the running recording [session] holds from before its chunk [before] was
     * said in [entryId], which is answered: what comes now belongs under [parentId].
     */
    fun letGo(callId: String, session: String, before: Int, entryId: Int?, parentId: Int?, done: (Boolean) -> Unit) {
        val body = buildJsonObject {
            put("call_id", callId)
            put("session", session)
            put("before", before)
            put("entry_id", entryId)
            put("parent_id", parentId)
        }
        fun attempt(isLast: Boolean) {
            network.post(CallPath.RECORDING, body, 60_000) { answer ->
                if (answer is CallAnswer.Failed && answer.failure.mayPass && !isLast) {
                    time.after(1000.0) { attempt(isLast = true) }
                } else {
                    done(answer is CallAnswer.Ok)
                }
            }
        }
        attempt(isLast = false)
    }

    /**
     * Sends one turn until the server has taken or refused it; the same key
     * every time, so a repeated one makes nothing twice.
     *
     * [onTrouble]: a try has failed, another follows. [isTaken]: whether something
     * else has its words now.
     */
    fun sendTurn(
        turn: JsonObject,
        onTrouble: () -> Unit,
        isTaken: () -> Boolean,
        done: (CallTurnAnswer) -> Unit,
    ) {
        fun attempt(i: Int, before: Int) {
            network.post(CallPath.TURN, turn, 20_000) { answer ->
                if (answer is CallAnswer.Ok) {
                    done(
                        CallTurnAnswer(
                            entryId = answer.body.int("entry_id"), replyId = answer.body.int("reply_id"),
                            then = answer.body.string("then"), closing = answer.body.bool("closing") == true,
                            aloud = answer.body.bool("aloud") == true, code = answer.body.string("code"),
                        ),
                    )
                    return@post
                }
                val failure = (answer as CallAnswer.Failed).failure
                val errors = before + if (failure.status == null) 0 else 1
                if (!failure.mayPass || errors >= SERVER_ERRORS) return@post done(CallTurnAnswer.refusal(failure))
                if (isTaken()) return@post done(CallTurnAnswer(refused = true))
                onTrouble()
                time.after(TURN_RETRY_MS[minOf(i, TURN_RETRY_MS.size - 1)]) {
                    if (isTaken()) done(CallTurnAnswer(refused = true)) else attempt(i + 1, errors)
                }
            }
        }
        attempt(0, 0)
    }

    /** [done]: the server has it, or the first try has failed. */
    fun stopReply(replyId: Int, heard: Int, ended: Boolean, done: () -> Unit = {}) {
        val body = buildJsonObject {
            put("reply_id", replyId)
            put("heard", heard)
            if (ended) put("ended", true)
        }
        network.post(CallPath.STOP, body, 60_000) { answer ->
            done()
            // Tried once more: it stops a model that costs money.
            if (answer is CallAnswer.Failed && answer.failure.mayPass) {
                time.after(1000.0) { network.post(CallPath.STOP, body, 60_000) {} }
            }
        }
    }

    fun endCall(end: CallEnd, done: (CallAnswer) -> Unit) = network.post(CallPath.END, end.body, 15_000, done)

    /** Follows a reply as it is written and spoken, until it is over. */
    fun followReply(replyId: Int, onEvent: (CallEvent) -> Unit) = CallReplyFollower(replyId, network, time, onEvent)

    private companion object {
        /** An answer without a conversation is a refusal, too. */
        const val ANSWERED = 200

        // INTRODUCED HEURISTIC (the web's): the waits between tries of a turn.
        // Without an answer at all it is tried until the call ends; a server that
        // answers with an error is asked this many times.
        val TURN_RETRY_MS = doubleArrayOf(400.0, 1000.0, 2000.0, 4000.0, 8000.0)
        const val SERVER_ERRORS = 4
    }
}

/**
 * The web's `followReply`. A stream that broke is opened again, and the server
 * then tells everything from the start; what is known already changes nothing.
 */
class CallReplyFollower(
    private val replyId: Int,
    private val network: CallNetwork,
    private val time: CallTime,
    private val onEvent: (CallEvent) -> Unit,
) {
    private var stream: CallStream? = null
    private var isOver = false
    private var last = time.now
    private var newsAt = time.now
    private var isClosed = false
    private var refused = 0
    private var wasRefused = false
    private val told = HashSet<String>()
    private var opened = 0
    private val timer = time.every(500.0) { look() }

    init {
        open()
    }

    fun stop() {
        isOver = true
        timer.cancel()
        stream?.cancel()
        stream = null
    }

    private fun open() {
        stream?.cancel()
        last = time.now
        isClosed = false
        opened += 1
        val number = opened
        stream = network.follow(replyId) { news -> if (!isOver && number == opened) take(news) }
    }

    private fun take(news: CallStreamNews) {
        when (news) {
            CallStreamNews.Open -> {
                last = time.now
                refused = 0
            }
            is CallStreamNews.Closed -> {
                isClosed = true
                wasRefused = news.refused
            }
            is CallStreamNews.Event -> {
                val event = event(news.type, news.data, replyId) ?: return
                last = time.now
                if (told.add(news.data)) newsAt = time.now
                if (news.type in listOf("listening", "done", "failed")) stop()
                onEvent(event)
            }
        }
    }

    private fun look() {
        if (isOver) return
        val quiet = time.now - last
        if (time.now - newsAt > NO_REPLY_MS || refused >= REFUSED_STREAMS) {
            stop()
            onEvent(CallEvent.Failed(replyId, null))
        } else if (quiet > if (isClosed) 1000.0 else QUIET_STREAM_MS) {
            if (isClosed && wasRefused) refused += 1
            open()
        }
    }

    companion object {
        // INTRODUCED HEURISTICS (the web's): a stream that says nothing for this
        // long is opened again; a reply that brings nothing new for this long won't
        // come, or won't go on. A stream the server refuses is tried this often,
        // once a second (a deploy takes some seconds).
        const val QUIET_STREAM_MS = 45_000.0
        const val NO_REPLY_MS = 150_000.0
        const val REFUSED_STREAMS = 20

        fun event(type: String, data: String, replyId: Int): CallEvent? {
            val json = runCatching { LooreJson.parseObject(data) }.getOrNull() ?: JsonObject(emptyMap())
            val text = json.string("text")
            return when (type) {
                "text" -> CallEvent.Text(replyId, text ?: "", json.bool("at_stop") ?: false)
                "part" -> {
                    val index = json.int("index") ?: return null
                    val url = json.string("url") ?: return null
                    CallEvent.Part(replyId, index, url, json.double("seconds"), text ?: "")
                }
                "listening" -> CallEvent.Listening(replyId, json.bool("until_stop") ?: false)
                "done" -> CallEvent.Done(replyId, text, json.bool("speech") ?: true, json.bool("at_stop") ?: false)
                "failed" -> CallEvent.Failed(replyId, json.string("error"))
                else -> null
            }
        }
    }
}
