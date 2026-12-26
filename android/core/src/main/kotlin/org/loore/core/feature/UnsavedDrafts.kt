package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.ChosenSettings
import org.loore.core.model.Draft
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.UnsentText
import org.loore.core.state.UnsentTexts
import org.loore.core.state.WrittenUnder
import java.time.Instant
import java.util.UUID

/** Where a form writes: a new entry, the reply under one entry, or the edit of one. */
internal data class FormPlace(val nodeId: Int?, val parentId: Int?) {
    val isNewEntry: Boolean get() = nodeId == null && parentId == null
}

/**
 * A form's text and what the form knows of its draft at the server (`docs/DRAFTS.md`): one object, which goes from a
 * form that was closed to the next one at the place.
 */
internal class Writing(
    val place: FormPlace,
    /** Whose it is: another account can be signed in while it waits. */
    val account: Int?,
    /** Which form this is, for the server. */
    val key: String = UUID.randomUUID().toString(),
) {
    /** The form that has it, or had it last. */
    var form: DraftAutosaver? = null

    /** When that one was closed ([UnsavedDrafts.moment]); 0 while it is open. */
    var closedAt = 0L

    /** Goes up with each change of the text or of a setting chosen for it, saved or not. */
    var revision = 0

    /** The text of this form's draft; null while it has none. */
    var text: String? = null

    /** What each save says of the two settings (A.245); null: nothing. */
    var settings = ChosenSettings()

    /**
     * A reply or an edit: what its form showed when the text was changed last, also where nobody had chosen anything. A
     * new entry: the strictest of the account's defaults that the text has been under here (A.254).
     */
    var under = ChosenSettings()

    /** An edit: the entry's text that this is an edit of (#799). */
    var base: String? = null

    /** The recording whose text it is, and what is said about that. */
    var sessionId: String? = null
    var note: String? = null

    /** What that recording has, as the server named it with the draft; null once something was changed. */
    var recorded: ChosenSettings? = null

    /** The stored draft it goes on with, as the server named it last. */
    var version: String? = null

    /** That draft's row and time: a server from before names no version. */
    var row: Int? = null
    var savedAt: Instant? = null

    /** The revision that was deleted last. */
    var deleted = 0

    /** The save on its way. */
    var request: Deferred<Unit>? = null

    /** The server refused the last save: the same one again has no use. */
    var refused = false

    val isClosed: Boolean get() = closedAt != 0L

    /** As a form shows it; null: there is no text. */
    fun asDraft(): Draft? = text?.let {
        Draft(
            row ?: 0, it, nodeId = place.nodeId, parentId = place.parentId, updatedAt = savedAt, sessionId = sessionId,
            privacyLevel = settings.privacy, aiUsage = settings.aiUsage, note = note, version = version, recorded = recorded,
        )
    }

    /** Whether the two show the same draft. */
    fun isLike(other: Writing): Boolean = account == other.account && base == other.base && text == other.text &&
        version == other.version && (text == null || row == other.row)

    /** It shows the draft of [other] now. */
    fun takeFrom(other: Writing) {
        text = other.text
        settings = other.settings
        under = other.under
        sessionId = other.sessionId
        note = other.note
        recorded = other.recorded
        version = other.version
        row = other.row
        savedAt = other.savedAt
    }

    /** The text was sent or discarded. */
    fun empty() {
        text = null
        settings = ChosenSettings()
        under = ChosenSettings()
        sessionId = null
        note = null
        recorded = null
        version = null
        row = null
        savedAt = null
    }
}

/** The text and settings of a press of Send, and what the form knew of its draft then: the answer is for this. */
internal class Sent(
    /** When Send was pressed ([UnsavedDrafts.moment]). */
    val at: Long,
    val content: String,
    val settings: ChosenSettings,
    val sessionId: String?,
    val formKey: String,
    val revision: Int,
    val version: String?,
    /** The edit on offer then that was written on an older version of the entry: it goes with this one. */
    val olderEdit: Draft.OlderEdit?,
)

/** What a form is asked by the others at its place. */
internal interface OpenForm {
    val drafts: DraftAutosaver

    /** It can take over what is changed in another one: nothing of its own is under way in it. */
    val isIdle: Boolean

    /** Another form showed the same, and has another text or setting now; [drafts] has it already. */
    fun follow()

    /** Whether it holds something else than what was [sent]: a text or a setting changed since, or a recording. */
    fun holdsAnother(sent: Sent): Boolean

    /** It does, and what was [sent] is saved ([result]): its text stays, for an entry (or an edit) of its own. */
    fun stayOpen(sent: Sent, result: NodeFormResult)

    /** It doesn't: the same text goes here too. */
    fun letGo(sent: Sent)
}

/**
 * The writing forms the app has open or keeps for their next visit, what they have that the server doesn't yet, and
 * what they have on the way to it (port of the web's `openForms.js` and `unsavedDrafts.js`, `docs/DRAFTS.md`).
 *
 * A text that isn't saved yet stays until the server has it, or until the person sends or discards it: also when its
 * form is closed, and on this phone also when the app ends ([UnsentTexts]). It is saved when its form is closed,
 * tried again every [intervalMs] and at once when the connection is back, and the next form at the place goes on with
 * it. One for each sign-in session ([scope] is the session's), so nothing of it reaches another account.
 *
 * Forms at one place that show the same, with nothing of their own changed, stay the same (Text mode's behind Write
 * New Entry): what is written or chosen in one stands in the other before that one sends ([alike], [takeOver]).
 */
class UnsavedDrafts(
    private val api: ApiClient,
    private val scope: CoroutineScope,
    private val intervalMs: Long = 3_000,
    /** Whether the phone has a network. */
    internal val online: StateFlow<Boolean>? = null,
    private val onPhone: UnsentTexts? = null,
) {
    /** What was chosen for recordings, on its way to their own drafts. */
    internal val choices = RecordingChoices(scope)

    /** Keys of entries that are saved, until the phone's copy of them is forgotten ([org.loore.core.state.SendKeys]). */
    internal val spentKeys = mutableSetOf<String>()

    // Which came first

    private var moments = 0L

    /** Later each time: a change of a text, a press of Send, a form that closes. */
    internal fun moment(): Long = ++moments

    // The forms

    private val forms = LinkedHashSet<OpenForm>()

    /** Forms that don't know yet whether their Send has saved the entry, also when they were closed by then. */
    private val sending = mutableSetOf<OpenForm>()

    internal fun opened(form: OpenForm) {
        forms += form
    }

    internal fun closed(form: OpenForm) {
        forms -= form
    }

    internal fun formsAt(place: FormPlace): List<OpenForm> = forms.filter { it.drafts.place == place }

    internal fun isSending(form: OpenForm, yes: Boolean) {
        if (yes) sending += form else sending -= form
    }

    /** Whether a form at the [place], other than [form], doesn't know yet whether its Send has saved the entry. */
    internal fun othersSend(place: FormPlace, form: OpenForm): Boolean = sending.any { it !== form && it.drafts.place == place }

    /** The other forms at the place that show the same as [writing] does now and have changed nothing. */
    private fun alike(writing: Writing): List<OpenForm> = formsAt(writing.place).filter {
        val its = it.drafts.writing
        its !== writing && its.isLike(writing) && its !in unsaved && it.isIdle
    }

    /** Does [change] to [writing]; the forms that were like it are so afterwards. */
    internal fun <T> together(writing: Writing, change: () -> T): T {
        val alike = alike(writing)
        return change().also {
            alike.forEach { form ->
                form.drafts.writing.takeFrom(writing)
                form.follow()
            }
        }
    }

    /**
     * The text of [form] is about to be changed or discarded. Where it was written in another open form at the place and
     * isn't saved yet, that one has what is to be saved of it: [form] goes on with that, and the other one, which has
     * nothing of its own any more, follows like the rest.
     */
    internal fun takeOver(form: DraftAutosaver) {
        val writing = form.writing
        if (writing in unsaved) return
        val other = formsAt(writing.place).firstOrNull {
            val its = it.drafts.writing
            its !== writing && its in unsaved && its.isLike(writing) && its.settings == writing.settings && it.isIdle
        }?.drafts ?: return
        val its = other.writing
        // A recording whose text comes in with this change, or was let go of, is known to this form only.
        its.sessionId = writing.sessionId
        its.note = writing.note
        other.goOnWith(writing)
        form.goOnWith(its)
    }

    // What a new entry's text was written under (A.254)

    /** By the drafts' versions, the one noted last at the end. */
    private var notes = emptyList<WrittenUnder>()

    private fun keepNotes(writing: Writing, all: List<WrittenUnder>) {
        val kept = all.takeLast(MOST_NOTES)
        if (kept == notes) return
        notes = kept
        writing.account?.let { onPhone?.keepNotes(it, kept) }
    }

    /**
     * The server has the text of [writing]: what that is under stays on this phone. [was]: its draft's version before;
     * null: it had none, and a note without one is another draft's.
     */
    internal fun note(writing: Writing, was: String? = writing.version) {
        if (!writing.place.isNewEntry || writing.text == null) return
        val (its, others) = notes.partition { (was != null && it.version == was) || it.version == writing.version }
        keepNotes(writing, others + WrittenUnder(writing.version, its.strictestWith(writing.under)))
    }

    /**
     * What the text of [draft] was written under here, for the form of [writing], which takes it. One that has another
     * version now was changed elsewhere, or no answer came to its save. Which one it was isn't known, so the strictest
     * counts of those that aren't another draft's, and of the texts here that are of this one, or can be: no answer has
     * named their draft yet.
     */
    internal fun noted(draft: Draft, writing: Writing): ChosenSettings {
        if (!writing.place.isNewEntry) return ChosenSettings()
        notes.find { it.version == draft.version }?.let { return it.under }
        val (others, ofIt) = newHere().filter { it !== writing && it.account == writing.account }
            .partition { it.row != null && it.row != draft.id }
        val known = others.mapNotNull { it.version } + listOfNotNull(draft.olderDraft?.version)
        val (anothers, its) = notes.partition { it.version in known }
        keepNotes(writing, anothers)
        return ofIt.filter { it.text != null }.fold(its.strictestWith(ChosenSettings())) { all, one -> all.strictestWith(one.under) }
    }

    private fun List<WrittenUnder>.strictestWith(under: ChosenSettings) = fold(under) { all, one -> all.strictestWith(one.under) }

    /** The draft that had these [versions] is gone: sent or discarded. */
    internal fun forget(writing: Writing, versions: List<String?>) {
        if (writing.place.isNewEntry) keepNotes(writing, notes.filter { it.version !in versions })
    }

    /** The server has no draft at the place but those of the forms that are open here. */
    internal fun noneElse(writing: Writing) {
        if (!writing.place.isNewEntry) return
        val known = newHere().mapNotNull { it.version }
        keepNotes(writing, notes.filter { it.version in known })
    }

    /** The texts for a new entry that the forms here have, or had. */
    private fun newHere(): List<Writing> =
        formsAt(FormPlace(null, null)).map { it.drafts.writing } + unsaved.filter { it.place.isNewEntry }

    // What isn't saved

    private val unsaved = LinkedHashSet<Writing>()
    private var tries: Job? = null
    private var reading: Job? = null

    internal fun isUnsaved(writing: Writing): Boolean = writing in unsaved

    /** The [writing], or what is to be known of it, is another one than the server has. */
    internal fun keep(writing: Writing) {
        unsaved += writing
        val text = writing.text
        if (writing.account != null && text != null) {
            onPhone?.keep(
                UnsentText(
                    writing.account, writing.place.nodeId, writing.place.parentId, writing.key, writing.revision, text,
                    writing.settings, writing.base, writing.sessionId, writing.version, writing.row, writing.savedAt,
                    changedAt = Instant.now(), under = writing.under,
                ),
            )
        }
        startTries()
    }

    /** The server has the text, or it was sent or discarded. */
    internal fun settle(writing: Writing) {
        if (unsaved.remove(writing) && writing.account != null) onPhone?.remove(writing.account, writing.key)
    }

    /**
     * What an app that has ended left on this phone of [account]'s texts is here again, closed, and is saved now.
     * Returns once it is read.
     */
    suspend fun restore(account: Int?) {
        if (onPhone == null || account == null) return
        val job = reading ?: scope.launch {
            val left = onPhone.notesOf(account)
            notes = left.filter { one -> notes.none { it.version == one.version } } + notes
            onPhone.of(account).sortedBy { it.changedAt }.forEach { left ->
                unsaved += Writing(FormPlace(left.nodeId, left.parentId), account, left.key).apply {
                    closedAt = moment()
                    revision = left.revision
                    text = left.text
                    settings = left.settings
                    under = left.under
                    base = left.base
                    sessionId = left.sessionId
                    version = left.version
                    row = left.row
                    savedAt = left.savedAt
                }
            }
            tryAgain()
            if (unsaved.isNotEmpty()) startTries()
        }.also { reading = it }
        job.join()
    }

    /** Saves the text as it is now. One save at a time: while one is on its way, that one is returned. */
    internal fun save(writing: Writing): Job {
        writing.request?.let { return it }
        val request = scope.async { post(writing) }
        writing.request = request
        request.invokeOnCompletion { if (writing.request === request) writing.request = null }
        return request
    }

    /** Saves what isn't saved yet, after a save that is on its way. */
    internal suspend fun saveNow(writing: Writing) {
        writing.request?.join()
        if (writing in unsaved) save(writing).join()
    }

    /** The same, and the next form at the place asks for its draft after it. */
    internal fun saveSoon(writing: Writing): Job = scope.launch { saveNow(writing) }.also { putUnderWay(writing.place, it) }

    private suspend fun post(writing: Writing) {
        val revision = writing.revision
        val body = body(writing) ?: return
        writing.form?.saving(true)
        try {
            val saved = api.post(ApiPath.DRAFTS, body, Draft::from)
            writing.refused = false
            // Not when that text was sent or discarded meanwhile: its draft goes.
            if (writing.deleted < revision) {
                val alike = alike(writing)
                val was = writing.version
                writing.version = saved.version ?: writing.version
                writing.savedAt = saved.updatedAt ?: Instant.now()
                writing.row = saved.id
                note(writing, was)
                (alike.map { it.drafts } + listOfNotNull(writing.form)).forEach { it.saved(writing) }
            }
            writing.row = saved.id
            // A letter typed or a setting chosen meanwhile is still to be saved.
            if (writing.revision == revision) settle(writing) else if (writing in unsaved) keep(writing)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // It stays unsaved and is tried again.
            writing.refused = isRefusal(e)
        } finally {
            writing.form?.saving(false)
        }
    }

    private fun body(writing: Writing): JsonObject? {
        val text = writing.text ?: return null
        return buildJsonObject {
            put("content", text)
            writing.place.nodeId?.let { put("node_id", it) }
            writing.place.parentId?.let { put("parent_id", it) }
            writing.base?.let { put("base_content", it) }
            writing.settings.privacy?.let { put("privacy_level", it.raw) }
            writing.settings.aiUsage?.let { put("ai_usage", it.raw) }
            writing.account?.let { put("user_id", it) }
            put("form_key", writing.key)
            put("revision", writing.revision)
            writing.version?.let { put("continues", it) }
            writing.sessionId?.let { put("session_id", it) }
        }
    }

    /** Asked again it would be refused again. A sign-in that ended (401) or a server that is busy can take it later. */
    private fun isRefusal(e: Exception): Boolean = (e as? ApiError)?.status.let { it in 400..499 && it !in setOf(401, 408, 429) }

    private fun startTries() {
        if (tries?.isActive == true) return
        tries = scope.launch {
            // After a save that began before and may fail yet.
            val back = online?.let { launch { it.drop(1).filter { on -> on }.collect { canBeSaved().forEach(::saveSoon) } } }
            // A refusal stays one, so a closed form's text isn't sent to it again and again.
            while (canBeSaved().isNotEmpty()) {
                delay(intervalMs)
                tryAgain()
            }
            back?.cancel()
        }
    }

    private fun canBeSaved(): List<Writing> = unsaved.filter { !it.isClosed || !it.refused }

    private fun tryAgain() = canBeSaved().forEach { if (it.isClosed) putUnderWay(it.place, save(it)) else save(it) }

    // Forms that close and open

    /**
     * Its form is closed. What isn't saved of it is saved now and waits here for the next form at the place, unless
     * an open one shows the same: that one goes on with it.
     */
    internal fun leave(writing: Writing) {
        writing.closedAt = moment()
        if (writing !in unsaved) return
        alike(writing).firstOrNull()?.drafts?.goOnWith(writing)
        saveSoon(writing)
    }

    /** Whether a form that was closed at the [place] left something that isn't saved. */
    internal fun hasLeft(place: FormPlace): Boolean = unsaved.any { it.isClosed && it.place == place }

    /**
     * What a form that opens goes on with, if it [mayGoOn]: the text of the form that was closed last at its place, if
     * that isn't saved (an edit only on the same text of the entry), else [own]. Other texts there are saved now, so
     * that the server can offer them.
     */
    internal fun enter(own: Writing, mayGoOn: Boolean): Writing {
        val here = unsaved.filter { it !== own && it.place == own.place && it.account == own.account }
        val next = here.filter { mayGoOn && it.isClosed && it.base == own.base }.maxByOrNull { it.closedAt }
        here.filter { it !== next }.forEach(::saveSoon)
        next?.closedAt = 0
        // Also one that was refused while it was closed.
        if (next != null) startTries()
        return next ?: own
    }

    // On the way

    /** Counts the texts that were sent or discarded at a place, in any form. */
    private val deletions = mutableMapOf<FormPlace, Int>()

    internal fun deletionsAt(place: FormPlace): Int = deletions[place] ?: 0

    internal fun deletedAt(place: FormPlace) {
        deletions[place] = deletionsAt(place) + 1
    }

    private val underWay = mutableMapOf<FormPlace, MutableSet<Job>>()

    /** A form that opens at the [place] asks for its draft after this [request]. */
    internal fun putUnderWay(place: FormPlace, request: Job) {
        underWay.getOrPut(place, ::mutableSetOf) += request
        request.invokeOnCompletion { underWay[place]?.remove(request) }
    }

    /** Returns once what is on the way at the [place] has arrived, but doesn't wait forever for a connection that hangs. */
    internal suspend fun arrived(place: FormPlace) {
        val requests = underWay[place]?.toList().orEmpty()
        if (requests.isNotEmpty()) withTimeoutOrNull(LONGEST_WAIT_MS) { requests.joinAll() }
    }

    internal companion object {
        /** INTRODUCED HEURISTIC (the web's). */
        const val LONGEST_WAIT_MS = 5_000L

        /** INTRODUCED HEURISTIC (the web's and the iPhone's): of more drafts for a new entry nobody remembers what they were under. */
        const val MOST_NOTES = 20
    }
}
