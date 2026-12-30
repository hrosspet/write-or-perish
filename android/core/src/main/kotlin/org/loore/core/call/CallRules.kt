package org.loore.core.call

/**
 * The numbers of a live call's rules, as in the web's `call/engine.js`, where
 * each is explained: the same names, so that the tests compare them one by one
 * (`CallConformanceTest`). Milliseconds, unless said otherwise.
 */
object CallRules {
    /**
     * The start ([CallServer.askToStart]). INTRODUCED HEURISTICS, the web's: so long an answer
     * to it is waited for, from the press on; and so long after a request that got no answer it
     * is asked for once more. On a full connection a packet can take 3 s, and a request several.
     */
    const val START_WITHIN_MS = 20_000.0
    const val START_AGAIN_MS = 1000.0

    // From the specification (docs/LIVE-CALL.md).
    const val PAUSE_MS = 600.0
    const val LONG_PAUSE_MS = 2500.0
    const val MAX_DROPPED = 3
    const val SILENT_MS = 8000.0
    const val NOBODY_SPOKE_MS = 180_000.0

    // INTRODUCED HEURISTICS (the web's).
    const val SENTENCE_PAUSE_MS = 350.0
    const val COMMIT_MS = 300.0
    const val LAST_WORD_MS = 500.0
    const val SENTENCE_END_MS = 100.0
    const val AGAIN_MS = 4000.0
    const val AROUND_MS = 700.0
    const val AGAIN_FOR_NOTHING = 3

    /** The screen says "Thinking" when a sentence was closed and nothing followed for this long. */
    const val TURN_OVER_MS = 1000.0
    const val LAST_WORDS_MS = 2500.0
    const val OFFLINE_MS = 8000.0
    const val NO_WORD_MS = 1500.0
    const val NOISE_MS = 3000.0
    const val HESITATION_MS = 2000.0
    const val SAME_MOMENT_MS = 400.0

    /** "Yes" said when no more than this was left of what Loore says is an answer. */
    const val ANSWER_MS = 1500.0
    const val KEEP_MS = 2500.0
    const val UNHEARD_SPEECH_MS = 1200.0

    /** The voice went on this long: Loore waits until it knows more. */
    const val HOLD_MS = 700.0
    const val WRONG_STOPS = 3
    const val NO_ECHO_MS = 2000.0

    /**
     * Stop means "answer now". Pressed when less than this of an answer was heard, the person
     * did not mean that answer but was still waiting for it: it is said to its end, and no
     * other is made. From here on, or pressed once more after this long, it means silence.
     */
    const val STOP_HEARD_MS = 1000.0

    /** Stop waits this long for the last words. */
    const val ENDING_MS = 2000.0

    /**
     * A final turn that does not get through for this long: Stop is that of the
     * recording, which has its own ways without a network.
     */
    const val STOP_TROUBLE_MS = 8000.0

    /** Without the transcription for this long the recording goes on alone. */
    const val PLAIN_AFTER_MS = 20_000.0
    const val WORDLESS = 2
    const val SENSITIVE_AGAIN_MS = 60_000.0
    const val UNHEARD_SOUND_MS = 400.0

    /** As much sound of a voice without a word since the last answer is not a cough: the recording has it. */
    const val UNWRITTEN_MS = 1500.0
    const val ECHO_BEGINS_MS = 100.0
    const val ECHO_LASTS_MS = 400.0
    const val BACK_MS = 4000.0
    const val RECONNECTING_AFTER_MS = 1500.0

    /** Characters of the reply around the place its voice has reached. */
    const val SAID_BEFORE = 90
    const val SAID_AFTER = 60

    /** When the start got no answer and the recording goes on alone. (Peter, 30 December 2026: word for word.) */
    const val SLOW_START_TEXT = "The connection is slow. Loore answers after Stop."
    const val SILENT_REPLY_TEXT = "Loore's voice is missing for now. " +
        "You can read the answer here, and go on speaking."
}

/** What happens in a call (engine.js, "Events"). Times are in ms. */
sealed interface CallEvent {
    /**
     * The person's voice began `since` ms ago. Over Loore's voice it may not be
     * `sure` that it is one (a key, a whisper): then only its words count. Comes
     * once more when it becomes sure.
     */
    data class Sound(val since: Double = 0.0, val sure: Boolean = true) : CallEvent

    /** It ended. */
    data class Silence(val since: Double = 0.0) : CallEvent

    /** A segment's words so far; lost: the transcription gave up on it. */
    data class Words(val segment: Int, val text: String, val final: Boolean = false, val lost: Boolean = false) :
        CallEvent

    /** The transcription's connection. */

    /**
     * The connection of the transcription is gone. starting: the server has not answered the
     * start yet; without it once it has.
     */
    data class Offline(val starting: Boolean = false) : CallEvent
    data object Online : CallEvent

    /** The microphone was lost / is back; blocked: what the person can do. */
    data class Microphone(val ok: Boolean, val blocked: String? = null) : CallEvent
    data object Mute : CallEvent
    data object Unmute : CallEvent

    /**
     * The server made the entry; text: its words from the recording. then: after
     * this answer live is over: "record" (the recording goes on) or "close". To Stop:
     * closing, aloud ([CallOver.Closing]); no reply: there is none (code: why it was left
     * out), and all is done.
     */
    data class Answered(
        val key: String, val entryId: Int?, val replyId: Int?, val text: String? = null, val then: String? = null,
        val closing: Boolean = false, val aloud: Boolean = false, val code: String? = null,
    ) : CallEvent

    /** A try to send the turn failed; it is tried again. */
    data class Trouble(val key: String) : CallEvent

    /** The server has the entry; its words are still to come. */
    data class Taken(val key: String) : CallEvent

    /** There is no reply; entryId: what was said is in the thread. */
    data class Refused(
        val key: String, val message: String?, val ends: Boolean, val entryId: Int? = null, val code: String? = null,
    ) : CallEvent

    // The reply's stream. atStop: Loore says that it prepares a change at Stop.
    data class Text(val replyId: Int, val text: String, val atStop: Boolean = false) : CallEvent
    data class Part(val replyId: Int, val index: Int, val url: String, val seconds: Double?, val text: String) :
        CallEvent

    /** untilStop: they asked it to only listen. */
    data class Listening(val replyId: Int, val untilStop: Boolean = false) : CallEvent
    data class Done(val replyId: Int, val text: String? = null, val speech: Boolean = true, val atStop: Boolean = false) :
        CallEvent
    data class Failed(val replyId: Int, val error: String?) : CallEvent

    /** Its first sound left the player / that part was played to its end. */
    data class Sounding(val replyId: Int) : CallEvent
    data class Heard(val replyId: Int, val index: Int) : CallEvent

    /**
     * The person presses Stop. [atOnce]: a phone call has the sound, or has had it for three
     * minutes; nobody waits for an answer that has only just begun.
     */
    data class Stop(val atOnce: Boolean = false) : CallEvent

    /** Live cannot go on: the recording does, when Loore has said what it is saying, or at once. */
    data class Plain(val why: CallAlone, val atOnce: Boolean = false) : CallEvent

    /** The screen is left, or the app closes. */
    data object Leave : CallEvent

    /**
     * Time passed (about ten a second); dip: for how long the voice has been
     * quiet though it doesn't count as ended yet.
     */
    data class Tick(val dip: Double = 0.0) : CallEvent
}

/** Why the recording goes on without the call. */
enum class CallAlone(val raw: String) {
    /** Stop was pressed, and its words are needed. */
    FINALIZE("finalize"),

    /** The person asked Loore only to listen. */
    UNTIL_STOP("until-stop"),

    /** The live time is used up. */
    LIMIT("limit"),

    /** The live transcription is gone. */
    LOST("lost"),

    /** The call did not start. */
    REFUSED("refused"),

    /** The start got no answer. */
    SLOW("slow"),

    /** The web's: nothing is heard in the background there. */
    HIDDEN("hidden");

    companion object {
        fun of(raw: String?): CallAlone? = entries.firstOrNull { it.raw == raw }
    }
}

/** A call that ends without an answer to wait for. */
enum class CallEndReason(val raw: String) {
    STOPPED("stopped"), QUIET("quiet"), REFUSED("refused"), CLOSE("close"), LEAVE("leave")
}

/** How a call is over. */
sealed interface CallOver {
    /** With the usual reply to Stop, to all that had none. */
    data class Answered(val replyId: Int, val entryId: Int?) : CallOver

    /**
     * Loore took part in it and makes its closing turn: the screen is ready again at once.
     * [aloud]: its words are spoken. [why]: stopped, or quiet (nobody spoke for three minutes).
     */
    data class Closing(val replyId: Int, val entryId: Int?, val aloud: Boolean, val why: CallEndReason) : CallOver

    /** Stop was answered, and there is nothing more; [code]: why the closing turn was left out. */
    data class Done(val why: CallEndReason, val entryId: Int?, val code: String? = null) : CallOver

    /** Stop's answer was refused; entryId: what was said is in the thread. */
    data class Refused(val message: String?, val code: String?, val entryId: Int?) : CallOver

    /** The recording goes on, or is finalized, without it. */
    data class Recording(val why: CallAlone) : CallOver {
        /** Live was over before Stop, and the screen says that Loore answers after it: the finalize tells the server. */
        val gaveWay: Boolean get() = why != CallAlone.FINALIZE
    }

    /** Nothing is unanswered, or nothing can be. */
    data class Ended(val reason: CallEndReason, val message: String? = null, val code: String? = null) : CallOver

    /** Left while Stop's answer was on its way: that request outlives the screen. */
    data object Left : CallOver
}

/** What has to be done (engine.js, "Commands"). */
sealed interface CallCommand {
    /** Before this segment's own sound: once more the sound of these, or the last `seconds` of it. */
    data class Again(val segment: Int, val segments: List<Int>, val seconds: Double?) : CallCommand
    data class Commit(val segment: Int) : CallCommand
    data class Turn(val turn: CallTurn) : CallCommand
    data class Follow(val replyId: Int) : CallCommand
    data class Unfollow(val replyId: Int) : CallCommand
    data class Load(val replyId: Int, val index: Int, val url: String, val seconds: Double?) : CallCommand
    data class Begin(val replyId: Int) : CallCommand
    data object Quieter : CallCommand

    /** Its voice waits where it is, and [Louder] lets it go on. */
    data object Hold : CallCommand
    data object Louder : CallCommand
    data object Silence : CallCommand

    /**
     * Tell the server; heard in characters. ended: not the person's voice stopped
     * it (Stop, the screen left, live gave way).
     */
    data class Stop(val replyId: Int, val heard: Int, val ended: Boolean = false) : CallCommand

    /**
     * Stop, as Loore began to speak: nothing more is heard, the microphone goes off, and the
     * answer goes on.
     */
    data object Deaf : CallCommand

    /** The entry is complete. */
    data class Recording(val entryId: Int, val segments: List<Int>) : CallCommand

    /**
     * And answered: what is recorded now belongs to the next one, under parentId.
     * All since the last turn, or (clean) from now on.
     */
    data class Passed(val entryId: Int?, val parentId: Int?, val clean: Boolean) : CallCommand
    data object LessSensitive : CallCommand
    data object AsSensitive : CallCommand

    /** The call ends without an answer. */
    data class Finish(val finish: CallFinish) : CallCommand

    /** The answer to Stop, or why there is none, or the recording goes on (under parentId). */
    data class Over(val how: CallOver, val parentId: Int? = null) : CallCommand
}

data class CallTurn(
    val key: String,
    val text: String,
    val parentId: Int?,
    val replaces: Int?,
    val silent: Boolean,
    val segments: List<Int>,
    val missing: Boolean,
    val pausedAt: Double,
    /** Stop: the usual reply, to all of it. */
    val final: Boolean = false,
    /** Loore said that it prepares a change at Stop. */
    val promised: Boolean = false,
    /** The turn that is still on its way, whose entry this one goes on with. */
    val after: String? = null,
)

data class CallFinish(
    val reason: CallEndReason,
    val message: String?,
    val code: String?,
    /** What the thread doesn't have. */
    val text: String?,
    val parentId: Int?,
    /** Something was said whose words are not known here. */
    val missing: Boolean,
    /** Maybe something was, and live has no word of it. */
    val unheard: Boolean,
)

/** What the screen shows. */
data class CallPicture(
    val state: State,
    val muted: Boolean,
    val blocked: String?,
    val words: String?,
    val loore: String?,
    val note: String?,
    val over: CallOver?,
    /** Where the thread opens: the newest node this call made. */
    val node: Int?,
    /** Stop was pressed: the microphone is off, and this is the last answer. */
    val isLast: Boolean = false,
    /** Loore has said an answer, or a part of one. */
    val hasAnswered: Boolean = false,
) {
    enum class State(val raw: String) {
        LISTENING("listening"), THINKING("thinking"), SPEAKING("speaking"), MUTED("muted"),
        RECONNECTING("reconnecting"), NO_MICROPHONE("no-microphone"), ENDING("ending"), ENDED("ended"),
    }
}

/** How far Loore's voice has come: which part of the speech, and the share of it that was heard. */
data class CallPosition(val part: Int, val share: Double)
