package org.loore.core.state

import kotlinx.coroutines.CompletableDeferred
import java.util.concurrent.ConcurrentHashMap

/**
 * The automatic reply to a new entry, where the app asks for it itself after
 * the entry is saved (Write New Entry without Agentic Reply, a thread page's
 * inline reply): once per press of Send (web `utils/askOnce.js`,
 * `docs/SEND-ONCE.md`). Two forms can get the entry of the same press: Send,
 * the form closed and opened again, Send. The second one gets the first one's
 * request. The key alone doesn't say it: a changed text has the same key and
 * is an entry of its own. A request that failed can be made again.
 */
class AskOnce {
    private val asked = ConcurrentHashMap<String, CompletableDeferred<Int>>()

    /** The reply's node, from [ask] or from an earlier one for the entry [entryId] of the press [sendKey] (null: no press). */
    suspend fun ask(sendKey: String?, entryId: Int, ask: suspend () -> Int): Int {
        if (sendKey == null) return ask()
        val press = "$sendKey $entryId"
        val request = CompletableDeferred<Int>()
        asked.putIfAbsent(press, request)?.let { return it.await() }
        try {
            return ask().also { request.complete(it) }
        } catch (e: Throwable) {
            asked.remove(press)
            request.completeExceptionally(e)
            throw e
        }
    }
}
