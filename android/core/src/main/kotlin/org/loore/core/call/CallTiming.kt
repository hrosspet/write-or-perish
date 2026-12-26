package org.loore.core.call

/**
 * Where the wait of a call's turn goes: from the person's last sound to
 * Loore's first (the web's `call/timing.js`). Times only; a failure is ignored.
 *
 * [report] sends the marks of a turn, under the server's names for the moments.
 */
class CallTiming(private val time: CallTime, private val report: (replyId: Int, marks: Map<String, Double>) -> Unit) {
    private class Turn(val key: String, pausedAt: Double) {
        var replyId: Int? = null
        val marks = linkedMapOf("rec_stop" to pausedAt)
    }

    private var turn: Turn? = null

    /** A turn is sent; `pausedAt`: the person's last sound. */
    fun start(key: String, pausedAt: Double) {
        turn = Turn(key, pausedAt)
    }

    fun answered(key: String, replyId: Int?) {
        val turn = turn?.takeIf { it.key == key } ?: return
        turn.replyId = replyId
        turn.marks["finalize_acked"] = time.now
        turn.marks["llm_node_known"] = time.now
    }

    fun firstPart(replyId: Int) {
        val turn = turn?.takeIf { it.replyId == replyId } ?: return
        if ("chunk_ready" !in turn.marks) turn.marks["chunk_ready"] = time.now
    }

    fun firstSound(replyId: Int) {
        val done = turn?.takeIf { it.replyId == replyId } ?: return
        done.marks["playing"] = time.now
        turn = null
        report(replyId, done.marks)
    }
}
