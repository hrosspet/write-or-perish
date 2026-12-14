package org.loore.core.voice

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.string
import org.loore.core.json.stringValue
import org.loore.core.model.AIUsage
import org.loore.core.model.ThreadLength
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiError

/**
 * Voice mode is closed where no reply may follow, and the Voice screen says
 * why instead of offering the record button (port of `VoiceAIBlock.swift`):
 * - AI usage is `none` (server code `ai_usage_none`, web `VoicePage`): a fresh
 *   conversation when the account's Default AI usage is None, or a thread
 *   whose entries are not AI-readable.
 * - The thread is too long for another AI reply (`thread_too_long`, #648): the
 *   screen offers a new thread. A turn refused for it is said aloud.
 *
 * The server refuses `streaming/init` and `voice/from-node` the same way.
 */
data class VoiceAIBlock(
    val scope: Scope,
    val reason: Reason = Reason.AI_USAGE,
    /** The server's text for the refusal (thread too long), when it sent one. */
    val message: String? = null,
) {
    enum class Scope(val raw: String) {
        /** The account's Default AI usage (a fresh voice conversation). */
        ACCOUNT("account"),

        /** The thread Voice would continue. */
        THREAD("thread");

        companion object {
            fun from(raw: String?): Scope? = entries.firstOrNull { it.raw == raw }
        }
    }

    enum class Reason {
        /** AI usage keeps the account or the thread away from AI. */
        AI_USAGE,

        /** The thread is too long for another AI reply (#648). */
        THREAD_TOO_LONG,
    }

    val isThreadTooLong: Boolean get() = reason == Reason.THREAD_TOO_LONG

    /** The screen's heading. */
    val heading: String get() = if (isThreadTooLong) ThreadLength.BLOCK_TITLE else TITLE

    val body: String
        get() = when {
            isThreadTooLong -> message ?: ThreadLength.LIMIT_TEXT
            scope == Scope.ACCOUNT -> ACCOUNT_BODY
            else -> THREAD_BODY
        }

    companion object {
        const val CODE = "ai_usage_none"
        const val TITLE = "Voice mode needs AI"
        const val ACCOUNT_BODY = "Voice mode needs AI to listen and reply. Your Default AI usage is set to None, " +
            "so Loore keeps your entries away from AI. You can change it in Account settings."
        const val THREAD_BODY = "Voice mode needs AI to listen and reply. AI usage in this thread is set to None, " +
            "so Loore keeps it away from AI. You can change it when you edit the thread's entries, and the " +
            "default for new entries in Account settings."

        /** The Account page row with Default AI usage (`/account#ai-usage`). */
        const val ACCOUNT_ANCHOR = "ai-usage"

        /** The thread is too long for another reply; [message] is the server's text. */
        fun threadTooLong(message: String? = null): VoiceAIBlock =
            VoiceAIBlock(Scope.THREAD, Reason.THREAD_TOO_LONG, message?.trim()?.takeIf { it.isNotEmpty() })

        /**
         * The block a refused request stands for: an error whose `code` is
         * `ai_usage_none` (the server answers 403; the scope comes from the body,
         * [fallback] when it has none) or `thread_too_long` (409, #648).
         */
        fun from(error: Throwable, fallback: Scope): VoiceAIBlock? {
            val api = error as? ApiError ?: return null
            if (api.code == ThreadLength.CODE) return threadTooLong(api.body?.error)
            if (api.code != CODE) return null
            val scope = Scope.from(api.body?.extra?.get("scope")?.stringValue) ?: fallback
            return VoiceAIBlock(scope)
        }

        /**
         * What the Voice screen shows before the record button.
         * - A fresh conversation ([threadId] null): blocked when the account's
         *   Default AI usage does not let AI read (unknown account: not blocked).
         * - A thread: the server's `GET /api/voice/availability` answer. No answer
         *   (an older server, offline) is not a block: `streaming/init` refuses
         *   anyway and its error opens the same message.
         */
        fun decide(threadId: Int?, accountAIUsage: AIUsage?, availability: VoiceAvailability?): VoiceAIBlock? {
            if (threadId == null) {
                if (accountAIUsage == null || accountAIUsage.allowsAI) return null
                return VoiceAIBlock(Scope.ACCOUNT)
            }
            return availability?.block
        }

        /**
         * "Back to the thread": pop when the screen under Voice is a thread (the
         * thread's Voice Mode button opened it); otherwise the thread replaces Voice.
         */
        fun backPops(previous: AppRoute?): Boolean = previous is AppRoute.Thread
    }
}

/** `GET /api/voice/availability[?parent=<id>]`. */
data class VoiceAvailability(
    val allowed: Boolean,
    val code: String? = null,
    val scope: String? = null,
    val error: String? = null,
    /**
     * The thread is close to its limit (#648): "notice" (allowed). The limit
     * itself comes as `allowed: false`, `code: thread_too_long`.
     */
    val threadLength: ThreadLength? = null,
) {
    /**
     * The block this answer stands for: `ai_usage_none` or `thread_too_long`
     * closes Voice mode; an unknown reason does not.
     */
    val block: VoiceAIBlock?
        get() {
            if (allowed) return null
            if (code == ThreadLength.CODE) return VoiceAIBlock.threadTooLong(error)
            if (code != VoiceAIBlock.CODE) return null
            return VoiceAIBlock(VoiceAIBlock.Scope.from(scope) ?: VoiceAIBlock.Scope.THREAD)
        }

    /** The thread is getting long: the screen shows the notice under the record button. */
    val showsNotice: Boolean get() = allowed && threadLength == ThreadLength.NOTICE

    companion object {
        /** A body without "allowed" is read as open. */
        fun from(o: JsonObject) = VoiceAvailability(
            allowed = o.bool("allowed", true),
            code = o.string("code"),
            scope = o.string("scope"),
            error = o.string("error"),
            threadLength = ThreadLength.from(o.string("thread_length")),
        )
    }
}
