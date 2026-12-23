package org.loore.core.call

/**
 * The time of a live call, and what waits for it. One clock for all of its
 * parts, so that the tests can run whole calls in simulated time. Everything
 * of a call but the sound itself runs on one thread, the one this calls back on.
 */
interface CallTime {
    /** Milliseconds since 1970, never going back. */
    val now: Double

    fun after(ms: Double, then: () -> Unit): CallTimer
}

class CallTimer {
    @Volatile var isCancelled = false
        private set

    fun cancel() {
        isCancelled = true
    }
}

/** Again and again until cancelled. */
fun CallTime.every(ms: Double, act: () -> Unit): CallTimer {
    val timer = CallTimer()
    fun next() {
        after(ms) {
            if (timer.isCancelled) return@after
            act()
            if (!timer.isCancelled) next()
        }
    }
    next()
    return timer
}
