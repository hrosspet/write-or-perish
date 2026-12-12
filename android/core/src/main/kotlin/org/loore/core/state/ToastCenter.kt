package org.loore.core.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * App-wide toasts (port of `ToastCenter`): plain strings, a bottom stack,
 * tap to dismiss, 3 s by default. A lasting toast has no time limit.
 */
class ToastCenter(private val scope: CoroutineScope) {
    data class Toast(val id: Int, val message: String, val lasting: Boolean = false)

    private val _toasts = MutableStateFlow<List<Toast>>(emptyList())
    val toasts: StateFlow<List<Toast>> = _toasts.asStateFlow()
    private var nextId = 0

    /** Screen readers hear the toast (the app sets this to a live-region announcement). */
    var announce: ((String) -> Unit)? = null

    fun show(message: String, durationSeconds: Double = 3.0): Int {
        val id = synchronized(this) { ++nextId }
        _toasts.update { it + Toast(id, message) }
        announce?.invoke(message)
        scope.launch {
            delay((durationSeconds * 1000).toLong())
            dismiss(id)
        }
        return id
    }

    /** A message that stays until dismissed; the same one showing is not added again. */
    fun showLasting(message: String): Int {
        _toasts.value.firstOrNull { it.lasting && it.message == message }?.let { return it.id }
        val id = synchronized(this) { ++nextId }
        _toasts.update { it + Toast(id, message, lasting = true) }
        announce?.invoke(message)
        return id
    }

    fun dismiss(id: Int) = _toasts.update { list -> list.filterNot { it.id == id } }

    fun clear() {
        _toasts.value = emptyList()
    }
}

/**
 * Cross-screen signals (port of `AppSignals`): counters that screens collect
 * instead of reloading each other.
 */
class AppSignals {
    val todoChanged = MutableStateFlow(0)
    val artifactsChanged = MutableStateFlow(0)
    val nodeCreated = MutableStateFlow(0)
    val logChanged = MutableStateFlow(0)
    val referencesChanged = MutableStateFlow(0)

    @Volatile
    var lastCreatedNodeId: Int? = null
        private set

    fun postNodeCreated(id: Int) {
        lastCreatedNodeId = id
        nodeCreated.update { it + 1 }
    }

    fun postLogChanged() = logChanged.update { it + 1 }
    fun postTodoChanged() = todoChanged.update { it + 1 }
    fun postArtifactsChanged() = artifactsChanged.update { it + 1 }
    fun postReferencesChanged() = referencesChanged.update { it + 1 }

    /**
     * Disconnect X may have ended the X bookmarks connection (#815): Import's
     * X Bookmarks card reads its status again.
     */
    val xBookmarksChanged = MutableStateFlow(0)
    fun postXBookmarksChanged() = xBookmarksChanged.update { it + 1 }

    /**
     * A change waiting for approval was decided on a thread page: a Voice
     * conversation waiting for it asks the server again, and so does the
     * announcement at the end of the loaded queue (the iPhone's
     * `toolApprovalsDecidedElsewhere`).
     */
    val approvalsDecided = MutableStateFlow(0)
    fun postApprovalsDecided() = approvalsDecided.update { it + 1 }
}
