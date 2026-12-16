package org.loore.core.voice

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.double
import org.loore.core.json.int
import org.loore.core.json.string
import org.loore.core.net.ApiError

/**
 * A Voice conversation whose thread has write tool calls waiting for the
 * person's approval (port of `VoiceApproval.swift`; the calls are
 * `org.loore.core.feature.ToolApproval`). Peter, 2026-11-12, on the approval
 * dialog appearing on the Voice screen: "yes, I'd like that. A spoken
 * announcement should also be added after the model reply, informing the user
 * they need to confirm, or reject the tool called. Also, the lockscreen
 * controls shouldn't allow next recording (replay of the reply should be
 * still possible, but the announcement should still be there after the LLM
 * reply)".
 *
 * The announcement is its own clip, appended to the end of the reply's audio
 * queue only while one of the reply's changes waits ("the announcement should
 * be TTSed as a separate chunk and appended to the queue. So that when it's
 * not pending, it's not voiced out anymore"). The reply's own audio is
 * unchanged. While a call waits, no new Voice turn starts in the thread: not
 * from the Voice screen, not from the lock screen, and the server refuses one
 * too (`streaming/init` answers 409 `approval_pending`).
 */
object VoiceApproval {
    /** The server's refusal of a Voice turn while a change waits (409). */
    const val CODE = "approval_pending"

    /** Whether [error] is that refusal. */
    fun isRefusal(error: Throwable): Boolean = (error as? ApiError)?.code == CODE

    /** The line under the disabled record control, before " · Review" (as the thread screen's waiting line). */
    fun waitingLine(count: Int): String =
        if (count == 1) "A change to your data waits for your approval" else "$count changes to your data wait for your approval"

    /**
     * Said when Record is pressed on the lock screen while a change waits (a
     * local notification, as for the other lock-screen refusals).
     */
    fun recordRefusal(count: Int): String =
        waitingLine(count) + ". Open Loore to approve or reject ${if (count == 1) "it" else "them"} before you record again."

    /**
     * INTRODUCED HEURISTIC: the longest the end of a reply's audio queue waits
     * for the announcement's answer, in seconds. It is asked as soon as the
     * reply is written, so it is usually in long before; a slow or failed
     * answer ends the queue without it rather than leaving the person in
     * silence.
     */
    const val ANNOUNCEMENT_WAIT: Double = 5.0
}

/**
 * `GET /api/voice/approval-announcement?node=<reply id>`: how many of the
 * reply's write calls wait now, and the clip that says so (null when none
 * wait, or the clip could not be made: then nothing extra plays).
 */
data class ApprovalAnnouncement(
    val count: Int,
    val url: String? = null,
    /** Seconds, when the server knows them. */
    val duration: Double? = null,
) {
    /** The clip to play: only while a change waits. */
    val clip: String? get() = if (count > 0 && !url.isNullOrEmpty()) url else null

    companion object {
        fun from(o: JsonObject) = ApprovalAnnouncement(o.int("count", 0), o.string("url"), o.double("duration"))
    }
}
