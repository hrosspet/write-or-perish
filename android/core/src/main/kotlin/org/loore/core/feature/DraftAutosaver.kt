package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.AIUsage
import org.loore.core.model.Draft
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import java.time.Duration
import java.time.Instant

/**
 * Server drafts for the writing form (port of `DraftAutosaver.swift`, the
 * web's `useDraft.js`): one draft per `(user, node_id)` for edits or
 * `(user, parent_id)` for new entries. Typing saves after a 1 s pause; a 3 s
 * interval also flushes; one save at a time; a failed save is retried on
 * the next tick. When the form leaves the screen or the app goes to the
 * background, the pending text is saved at once ([suspend], [flushInBackground]).
 * The privacy and AI usage chosen by hand are saved with the text (A.245).
 *
 * Like the iPhone's (a main-actor class), it expects its calls on one thread:
 * the app's main dispatcher, a single-thread dispatcher in tests.
 */
class DraftAutosaver(
    private val api: ApiClient,
    private val nodeId: Int?,
    private val parentId: Int?,
    base: String? = null,
    private val scope: CoroutineScope,
    val debounceMs: Long = 1_000,
    val intervalMs: Long = 3_000,
) {
    data class State(
        val draft: Draft? = null,
        val isLoaded: Boolean = false,
        val lastSaved: Instant? = null,
        val isSaving: Boolean = false,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    val draft: Draft? get() = _state.value.draft

    /**
     * An edit: the entry's text the form works on, sent with each save as
     * `base_content` (#799). New entries have none.
     */
    var base: String? = if (nodeId == null) null else base
        set(value) {
            field = if (nodeId == null) null else value
        }

    /** The row this form's text is saved in: "Discard draft" next to a kept older edit deletes only it (#766). */
    var savedId: Int? = null
        private set

    /** The server said at [load] that this place has no draft. False when it could not be asked. */
    var hasNone = false
        private set

    /** What waits to be saved: the text and the settings chosen by hand for it (null: not chosen). */
    private data class Unsaved(val content: String, val privacy: PrivacyLevel?, val aiUsage: AIUsage?)

    private var pending: Unsaved? = null
    private var debounceJob: Job? = null
    private var intervalJob: Job? = null
    private var inFlight: Deferred<Unit>? = null

    /** Whether text, or a setting chosen for it, is waiting to be saved. */
    val hasPendingChanges: Boolean get() = pending != null

    private val query: List<Pair<String, String>>
        get() = listOfNotNull(nodeId?.let { "node_id" to "$it" }, parentId?.let { "parent_id" to "$it" })

    /** `GET /api/drafts/?…` (404 = no draft). Starts the flush interval. */
    suspend fun load() {
        startInterval()
        try {
            val loaded = api.get(ApiPath.DRAFTS, query, read = Draft::from)
            savedId = loaded.id
            _state.update { it.copy(draft = loaded, lastSaved = loaded.updatedAt, isLoaded = true) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            hasNone = (e as? ApiError)?.isNotFound == true
            _state.update { it.copy(draft = null, isLoaded = true) }
        }
    }

    /**
     * Queues [content] (the form only calls this with non-blank text) with the settings chosen by hand for it:
     * they go along with every save. One not chosen is left out, and the server keeps what the draft has.
     */
    fun save(content: String, privacy: PrivacyLevel? = null, aiUsage: AIUsage? = null) {
        pending = Unsaved(content, privacy, aiUsage)
        debounceJob?.cancel()
        debounceJob = scope.launch {
            delay(debounceMs)
            flush()
        }
    }

    /** Saves the pending content now. A save in flight is awaited first, then whatever is still pending is saved. */
    suspend fun flush() {
        awaitInFlight()
        val unsaved = pending ?: return
        // In the form's scope, not the caller's: a cancelled debounce does not cancel a save on its way.
        val save = scope.async { post(unsaved) }
        inFlight = save
        save.invokeOnCompletion { if (inFlight === save) inFlight = null }
        save.await()
    }

    private suspend fun awaitInFlight() {
        while (true) {
            val running = inFlight ?: return
            running.await()
            if (inFlight === running) inFlight = null
        }
    }

    private suspend fun post(unsaved: Unsaved) {
        _state.update { it.copy(isSaving = true) }
        try {
            val body = buildJsonObject {
                put("content", unsaved.content)
                nodeId?.let { put("node_id", it) }
                parentId?.let { put("parent_id", it) }
                base?.let { put("base_content", it) }
                unsaved.privacy?.let { put("privacy_level", it.raw) }
                unsaved.aiUsage?.let { put("ai_usage", it.raw) }
            }
            val saved = api.post(ApiPath.DRAFTS, body, Draft::from)
            savedId = saved.id
            if (pending == unsaved) pending = null
            _state.update { it.copy(lastSaved = saved.updatedAt ?: Instant.now()) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Kept pending: the next interval tick (or the next flush) retries.
        } finally {
            _state.update { it.copy(isSaving = false) }
        }
    }

    /** The form left the screen: save what is pending now and stop the timers until [resume]. */
    suspend fun suspend() {
        debounceJob?.cancel()
        intervalJob?.cancel()
        intervalJob = null
        flush()
    }

    /** The form is on screen again: restart the retry interval. */
    fun resume() {
        if (intervalJob == null) startInterval()
    }

    /**
     * The app is going to the background (`ON_STOP`): save what is pending in
     * [appScope], which outlives the screen.
     */
    fun flushInBackground(appScope: CoroutineScope) {
        if (pending == null) return
        appScope.launch { flush() }
    }

    /** Stops the timers for good (the form is gone). */
    fun close() {
        debounceJob?.cancel()
        intervalJob?.cancel()
        intervalJob = null
    }

    /** `DELETE /api/drafts/?…` after a send or "Discard draft" (#425: a save on its way is awaited first). */
    suspend fun delete() {
        dropPending()
        try {
            api.send(ApiRequest("DELETE", ApiPath.DRAFTS, query))
        } catch (e: ApiError) {
            // Nothing to undo: the draft may already be gone.
        }
        cleared()
    }

    /** After an edit's Save (#799 review): this form's own row and the older edit it showed. */
    suspend fun deleteShown(also: Int?) {
        dropPending()
        val ids = listOfNotNull(savedId, also).toSortedSet()
        if (ids.isNotEmpty()) {
            try {
                api.send(ApiRequest("DELETE", ApiPath.DRAFTS, query + ids.map { "draft_id" to "$it" }))
            } catch (e: ApiError) {
                // Kept on the server; offered again next time.
            }
        }
        cleared()
    }

    /** "Discard draft" while an older edit is kept beside this form's text (#766): only this form's row goes. */
    suspend fun deleteOwn(keeping: Int) {
        dropPending()
        savedId?.let { if (it != keeping) deleteRow(it) }
        cleared()
    }

    /** `DELETE /api/drafts/?…&draft_id=`: one row of this place (an older edit discarded or used, #766). */
    suspend fun deleteRow(id: Int) {
        try {
            api.send(ApiRequest("DELETE", ApiPath.DRAFTS, query + ("draft_id" to "$id")))
        } catch (e: ApiError) {
            // Kept on the server; offered again next time.
        }
    }

    private suspend fun dropPending() {
        pending = null
        debounceJob?.cancel()
        // A save already on its way could land after the DELETE and bring the draft back.
        awaitInFlight()
    }

    private fun cleared() {
        savedId = null
        _state.update { it.copy(draft = null, lastSaved = null) }
    }

    private fun startInterval() {
        intervalJob?.cancel()
        intervalJob = scope.launch {
            while (isActive) {
                delay(intervalMs)
                if (pending != null && !_state.value.isSaving) flush()
            }
        }
    }

    companion object {
        /** "just now" / "Nm ago" / "Nh ago" (computed when shown, not a live clock). */
        fun timeAgo(date: Instant, now: Instant = Instant.now()): String {
            val seconds = Duration.between(date, now).seconds
            if (seconds < 60) return "just now"
            val minutes = seconds / 60
            if (minutes < 60) return "${minutes}m ago"
            return "${minutes / 60}h ago"
        }
    }
}
