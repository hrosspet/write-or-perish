package org.loore.core.call

import org.loore.core.model.ToolCallMeta

/**
 * The screen after Stop, while Loore makes its closing turn (docs/LIVE-CALL.md, "The
 * closing turn"): the web's `call/closing.js`, with the same events. The screen is ready
 * again: Record is there, and what this says stands beside it. `CallConformanceTest` has
 * the web's cases.
 *
 * [placeId]: what the turn stands under (the entry of Stop, else Loore's last answer).
 */
class CallClosing(val replyId: Int, private val placeId: Int? = null, private val aloud: Boolean = false) {
    data class View(
        /** "Loore is noting this down." stands on the screen. */
        val line: Boolean = true,
        /** Its words so far. */
        val text: String? = null,
        /** What its tools did, for the cards; null until all is done. */
        val meta: List<ToolCallMeta>? = null,
        /** Its speech is to be played when it comes. */
        val plays: Boolean,
        /**
         * What the next conversation, and its recording, go under. The server understands a
         * reply's id also when that node is gone by then.
         */
        val parent: Int,
        /** Nothing more is asked. */
        val isOver: Boolean = false,
    )

    var view = View(plays = aloud, parent = replyId)
        private set

    private fun end(how: View) {
        view = how.copy(line = false, isOver = true)
    }

    private fun endWithout() = end(view.copy(text = null, plays = false, parent = placeId ?: replyId))

    /** What `llm-status` says of it. [isAloud]: false when there are no words to speak after all. */
    fun status(status: String?, content: String? = null, isAloud: Boolean? = null, meta: List<ToolCallMeta>? = null) {
        if (view.isOver) return
        // In the thread it stands as any reply that failed. Nothing is said here: what the
        // person said is saved.
        if (status == "failed" || status == "cancelled") return endWithout()
        if (!content.isNullOrEmpty()) view = view.copy(text = content)
        if (!(isAloud ?: aloud)) view = view.copy(plays = false)
        if (status == "completed") end(view.copy(meta = meta))
    }

    /** The status is 404 or 410: there was nothing to say. */
    fun gone() {
        if (!view.isOver) endWithout()
    }

    /** It gives no answer any more. */
    fun lost() {
        if (!view.isOver) end(view)
    }

    /**
     * The person presses Record. The turn goes on without the screen: its words are not
     * spoken any more, and its cards wait in the thread until the next conversation is over.
     */
    fun record() = end(view.copy(plays = false))

    companion object {
        const val NOTING_TEXT = "Loore is noting this down."
    }
}
