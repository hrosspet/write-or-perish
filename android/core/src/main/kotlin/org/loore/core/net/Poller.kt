package org.loore.core.net

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import org.loore.core.model.TaskStatus

/**
 * Polls a status route until it reaches a terminal state (port of
 * `Poller.swift`): fetch at once, then every [Options.intervalMs]; errors
 * are retried unless [Options.maxConsecutiveErrors] is set; gives up after
 * [Options.maxDurationMs]. A [wake] signal (the app coming back to the
 * foreground) cuts the wait short. Cancelling the caller cancels the poll.
 */
object Poller {
    data class Options(
        val intervalMs: Long = 2_000,
        val maxDurationMs: Long? = 30L * 60 * 1000,
        val maxConsecutiveErrors: Int = 0,
    )

    sealed interface Outcome<out T> {
        data class Finished<T>(val value: T) : Outcome<T>
        data class TimedOut<T>(val last: T?) : Outcome<T>
        data class Failed(val error: Throwable) : Outcome<Nothing>
        data object Cancelled : Outcome<Nothing>
    }

    suspend fun <T> run(
        options: Options = Options(),
        wake: Flow<*>? = null,
        clock: () -> Long = System::currentTimeMillis,
        fetch: suspend () -> T,
        isTerminal: (T) -> Boolean,
        onUpdate: suspend (T) -> Unit = {},
        onError: suspend (Throwable) -> Unit = {},
    ): Outcome<T> {
        val start = clock()
        var consecutiveErrors = 0
        var last: T? = null
        while (true) {
            try {
                val value = fetch()
                consecutiveErrors = 0
                last = value
                onUpdate(value)
                if (isTerminal(value)) return Outcome.Finished(value)
            } catch (e: ApiError) {
                if (e.isCancelled) return Outcome.Cancelled
                consecutiveErrors += 1
                onError(e)
                if (options.maxConsecutiveErrors > 0 && consecutiveErrors >= options.maxConsecutiveErrors) {
                    return Outcome.Failed(e)
                }
            }
            val cap = options.maxDurationMs
            if (cap != null && clock() - start >= cap) return Outcome.TimedOut(last)
            if (wake == null) {
                delay(options.intervalMs)
            } else {
                withTimeoutOrNull(options.intervalMs) { wake.first() }
            }
        }
    }

    /** [run] for answers with a task status: completed, failed and cancelled end it. */
    suspend fun <T> runStatus(
        options: Options = Options(),
        status: (T) -> TaskStatus?,
        fetch: suspend () -> T,
        onUpdate: suspend (T) -> Unit = {},
    ): Outcome<T> = run(options, fetch = fetch, isTerminal = { status(it)?.isTerminal == true }, onUpdate = onUpdate)
}
