package org.loore.core.audio

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Posts the latest of a stream of values at most once per [intervalMs], and
 * never the same value twice in a row; the last value always gets posted.
 *
 * Found on the emulator: the conversation's notification was updated on
 * every state change (the clock moves four times a second), Android's
 * notification rate limit (5 per second) dropped updates, and the dropped
 * one could be the last: the lock screen kept "Thinking…" after the turn
 * had ended. Main-thread confined.
 */
class Coalescer<T : Any>(
    private val scope: CoroutineScope,
    private val intervalMs: Long = 300,
    private val post: (T) -> Unit,
) {
    private var last: T? = null
    private var pending: T? = null
    private var job: Job? = null

    fun offer(value: T) {
        if (value == last && pending == null) return
        pending = value
        if (job?.isActive == true) return
        job = scope.launch {
            while (true) {
                val next = pending ?: break
                pending = null
                if (next != last) {
                    last = next
                    post(next)
                }
                delay(intervalMs)
            }
        }
    }

    /** Forget what was posted (the notification went away): the next value is posted even if equal. */
    fun reset() {
        job?.cancel()
        job = null
        last = null
        pending = null
    }
}
