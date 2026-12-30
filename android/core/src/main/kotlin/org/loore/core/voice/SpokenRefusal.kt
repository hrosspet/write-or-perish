package org.loore.core.voice

import org.loore.core.model.ThreadLength

/**
 * A refused Voice turn, said aloud (#651; the thread's length first, #648):
 * someone talking hands-free, or with the phone locked, does not see the
 * message on the screen. One fixed sentence per refusal, by the code the
 * server answers with. It is said in the replies' voice from a cached clip
 * (`GET /api/voice/refusal/<code>.mp3`, made once per voice, as the approval
 * announcement is), never as part of a reply's audio: the conversation plays
 * it when the refusal comes and stops it when a new recording starts. Where
 * the clip can't be had (offline, no clip, too slow) the device's own speech
 * says the same sentence. The sentences are the server's
 * (`backend/utils/voice_refusals.py`) and the web's: plain words, no numbers,
 * no prices, and nothing that points to buying.
 */
enum class SpokenRefusal(val code: String) {
    /** The monthly usage limit (402 `monthly_spend_limit_reached`). */
    USAGE_LIMIT("monthly_spend_limit_reached"),

    /** AI usage None for the account or the thread (403 `ai_usage_none`). */
    AI_USAGE("ai_usage_none"),

    /** A change the AI proposed waits for the person's approval (409 `approval_pending`). */
    APPROVAL_WAITING("approval_pending"),

    /** The thread is too long for another reply (409 `thread_too_long`). */
    THREAD_TOO_LONG("thread_too_long"),

    /**
     * A Glean in a thread that has gleaned all of today's tweets (#717): the
     * refused gleaning's llm-status `error_code`. The Voice screen says it and
     * stays, instead of opening the gleaning.
     */
    GLEANED_THROUGH("glean_day_done"),

    /**
     * Payments on (#438): the account's access ended while the turn was
     * recorded. The recording is kept and transcribed, only the reply is
     * skipped. One per reason; the sentence is the text the entry and the
     * screen show (it names the state, never where or how to pay).
     */
    SUBSCRIPTION_ENDED("subscription_required_ended"),
    PAYMENT_FAILED("subscription_required_past_due"),
    FREE_MONTH_ENDED("subscription_required_free_month"),
    NO_SUBSCRIPTION("subscription_required_none"),

    /**
     * A recording didn't start because Loore can't be reached (#1032): the
     * request for it got no answer, or the server failed. No clip: it could
     * not be asked for then either, so the device says it.
     */
    NOT_REACHED("not_reached"),

    /** The same, when something was said before that: it waits on the phone (`UnopenedRecordings`). */
    NOT_REACHED_KEPT("not_reached_kept");

    /** Whether the server has the sentence in the replies' voice. */
    val hasClip: Boolean get() = this != NOT_REACHED && this != NOT_REACHED_KEPT

    /** A recording kept after the account's access ended (#438). */
    val isAccessEnded: Boolean
        get() = this == SUBSCRIPTION_ENDED || this == PAYMENT_FAILED || this == FREE_MONTH_ENDED || this == NO_SUBSCRIPTION

    /** What the clip says, and what the device says when there is no clip. */
    val text: String
        get() = when (this) {
            USAGE_LIMIT -> "You've reached your monthly usage limit, so Loore can't reply until it resets."
            AI_USAGE -> "AI usage is set to None, so Loore can't reply here."
            APPROVAL_WAITING ->
                "A change to your data is waiting for your approval. Approve or reject it on the screen to continue."
            THREAD_TOO_LONG -> ThreadLength.SPOKEN_TEXT
            GLEANED_THROUGH -> "You've gleaned through all of today's tweets. New ones come in once a day."
            SUBSCRIPTION_ENDED -> "Your subscription has ended, so Loore doesn't reply. Your recording is saved."
            PAYMENT_FAILED -> "Your last payment didn't go through, so Loore doesn't reply. Your recording is saved."
            FREE_MONTH_ENDED -> "Your free month has ended, so Loore doesn't reply. Your recording is saved."
            NO_SUBSCRIPTION -> "Loore doesn't reply on an account without a subscription. Your recording is saved."
            NOT_REACHED -> "Recording didn't start. Loore can't be reached."
            NOT_REACHED_KEPT -> "Loore can't be reached. What you said is kept."
        }

    /** `GET` path of the sentence's clip in the replies' voice. */
    val clipPath: String get() = org.loore.core.net.ApiPath.voiceRefusalClip(code)

    companion object {
        /** The refusal a server code names (a recording's `warning_code`, an llm-status `error_code`), or null. */
        fun fromCode(code: String?): SpokenRefusal? = entries.firstOrNull { it.code == code }

        /** The access-ended refusal whose text is [message] (a 402 for a kept turn carries it as its message), or null. */
        fun fromKeptRecordingMessage(message: String?): SpokenRefusal? =
            message?.let { m -> entries.firstOrNull { it.isAccessEnded && it.text == m } }

        /**
         * INTRODUCED HEURISTIC: the longest a refusal waits for its clip, in
         * seconds, before the device says the sentence instead. A clip already
         * made arrives within a second; the first request for a voice makes it
         * (one speech call, about two seconds). A refusal said much later is no
         * longer an answer to the press.
         */
        const val CLIP_WAIT: Double = 4.0
    }
}

/**
 * Says a refusal: its clip, asked for once per app run, played on its own;
 * otherwise the device's speech (port of `RefusalVoice`). The parts are
 * functions (live: the app's audio center, with Android's `TextToSpeech` for
 * the device's speech), so the order is unit-tested. Called on one thread.
 */
class RefusalVoice {
    /** The clip's bytes, or null (offline, refused, not made, too slow). */
    var fetch: suspend (SpokenRefusal) -> ByteArray? = { null }

    /** Plays the bytes and returns once they have played (true), or false when they could not be played or were stopped. */
    var playClip: suspend (ByteArray) -> Boolean = { false }
    var stopClip: () -> Unit = {}

    /** The device's speech; returns once said or stopped. */
    var sayOnDevice: suspend (String) -> Unit = {}
    var stopDevice: () -> Unit = {}

    private val clips = mutableMapOf<SpokenRefusal, ByteArray>()

    /** Bumped by every sentence and by [stop]: a sentence that was replaced or stopped while its clip was fetched says nothing. */
    private var token = 0

    /** Returns once the sentence has been said, or stopped. */
    suspend fun say(refusal: SpokenRefusal) {
        token += 1
        val mine = token
        stopClip()
        stopDevice()
        var data = clips[refusal]
        if (data == null && refusal.hasClip) {
            data = fetch(refusal)
            if (data != null) clips[refusal] = data
        }
        if (mine != token) return
        if (data != null && playClip(data)) return
        if (mine != token) return
        sayOnDevice(refusal.text)
    }

    /** Stops the sentence at once (a new recording starts, or Voice closes). */
    fun stop() {
        token += 1
        stopClip()
        stopDevice()
    }
}
