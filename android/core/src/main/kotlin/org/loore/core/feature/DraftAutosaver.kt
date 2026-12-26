package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import org.loore.core.model.ChosenSettings
import org.loore.core.model.Draft
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.RecordingHooks
import org.loore.core.voice.InterruptedDraft
import java.time.Duration
import java.time.Instant

/**
 * The draft of one writing form (port of the web's `useDraft.js`, `docs/DRAFTS.md`): asked for when the form opens,
 * saved while the person writes ([debounceMs] after the last letter), deleted when the text was sent or discarded.
 * What the server doesn't have yet outlives the form ([UnsavedDrafts]).
 *
 * A place can have several forms, on this phone and elsewhere. So each names itself, counts its changes and says which
 * stored draft it goes on with ([Writing]); the server then never writes over or deletes a text for a form that hasn't
 * shown it. A server from before ignores that, and the form goes on as it did there.
 *
 * It expects its calls on one thread: the app's main dispatcher, a single-thread dispatcher in tests.
 */
class DraftAutosaver(
    private val api: ApiClient,
    private val nodeId: Int?,
    parentId: Int?,
    base: String? = null,
    private val scope: CoroutineScope,
    private val debounceMs: Long = 1_000,
    /** INTRODUCED HEURISTIC (the web's): how soon a question without an answer is asked again; then after twice as long each time. */
    private val againMs: Long = 3_000,
    private val unsavedDrafts: UnsavedDrafts = UnsavedDrafts(api, scope, againMs),
    /** This phone's recordings: they are not offered while it has them in hand (A.247). */
    private val recordings: RecordingHooks? = null,
    /** Who is signed in. */
    account: Int? = null,
) {
    data class State(
        val lastSaved: Instant? = null,
        val isSaving: Boolean = false,
        /** The server didn't say whether there is a draft. It is asked again. */
        val notChecked: Boolean = false,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    internal val place = FormPlace(nodeId, parentId.takeIf { nodeId == null })

    /** This form's text. When it opens it can take over what a closed one left; another form can take over this one's. */
    internal var writing = Writing(place, account).also { it.form = this }
        private set

    /** An edit: the entry's text the form works on, sent with each save as `base_content` (#799). New entries have none. */
    var base: String?
        get() = writing.base
        set(value) {
            writing.base = value.takeIf { nodeId != null }
        }

    init {
        this.base = base
    }

    private var debounce: Job? = null
    private var asking: Job? = null

    /** Another form has the text since this one was closed. */
    private val isTaken: Boolean get() = writing.form !== this

    /** The text of this form's draft; null while it has none. */
    val text: String? get() = writing.text

    /** The form's text is that of the recording [sessionId] (null: of none any more), and what is said about it. */
    internal fun holdRecording(sessionId: String?, note: String?) {
        if (isTaken) return
        writing.sessionId = sessionId
        writing.note = note
    }

    /** Whether text, or a setting chosen for it, waits to be saved. */
    val hasPendingChanges: Boolean get() = unsavedDrafts.isUnsaved(writing)

    // Opening

    /**
     * What a form that was closed here has left and the server doesn't have: this form goes on with it, unless
     * something was [begun] in it already. An edit has to know its entry's text for that ([entryRead]).
     */
    internal suspend fun open(entryRead: Job, begun: () -> Boolean): Draft? {
        unsavedDrafts.restore(writing.account)
        if (nodeId != null && unsavedDrafts.hasLeft(place)) entryRead.join()
        val next = unsavedDrafts.enter(writing, mayGoOn = !begun() && text == null)
        if (next === writing) return null
        goOnWith(next)
        return next.asDraft()
    }

    /** This form has the text of another one now, for the most part of a closed one; for the server it is the same form. */
    internal fun goOnWith(next: Writing) {
        next.form = this
        next.closedAt = 0
        writing = next
        _state.update { it.copy(lastSaved = next.savedAt, isSaving = next.request != null) }
    }

    /** What the server has at the place: text for the box, or to be offered beside it, and a recording that waits for the person. */
    internal class Found(val draft: Draft?, val recording: InterruptedDraft?, /** Nothing is there. */ val none: Boolean = false)

    /**
     * Asks what the server has at the place, after what is on its way there, and asks again by itself as long as there
     * is no answer. Returns after the first try; [answered] gets each answer.
     */
    internal suspend fun askUntilAnswered(answered: suspend (Found) -> Unit) {
        ask()?.let { answered(it) }
        if (!_state.value.notChecked || asking?.isActive == true) return
        asking = scope.launch {
            var wait = againMs
            while (_state.value.notChecked) {
                untilOnline(wait)
                wait = minOf(wait * 2, LONGEST_RETRY_MS)
                ask()?.let { answered(it) }
            }
        }
    }

    private var askedOffline = false

    /** Waits for [ms], or until the phone has a network again; it can have got it while the last question failed. */
    private suspend fun untilOnline(ms: Long) {
        if (askedOffline && unsavedDrafts.online?.value == true) return
        withTimeoutOrNull(ms) { unsavedDrafts.online?.drop(1)?.first { it } ?: awaitCancellation() }
    }

    /** Null: the server didn't say. */
    internal suspend fun ask(): Found? {
        unsavedDrafts.arrived(place)
        askedOffline = unsavedDrafts.online?.value == false
        // What this form knew when it asked: its own text isn't news.
        val known = Known(writing.version, writing.row, writing.text, hasPendingChanges)
        val before = unsavedDrafts.deletionsAt(place)
        val found = try {
            val more = listOfNotNull(recordings?.deviceKey?.let { "device_key" to it })
            val draft = api.get(ApiPath.DRAFTS, query(writing.key) + more, read = Draft::from)
            // The text so far of a recording that nobody ended is not loaded as if it were all of it (#389, A.247):
            // what was typed before it is (#1027). One that this phone records or still sends is left alone.
            val isRecording = draft.isUnfinishedRecording || draft.sessionId?.let { recordings?.hasInHand(it) } == true
            val text = if (isRecording) draft.lyingUnder else draft
            Found(if (text != null && isHere(text, known)) text.lyingUnder else text, draft.recordingOnOffer?.takeUnless(::isHere))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val error = e as? ApiError
            if (error?.isNotFound != true) {
                // No answer, or a server that can't answer now. A refusal stays one.
                _state.update { it.copy(notChecked = (error?.status ?: NO_ANSWER) >= NO_ANSWER) }
                return null
            }
            Found(null, error.body?.extra?.let { Draft.offered(JsonObject(it)) }?.takeUnless(::isHere), none = true)
        }
        // Sent or discarded meanwhile, here or in another form, the text can still be in an answer from before that.
        if (unsavedDrafts.deletionsAt(place) != before) return ask()
        if (found.none) unsavedDrafts.noneElse(writing)
        _state.update { it.copy(notChecked = false) }
        return found
    }

    private class Known(val version: String?, val row: Int?, val text: String?, val isUnsaved: Boolean)

    /**
     * Whether this form has that text already. A server from before names no version, and answers with the form's own
     * draft too: the row it goes on in.
     */
    private fun isHere(draft: Draft, known: Known): Boolean = when {
        draft.sessionId != null && draft.sessionId == writing.sessionId -> true
        draft.version != null -> draft.version == known.version
        else -> draft.id == known.row && (known.isUnsaved || draft.content == known.text)
    }

    private fun isHere(recording: InterruptedDraft): Boolean =
        recording.sessionId == writing.sessionId || recordings?.hasInHand(recording.sessionId) == true

    private val Draft.lyingUnder: Draft? get() = olderDraft?.asDraft()?.copy(entryUpdatedAt = entryUpdatedAt)

    /** The form shows this draft: its text is the form's now, and the next save goes on in it. */
    internal fun hold(draft: Draft) {
        unsavedDrafts.together(writing) {
            writing.text = draft.content
            writing.settings = draft.chosen
            writing.under = unsavedDrafts.noted(draft, writing)
            writing.sessionId = draft.sessionId
            writing.note = draft.note
            writing.recorded = draft.recorded
            writing.version = draft.version
            writing.row = draft.id
            writing.savedAt = draft.updatedAt
        }
        _state.update { it.copy(lastSaved = draft.updatedAt ?: it.lastSaved) }
    }

    /**
     * The form's text is under [its] now where nothing is chosen for it: the account's defaults changed, or the text was
     * taken from a draft (A.254). Nothing is saved for that at the server: the text can have been sent or changed on
     * another device meanwhile.
     */
    internal fun holdUnder(its: ChosenSettings) {
        if (isTaken || writing.text == null) return
        writing.under = its
        if (hasPendingChanges) unsavedDrafts.keep(writing)
        // An unsaved one that has no draft yet has it beside it.
        if (!hasPendingChanges || writing.version != null) unsavedDrafts.note(writing)
    }

    // Saving

    /**
     * The form's text, or a setting chosen for it, is another one now. [its]: what each save says of the two settings
     * (null: not chosen, the server keeps what the draft has); [under]: see [Writing.under]. Saved after a pause in the
     * typing, or at once.
     */
    fun save(content: String, its: ChosenSettings = ChosenSettings(), atOnce: Boolean = false, under: ChosenSettings = ChosenSettings()) {
        debounce?.cancel()
        if (isTaken) return
        unsavedDrafts.takeOver(this)
        unsavedDrafts.together(writing) {
            writing.text = content
            writing.settings = its
            writing.under = under
            // While the text has words of a recording, [its] are both, and what was chosen since is in them.
            writing.recorded = null
            writing.revision += 1
            unsavedDrafts.keep(writing)
        }
        if (atOnce) {
            saveSoon()
            return
        }
        debounce = scope.launch {
            delay(debounceMs)
            if (hasPendingChanges) saveSoon()
        }
    }

    /** Saves now what isn't saved yet, after a save that is on its way. */
    suspend fun flush() = unsavedDrafts.saveNow(writing)

    /** The same, for a form or an app that leaves the screen: a form that opens at the place waits for it. */
    fun saveSoon() {
        if (hasPendingChanges) unsavedDrafts.saveSoon(writing)
    }

    /** A save goes out with this form's text, or is answered. */
    internal fun saving(yes: Boolean) = _state.update { it.copy(isSaving = yes) }

    /** The server has the text of [from], which this form shows. */
    internal fun saved(from: Writing) {
        if (from !== writing) writing.takeFrom(from)
        _state.update { it.copy(lastSaved = from.savedAt) }
    }

    /** The form is closed. What isn't saved of it stays ([UnsavedDrafts.leave]). */
    fun close() {
        debounce?.cancel()
        asking?.cancel()
        if (!isTaken) unsavedDrafts.leave(writing)
    }

    // Deleting

    /**
     * The draft of the text that was [sent] goes: that is an entry now. What was written since stays, here and at the
     * server. [entryId]: a new entry or a reply; the server then takes an earlier state of its text along that another
     * form has left here. Without [sent]: the draft of the form's present text, unless another form has it by now.
     * [recording]: it was discarded with that recording's text.
     */
    internal fun delete(sent: Sent? = null, recording: String? = null, entryId: Int? = null): Job? {
        if (sent == null && isTaken) return null
        val writing = writing
        val revision = sent?.revision ?: writing.revision
        val version = if (sent == null) writing.version else sent.version
        val row = writing.row
        // Nothing was written here since the last deletion, or at all, and no draft or recording was taken over.
        if (revision == writing.deleted && version == null && row == null && recording == null) return null
        writing.deleted = revision
        unsavedDrafts.deletedAt(place)
        fun isUnchanged() = writing.revision == revision
        // What the text was written under is remembered until the server has deleted the draft: without that, or changed on
        // another device, it can come back. One whose save was never answered has no version.
        val versions = listOfNotNull(version, writing.version.takeIf { isUnchanged() })
        if (isUnchanged()) {
            if (versions.isEmpty()) unsavedDrafts.note(writing)
            debounce?.cancel()
            writing.empty()
            unsavedDrafts.settle(writing)
        }
        val request = scope.launch {
            // A save on its way must not arrive after the deletion and bring the draft back.
            writing.request?.join()
            val more = listOfNotNull(
                "revision" to "$revision", version?.let { "shown" to it }, recording?.let { "session_id" to it },
                entryId?.let { "entry_id" to "$it" },
                // A server from before deletes what this names, and without it every draft of the place: an edit's other
                // drafts stay (#799).
                (writing.row ?: row ?: 0.takeIf { nodeId != null })?.let { "draft_id" to "$it" },
            )
            val isDeleted = remove(query(sent?.formKey ?: writing.key) + more)
            if (isDeleted == true || isDeleted == false && versions.isEmpty()) {
                unsavedDrafts.forget(writing, versions.ifEmpty { listOf(null) })
            }
            if (isUnchanged()) {
                writing.row = null
                if (!isTaken) _state.update { it.copy(lastSaved = null) }
            }
        }
        unsavedDrafts.putUnderWay(place, request)
        return request
    }

    /** The draft on offer beside the form's text goes, and only that one. */
    internal fun discard(older: Draft.OlderEdit): Job {
        val which = listOfNotNull(older.version?.let { "shown" to it }, "draft_id" to "${older.id}")
        return scope.launch { remove(query(writing.key) + which) }.also { unsavedDrafts.putUnderWay(place, it) }
    }

    /** False: the server has none like that. Null: no answer; the draft stays there and is offered again. */
    private suspend fun remove(query: List<Pair<String, String>>): Boolean? = try {
        api.send(ApiRequest("DELETE", ApiPath.DRAFTS, query))
        true
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        if ((e as? ApiError)?.isNotFound == true) false else null
    }

    private fun query(key: String): List<Pair<String, String>> = listOfNotNull(
        place.nodeId?.let { "node_id" to "$it" }, place.parentId?.let { "parent_id" to "$it" }, "form_key" to key,
    )

    companion object {
        /** INTRODUCED HEURISTIC (the web's): the longest pause before the draft is asked for again. */
        const val LONGEST_RETRY_MS = 30_000L

        /** A server that can't answer now; no answer at all counts as one. */
        private const val NO_ANSWER = 500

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
