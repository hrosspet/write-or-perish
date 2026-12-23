package org.loore.app.call

import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import org.loore.core.call.CallTime
import org.loore.core.call.CallTimer
import kotlin.math.ceil

/** A call's time on the phone: everything of a call runs on the main thread. */
class MainCallTime : CallTime {
    private val handler = Handler(Looper.getMainLooper())

    // The time since the phone was started goes on evenly; the date may be set anew.
    private val startedAt = System.currentTimeMillis() - SystemClock.elapsedRealtime()

    override val now: Double get() = startedAt + SystemClock.elapsedRealtimeNanos() / 1e6

    override fun after(ms: Double, then: () -> Unit): CallTimer {
        val timer = CallTimer()
        handler.postDelayed({ if (!timer.isCancelled) then() }, ceil(maxOf(0.0, ms)).toLong())
        return timer
    }

    /** From any other thread to the call's. */
    fun onThread(act: () -> Unit) {
        handler.post(act)
    }
}
