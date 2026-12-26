package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import org.loore.core.model.isContentChanged
import org.loore.core.net.ApiError

/**
 * Optimistic edits of one text (a checklist tick, the row "+"), saved only
 * over the text the screen shows (port of `ContentEditQueue.swift`, #795).
 * Each save sends the new text and its base (`base_content`); saves go one
 * after the other. A 409 `content_changed` undoes every edit still waiting
 * and says there is a newer version; any other failure undoes that edit and
 * names the reason. Calls are expected on one thread (the main dispatcher).
 */
class ContentEditQueue(private val scope: CoroutineScope) {
    class Target(
        /** The text on screen now; null when there is none to edit. */
        val onScreen: () -> String?,
        val show: (String) -> Unit,
        /** Sends the new text with its base; throws on failure. */
        val save: suspend (content: String, base: String) -> Unit,
        val notify: (String) -> Unit,
        val newerMessage: String,
    )

    private class Entry(val apply: (String) -> String, val failure: (String) -> String, val target: Target)

    private var base = ""
    private val pending = mutableListOf<Entry>()
    private var shown: String? = null
    private var chain: Job? = null

    /** Shows [edit] applied to the screen's text and queues its save. No change, no save. */
    fun apply(edit: (String) -> String, target: Target, failure: (String) -> String) {
        val current = target.onScreen() ?: return
        val next = edit(current)
        if (next == current) return
        if (pending.isEmpty()) base = current
        val entry = Entry(edit, failure, target)
        pending += entry
        shown = next
        target.show(next)
        val previous = chain
        chain = scope.launch {
            previous?.join()
            send(entry)
        }
    }

    /** An edit is shown and its save has not finished yet. */
    val isSaving: Boolean get() = chain?.isActive == true

    /** Resolves once every queued save has finished. */
    suspend fun settled() {
        chain?.join()
    }

    private suspend fun send(entry: Entry) {
        if (entry !in pending) return
        val base = this.base
        val content = entry.apply(base)
        if (content == base) {
            pending.remove(entry)
            return
        }
        try {
            entry.target.save(content, base)
            this.base = content
            pending.remove(entry)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val apiError = e as? ApiError
            if (apiError?.isContentChanged == true) {
                pending.clear()
                undo(base, entry.target)
                entry.target.notify(entry.target.newerMessage)
                return
            }
            pending.remove(entry)
            undo(pending.fold(base) { text, edit -> edit.apply(text) }, entry.target)
            val reason = apiError?.serverMessage ?: e.message ?: "unknown error"
            entry.target.notify(entry.failure(reason))
        }
    }

    /** Back to [text] on screen, unless something else (a reload) put another text there meanwhile. */
    private fun undo(text: String, target: Target) {
        if (target.onScreen() != shown) return
        shown = text
        target.show(text)
    }
}
