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
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.AIUsage
import org.loore.core.model.Draft
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.RecordingHooks
import org.loore.core.voice.InterruptedDraft
import java.time.Duration
import java.time.Instant
import java.util.UUID

/**
 * What forms off the screen could not save, without a connection: the text and the settings chosen for it.
 * The next form at the place of a closed one goes on with them ([DraftAutosaver.load]). Until then each is
 * tried again every [intervalMs], as in an open form, unless the server refused it (4xx). One for each
 * session, so nothing of it reaches another account.
 */
class UnsavedDrafts(private val scope: CoroutineScope, private val intervalMs: Long = 3_000) {
    internal val savers = LinkedHashSet<DraftAutosaver>()

    /** What was chosen for recordings, on its way to their own drafts. */
    internal val choices = RecordingChoices(scope)
    private var retries: Job? = null

    internal fun add(saver: DraftAutosaver) {
        savers += saver
        if (retries?.isActive == true) return
        retries = scope.launch {
            while (savers.any { !it.refused }) {
                delay(intervalMs)
                saveAll()
            }
        }
    }

    internal suspend fun saveAll() = savers.filter { !it.refused }.forEach { it.saveLate() }
}

/**
 * Server drafts for the writing form (port of `DraftAutosaver.swift`, the
 * web's `useDraft.js`): one draft per `(user, node_id)` for edits or
 * `(user, parent_id)` for new entries. Typing saves after a 1 s pause; a 3 s
 * interval also flushes; one save at a time; a failed save is retried on
 * the next tick. When the form leaves the screen or the app goes to the
 * background, the pending text is saved at once ([suspend], [flushInBackground]);
 * what cannot be saved then is kept in [UnsavedDrafts].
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
    private val unsavedDrafts: UnsavedDrafts = UnsavedDrafts(scope),
    /** This phone's recordings: they are not offered while it has them in hand (A.247). */
    private val recordings: RecordingHooks? = null,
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

    /** A recording of this place that waits for the person, when the form opened. */
    var recordingOnOffer: InterruptedDraft? = null
        private set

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

    /** What waits to be saved: the text and the settings chosen by hand for it (null: not chosen). */
    private data class Unsaved(val content: String, val privacy: PrivacyLevel?, val aiUsage: AIUsage?)

    /** The server said at [load] that this place has no draft. False when it could not be asked. */
    var hasNone = false
        private set

    private var pending: Unsaved? = null
    private var debounceJob: Job? = null
    private var intervalJob: Job? = null
    private var inFlight: Deferred<Unit>? = null
    private var closed = false

    /** Texts (their hash codes) sent since the server's last answer: one of them may have arrived. */
    private val unanswered = mutableSetOf<Int>()

    /** The server refused the last request (4xx): the same one again has no use. */
    internal var refused = false
        private set

    /** Whether text, or a setting chosen for it, is waiting to be saved. */
    val hasPendingChanges: Boolean get() = pending != null

    private val query: List<Pair<String, String>>
        get() = listOfNotNull(nodeId?.let { "node_id" to "$it" }, parentId?.let { "parent_id" to "$it" })

    /**
     * What `GET /api/drafts/?…` said: text for the box (null: none), and a recording that waits for the person
     * beside it; or there was no answer. [none]: a 404, not even a recording's draft is there.
     */
    internal class Answer(val draft: Draft?, val came: Boolean, val recording: InterruptedDraft? = null, val none: Boolean = false)

    /**
     * What the server has for this place now (404: nothing). The text so far of a recording that nobody ended is
     * not loaded as if it were all of it (#389, A.247): what was typed before it is (#1027). One that this phone
     * records or still sends is left alone; the device's key says which recordings are this phone's.
     */
    internal suspend fun ask(): Answer = try {
        val asked = query + listOfNotNull(recordings?.deviceKey?.let { "device_key" to it })
        val found = api.get(ApiPath.DRAFTS, asked, read = Draft::from)
        val isInHand = found.sessionId?.let { recordings?.hasInHand(it) } == true
        val typed = if (isInHand || found.isUnfinishedRecording) typedBefore(asked) else Answer(found, came = true)
        Answer(typed.draft, typed.came, found.recordingOnOffer?.takeIf { recordings?.hasInHand(it.sessionId) != true })
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        val none = (e as? ApiError)?.isNotFound == true
        refused = !none && isRefusal(e)
        val body = (e as? ApiError)?.body?.extra?.let(::JsonObject)
        Answer(null, came = none, recording = if (none) body?.let(Draft::offered) else null, none = none)
    }

    /**
     * The text that lies under a recording. The server names it only to a form that names itself (docs/DRAFTS.md);
     * this form's other requests don't do that, so that they mean the drafts it was given. Nothing is recorded
     * into an edit.
     */
    private suspend fun typedBefore(asked: List<Pair<String, String>>): Answer {
        if (nodeId != null) return Answer(null, came = true)
        val named = asked + ("form_key" to UUID.randomUUID().toString())
        return try {
            Answer(api.get(ApiPath.DRAFTS, named, read = Draft::from).olderDraft?.asDraft(), came = true)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Answer(null, came = false)
        }
    }

    /** [draft] is the form's now. */
    internal fun hold(draft: Draft) {
        savedId = draft.id
        _state.update { it.copy(draft = draft, lastSaved = draft.updatedAt ?: it.lastSaved) }
    }

    private fun isRefusal(e: Exception): Boolean = (e as? ApiError)?.status in 400..499

    /**
     * `GET /api/drafts/?…` (404 = no draft). Starts the flush interval. Where a closed form left something it
     * could not save, this one goes on with that ([goesOnWith]; an edit form has to know its entry's text for
     * it: once [entryRead] is done).
     */
    suspend fun load(entryRead: Job? = null) {
        startInterval()
        val before = unsavedDrafts.savers.firstOrNull { it.closed && it.nodeId == nodeId && it.parentId == parentId }
        val left = before?.handOver()
        val answer = ask()
        var draft = answer.draft
        recordingOnOffer = answer.recording
        draft?.let { savedId = it.id }
        if (before != null && left != null) {
            entryRead?.join()
            if (goesOnWith(before, answer)) draft = goOn(before, left, draft)
        }
        hasNone = answer.none && draft == null
        _state.update { it.copy(draft = draft, lastSaved = draft?.updatedAt ?: it.lastSaved, isLoaded = true) }
    }

    /** Saves [left] now and reads the draft again, so that the server says which settings stand; without an answer, as it was left. */
    private suspend fun goOn(before: DraftAutosaver, left: Unsaved, known: Draft?): Draft {
        savedId = savedId ?: before.savedId
        unanswered += before.unanswered
        pending = left
        flush()
        return (if (pending == null) ask().draft else null)
            ?: (known ?: Draft(0, nodeId = nodeId, parentId = parentId, updatedAt = before.state.value.lastSaved))
                .copy(content = left.content, privacyLevel = left.privacy, aiUsage = left.aiUsage)
    }

    /** The next form at this place takes over what waits here, once a save on its way is through. */
    private suspend fun handOver(): Unsaved? {
        unsavedDrafts.savers -= this
        awaitInFlight()
        return pending.also { pending = null }
    }

    /**
     * Whether this form goes on with what the closed one could not save: not when the draft or the entry was
     * changed elsewhere since, and not over words typed here before the answer came.
     */
    private fun goesOnWith(before: DraftAutosaver, answer: Answer): Boolean =
        !(answer.came && before.changedElsewhere(answer.draft)) && answer.draft?.olderThanEntry != true &&
            before.base == base && pending == null

    /** Whether the server's [draft] (null: none) is another one than this form last knew or sent. */
    private fun changedElsewhere(draft: Draft?): Boolean =
        draft?.updatedAt != _state.value.lastSaved && (draft == null || draft.content.hashCode() !in unanswered)

    /** Tries again to save what waits, but not over a draft that was changed elsewhere since. */
    internal suspend fun saveLate() {
        awaitInFlight()
        if (pending == null) return
        val answer = ask()
        if (!answer.came) return
        if (changedElsewhere(answer.draft)) unsavedDrafts.savers -= this else flush()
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
            unanswered.clear()
            if (pending == unsaved) dropped()
            _state.update { it.copy(lastSaved = saved.updatedAt ?: Instant.now()) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Kept pending: the next interval tick (or the next flush) retries.
            if ((e as? ApiError)?.status == null) unanswered += unsaved.content.hashCode()
            refused = isRefusal(e)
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
        if (pending != null) unsavedDrafts.add(this)
    }

    /** The form is on screen again: restart the retry interval. */
    fun resume() {
        unsavedDrafts.savers -= this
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

    /**
     * Stops the timers for good (the form is gone). What is not saved waits for the next form at this place,
     * unless the form was closed while its entry is being sent ([sending]).
     */
    fun close(sending: Boolean = false) {
        debounceJob?.cancel()
        intervalJob?.cancel()
        intervalJob = null
        closed = !sending
        if (closed && pending != null) unsavedDrafts.add(this)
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

    /** Nothing waits to be saved any more. */
    private fun dropped() {
        pending = null
        unsavedDrafts.savers -= this
    }

    private suspend fun dropPending() {
        dropped()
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
