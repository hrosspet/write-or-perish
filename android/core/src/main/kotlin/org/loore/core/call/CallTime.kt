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

/**
 * Something that is known later. What waits for it is called when it is known, at
 * once if it is already. On the call's thread.
 */
class CallLater<T : Any>() {
    constructor(value: T) : this() {
        known = value
    }

    private var known: T? = null
    private val waiting = ArrayList<(T) -> Unit>()

    val isKnown: Boolean get() = known != null

    fun set(value: T) {
        if (known != null) return
        known = value
        waiting.toList().forEach { it(value) }
        waiting.clear()
    }

    fun then(act: (T) -> Unit) {
        val value = known
        if (value != null) act(value) else waiting += act
    }
}

/** [then] when all of these are known, or after [ms] without them. */
fun CallTime.within(ms: Double, vararg all: CallLater<*>, then: () -> Unit) {
    var missing = all.size
    var isDone = false
    fun done() {
        if (isDone) return
        isDone = true
        then()
    }
    val timer = after(ms, ::done)
    fun known() {
        missing -= 1
        if (missing > 0) return
        timer.cancel()
        done()
    }
    if (all.isEmpty()) known() else all.forEach { later -> later.then { known() } }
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
