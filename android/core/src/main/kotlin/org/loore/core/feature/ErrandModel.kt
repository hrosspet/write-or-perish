package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.loore.core.json.int
import org.loore.core.model.Errand
import org.loore.core.model.ErrandState
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState

/**
 * One errand's page (web `ErrandPage.js`, A.240; docs/ERRANDS.md): Loore's
 * questions, the note, the way, and how it ended. The sheet is what goes
 * out, word for word; only [send] sends, and it sends the text that stands
 * on the sheet in that moment, whatever was saved before.
 *
 * What the person did last wins: the server's text comes onto the sheet only
 * while nothing they wrote waits to be saved, and only from a question asked
 * after the last save had ended. The page's model is kept for the session, so
 * a text that could not be saved yet stays on the sheet through a tab switch,
 * a rotation or a lost connection. It expects its calls on one thread (the
 * app's main dispatcher).
 */
class ErrandModel(
    val id: Int,
    private val app: AppState,
    private val scope: CoroutineScope,
    private val offers: ErrandOffers? = null,
    private val prefetch: NodePrefetch? = null,
    private val pollMs: Long = POLL_MS,
    private val saveMs: Long = SAVE_MS,
    private val retryMs: Long = RETRY_MS,
    /** The page under this one is Voice, and the reply that stands there is this node. */
    private val inVoice: (Int) -> Boolean = { false },
) {
    enum class Saved(val text: String) {
        NOTHING(""),
        SAVED("Saved."),
        NOT_YET("Your changes are not saved yet."),
    }

    data class State(
        val errand: Errand? = null,
        /** Deleted, not theirs, or errands are off: the server says "not there" to all three. */
        val gone: Boolean = false,
        /** The page could not be read, and nothing is shown yet. */
        val loadProblem: String? = null,
        /** The sheet as it stands on the screen. */
        val text: String = "",
        val saved: Saved = Saved.NOTHING,
        val answers: List<String> = emptyList(),
        /** What stayed theirs before they struck it. */
        val struck: String = "",
        /** A press waits for its answer: a second one does nothing. */
        val busy: Boolean = false,
        /** "Send it" was pressed: the sheet is not changed any more. */
        val sending: Boolean = false,
        /** The note went out; the sheet leaves the page. */
        val leaving: Boolean = false,
        val problem: String? = null,
        /** "Delete" asks first. */
        val asks: Boolean = false,
    ) {
        val canSend: Boolean get() = text.isNotBlank() && !busy
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** How long the sheet takes to leave; 0 where the person turned animations off. */
    var leaveMs: Long = LEAVE_MS

    /** The note as the server last had it. It leaves out spaces at the ends of lines, so the sheet may differ from it without a change. */
    private var kept: String? = null

    /** The person wrote on the sheet since the last save that reached the server: also when they took it back again. */
    private var written = false
    private val unsaved: Boolean get() = written && _state.value.errand?.state == ErrandState.NOTE

    /** Grows with every press and with every save, when it begins and when it ends: an answer to a question asked before it is an old one. */
    private var epoch = 0

    /** What the page says about a text the server refused: over once a text is saved. */
    private var refusal: String? = null
    private var visible = false

    /** Deleted from here: nothing more is asked or saved. */
    private var closed = false
    private var watch: Job? = null
    private var timer: Job? = null
    private val saving = Mutex()

    // The page is there, or it isn't

    /** The page is on the screen (again): read it, and ask again while the server works on it. */
    fun appeared() {
        visible = true
        if (closed) {
            _state.update { it.copy(gone = true) }
            return
        }
        if (unsaved && _state.value.saved == Saved.NOT_YET) saveIn(0)
        if (watch?.isActive != true) watch = scope.launch { follow() }
    }

    /** The page left the screen, or the app did: what was typed in the last second is saved at once. */
    fun left() {
        visible = false
        watch?.cancel()
        watch = null
        if (timer?.isActive == true) saveIn(0)
    }

    /** "Try again" where the page could not be read. */
    fun readAgain() {
        watch?.cancel()
        _state.update { it.copy(loadProblem = null) }
        watch = scope.launch { follow() }
    }

    private suspend fun follow() {
        load()
        while (true) {
            _state.first { it.errand?.works == true && !it.gone && !it.busy }
            delay(pollMs)
            load()
        }
    }

    suspend fun load() {
        // A save under way comes first; once the note is out, the trail doesn't wait for one that hangs.
        if (_state.value.errand?.state == ErrandState.NOTE) saving.withLock { }
        val asked = epoch
        try {
            val errand = app.api.get(ApiPath.errand(id), poll = true, read = Errand::from)
            if (asked != epoch || closed) return
            _state.update { it.copy(gone = false, loadProblem = null) }
            show(errand)
        } catch (e: ApiError) {
            if (e.isCancelled || asked != epoch || closed) return
            when {
                e.isNotFound -> _state.update { it.copy(gone = true) }
                _state.value.errand == null -> _state.update { it.copy(loadProblem = Errands.problem(e)) }
                // What is shown stays, and the next ask follows.
            }
        }
    }

    /**
     * What the server says now. The sheet takes its text when that is another
     * one than before and nothing the person wrote waits to be saved. When the
     * note went out without what they wrote last (another phone sent it, or an
     * answer was lost), the page says so.
     */
    private fun show(errand: Errand) {
        val before = _state.value
        val wasNote = before.errand?.state == ErrandState.NOTE
        val takes = errand.state == ErrandState.NOTE && !unsaved && !(wasNote && errand.text == kept)
        val leftBehind = unsaved && errand.sent.isNotEmpty() && !Errands.sameWords(before.text, errand.sent)
        if (errand.state == ErrandState.NOTE) kept = errand.text else written = false
        _state.update {
            it.copy(
                errand = errand,
                text = if (takes) errand.text else it.text,
                problem = if (leftBehind) Errands.ALREADY_OUT else it.problem,
                answers = if (errand.state == ErrandState.QUESTIONS && it.answers.size != errand.questions.size) {
                    errand.questions.map { "" }
                } else {
                    it.answers
                },
            )
        }
    }

    // The note

    /** The person writes on the sheet; it is saved by itself after a pause. */
    fun change(text: String) {
        if (_state.value.sending || text == _state.value.text) return
        written = true
        _state.update { it.copy(text = text, saved = Saved.NOTHING) }
        saveIn(saveMs)
    }

    private fun saveIn(ms: Long) = saveAfter { delay(ms) }

    /**
     * Saves after [wait]. The timer is only what waits: a save under way is
     * none, so that it is neither cancelled nor taken for the next try. It is
     * kept before it starts, because on the screens' dispatcher it begins
     * within its launch.
     */
    private fun saveAfter(wait: suspend () -> Unit) {
        timer?.cancel()
        val next = scope.launch(start = CoroutineStart.LAZY) {
            wait()
            timer = null
            save()
        }
        timer = next
        next.start()
    }

    private suspend fun save() {
        val failed = saving.withLock {
            val text = _state.value.text
            if (closed || !unsaved || _state.value.sending) return
            try {
                val answer = put("text" to JsonPrimitive(text))
                if (answer.state == ErrandState.NOTE) kept = answer.text
                if (_state.value.text == text) written = false
                saved(answer)
                _state.update {
                    it.copy(saved = if (it.text == text) Saved.SAVED else Saved.NOTHING, problem = it.problem.takeIf { p -> p != refusal })
                }
                return
            } catch (e: ApiError) {
                e
            }
        }
        if (!failed.isCancelled) notSaved(failed)
    }

    /** A change on its way to the server: no question asked before it ended is answered with what is true after it. */
    private suspend fun put(field: Pair<String, JsonElement>): Errand {
        epoch += 1
        try {
            return app.api.put(ApiPath.errand(id), body(field), Errand::from)
        } finally {
            epoch += 1
        }
    }

    private suspend fun notSaved(e: ApiError) {
        val s = _state.value
        // Sent meanwhile: the change went out with the sheet, or belongs to a sheet that is gone.
        if (closed || s.sending || s.errand?.state != ErrandState.NOTE) return
        _state.update { it.copy(saved = Saved.NOT_YET) }
        when {
            e is ApiError.Transport || (e.status ?: 0) >= 500 -> tryLater()
            e.isNotFound -> Unit // the text stays on the screen; the next visit says that the errand is gone
            else -> {
                refused(e)
                if (e.status == 409) load()
            }
        }
    }

    /** The server's sentence about a text it did not take. */
    private fun refused(e: ApiError) {
        refusal = Errands.problem(e)
        _state.update { it.copy(problem = refusal) }
    }

    /** Saved when the connection is back, or after a while if there is one. */
    private fun tryLater() {
        if (timer?.isActive == true) return
        when {
            !app.online.value -> saveAfter { app.online.first { it } }
            visible -> saveIn(retryMs)
        }
    }

    /** The answer to a save counts while the note is still here: after "Send it" it is an old one. */
    private fun saved(errand: Errand) {
        val now = _state.value
        if (now.busy || now.errand?.state != ErrandState.NOTE || errand.state != ErrandState.NOTE) return
        _state.update { it.copy(errand = errand) }
    }

    /** "Strike it" and "Put it back": what stays theirs never goes out either way. */
    fun strike() {
        val s = _state.value
        val hers = s.errand?.hers ?: return
        if (hers.isNotEmpty()) _state.update { it.copy(struck = hers) }
        val next = if (hers.isEmpty()) s.struck.ifEmpty { return } else ""
        scope.launch {
            saving.withLock {
                try {
                    saved(put("hers" to JsonPrimitive(next)))
                } catch (e: ApiError) {
                    if (!e.isCancelled) _state.update { it.copy(saved = Saved.NOT_YET) }
                }
            }
        }
    }

    /** "Send it": exactly the text on the sheet goes out, whatever became of the last save. */
    fun send() {
        val text = _state.value.text
        if (!_state.value.canSend || _state.value.errand?.state != ErrandState.NOTE) return
        timer?.cancel()
        timer = null
        press(sending = true) {
            val sent = app.api.post(ApiPath.errand(id, "send"), body("text" to JsonPrimitive(text)), Errand::from)
            _state.update { it.copy(leaving = true) }
            delay(leaveMs)
            written = false // the whole sheet went out, whatever the server took out of it
            show(sent)
        }
    }

    // The questions

    fun answer(index: Int, text: String) = _state.update {
        it.copy(answers = it.answers.mapIndexed { i, a -> if (i == index) text else a })
    }

    fun sendAnswers() = press {
        show(app.api.post(ApiPath.errand(id, "answers"), body("answers" to JsonArray(_state.value.answers.map(::JsonPrimitive))), Errand::from))
    }

    // Stopping, trying again, deleting

    /** "Stop", and "Don't write it" while the note is being written: then nothing of it is kept. */
    fun stop() = press {
        val answer = app.api.post(ApiPath.errand(id, "stop")) { o -> if (o.int("id") != null) Errand.from(o) else null }
        if (answer == null) end() else show(answer)
    }

    /** "Try again" after the note could not be written. */
    fun retry() = press { show(app.api.post(ApiPath.errand(id, "retry"), read = Errand::from)) }

    fun askDelete(asks: Boolean) = _state.update { it.copy(asks = asks) }

    fun delete() = press {
        app.api.delete(ApiPath.errand(id)) { }
        end()
    }

    private fun end() {
        closed = true
        timer?.cancel()
        watch?.cancel()
        offers?.gone(id)
        // Only from this page: somebody who went on meanwhile is left where they are.
        if (app.router.path(app.router.selectedTab.value).lastOrNull() == AppRoute.Errand(id)) {
            _state.value.errand?.nodeId?.let { openSession(it, replace = true) }
        }
    }

    /** The person's word on it, given on this page. */
    fun judged(errand: Errand) {
        epoch += 1
        show(errand)
    }

    /**
     * A press and its answer: until it is there a second press does
     * nothing; when it did not work the page says why. After a lost answer,
     * or when the errand had moved on, the page asks how it stands.
     */
    private fun press(sending: Boolean = false, request: suspend () -> Unit) {
        if (_state.value.busy || closed) return
        epoch += 1
        val before = _state.value.errand
        _state.update { it.copy(busy = true, sending = sending, problem = null) }
        scope.launch {
            var failed: ApiError? = null
            try {
                request()
            } catch (e: ApiError) {
                failed = e
            } finally {
                epoch += 1
                _state.update { it.copy(busy = closed, sending = false, leaving = false) }
            }
            val error = failed?.takeIf { !it.isCancelled } ?: return@launch
            // A note the server can't send as it is: said until it is written differently.
            if (error.status == 400) refused(error) else _state.update { it.copy(problem = Errands.problem(error)) }
            if (error is ApiError.Transport || error.status == 409) load()
            val now = _state.value
            // It had arrived after all.
            if (error is ApiError.Transport && now.errand?.state != before?.state) {
                _state.update { it.copy(problem = it.problem.takeIf { p -> p == Errands.ALREADY_OUT }) }
            }
            if (unsaved) saveIn(saveMs)
        }
    }

    // Ways out

    /** "Back to the session", "Read all of it in your session". */
    fun toSession() {
        _state.value.errand?.sessionNodeId?.let { openSession(it, replace = false) }
    }

    /**
     * The session: the page this one was opened from when that is it (a
     * thread, or Voice while the reply stands there), else its thread.
     */
    private fun openSession(nodeId: Int, replace: Boolean) {
        val router = app.router
        val before = router.previousRoute
        val sameThread = (before as? AppRoute.Thread)?.id == nodeId
        when {
            sameThread || inVoice(nodeId) -> router.pop()
            replace && prefetch != null -> prefetch.open(nodeId, router) { router.replaceTop(AppRoute.Thread(nodeId)) }
            replace -> router.replaceTop(AppRoute.Thread(nodeId))
            prefetch != null -> prefetch.openThread(nodeId, router, app::open)
            else -> app.open(AppRoute.Thread(nodeId))
        }
    }

    companion object {
        const val POLL_MS = 3_000L
        const val SAVE_MS = 900L
        const val RETRY_MS = 3_000L
        const val LEAVE_MS = 420L

        internal fun body(vararg fields: Pair<String, JsonElement>) = JsonObject(mapOf(*fields))
    }
}

/**
 * The offers of errands under replies (web `ErrandOffer`), kept for the
 * session: "Write the note" and "Not now". Nothing goes out from here. What
 * was pressed counts for that reply until the server's own record says it.
 */
class ErrandOffers(private val app: AppState, private val scope: CoroutineScope) {
    data class Press(val busy: Boolean = false, val problem: String? = null, val errandId: Int? = null, val aside: Boolean = false)

    data class State(val presses: Map<Int, Press> = emptyMap(), val gone: Set<Int> = emptySet()) {
        /** How [offer] stands under the reply [nodeId]. */
        fun shown(nodeId: Int, offer: Errands.Offer): Shown {
            val press = presses[nodeId] ?: Press()
            val errandId = offer.errandId ?: press.errandId.takeIf { offer.waiting }
            return Shown(
                line = offer.line,
                waiting = offer.waiting && press.errandId == null && !press.aside,
                errandId = errandId?.takeIf { it !in gone },
                busy = press.busy, problem = press.problem,
            )
        }
    }

    data class Shown(val line: String, val waiting: Boolean, val errandId: Int?, val busy: Boolean, val problem: String?)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /**
     * "Write the note": its page opens, unless the person went elsewhere
     * meanwhile. [stay]: a voice session goes on, so the note is a link
     * instead of the next page.
     */
    fun write(nodeId: Int, stay: Boolean) {
        val tab = app.router.selectedTab.value
        val path = app.router.path(tab)
        press(nodeId) {
            val errand = app.api.post(ApiPath.ERRANDS, ErrandModel.body("node_id" to JsonPrimitive(nodeId)), Errand::from)
            set(nodeId) { it.copy(errandId = errand.id) }
            if (!stay && app.router.selectedTab.value == tab && app.router.path(tab) == path) app.open(AppRoute.Errand(errand.id))
        }
    }

    /** "Not now": the buttons go, the sentence stays in the reply. */
    fun setAside(nodeId: Int) = press(nodeId) {
        app.api.post(ApiPath.ERRANDS_ASIDE, ErrandModel.body("node_id" to JsonPrimitive(nodeId))) { }
        set(nodeId) { it.copy(aside = true) }
    }

    /** The errand was deleted: no link leads to it any more. */
    fun gone(errandId: Int) = _state.update { it.copy(gone = it.gone + errandId) }

    private fun press(nodeId: Int, request: suspend () -> Unit) {
        if (_state.value.presses[nodeId]?.busy == true) return
        set(nodeId) { it.copy(busy = true, problem = null) }
        scope.launch {
            try {
                request()
            } catch (e: ApiError) {
                if (!e.isCancelled) set(nodeId) { it.copy(problem = Errands.problem(e)) }
            } finally {
                set(nodeId) { it.copy(busy = false) }
            }
        }
    }

    private fun set(nodeId: Int, change: (Press) -> Press) =
        _state.update { it.copy(presses = it.presses + (nodeId to change(it.presses[nodeId] ?: Press()))) }
}

/**
 * The errand behind an entry it brought back (web `ErrandUnderResult`): Loore's
 * words for the place directly under the answer, and the person's word on
 * it. Null while it is not read, and when the errand was deleted or errands
 * are off: then only the entry's own text shows.
 */
class ErrandResultModel(
    val errandId: Int,
    private val app: AppState,
    private val scope: CoroutineScope,
    private val pollMs: Long = ErrandModel.POLL_MS,
) {
    private val _errand = MutableStateFlow<Errand?>(null)
    val errand: StateFlow<Errand?> = _errand.asStateFlow()
    private var watch: Job? = null

    fun appeared() {
        if (watch?.isActive == true) return
        watch = scope.launch {
            // Again while Loore writes, and after a lost connection: an answer
            // read without Loore's words on it misleads more often than not.
            while (read()) delay(pollMs)
        }
    }

    fun left() {
        watch?.cancel()
        watch = null
    }

    fun changed(errand: Errand) {
        _errand.value = errand
    }

    private suspend fun read(): Boolean = try {
        val errand = app.api.get(ApiPath.errand(errandId), poll = true, read = Errand::from)
        _errand.value = errand
        errand.state == ErrandState.AWAY
    } catch (e: ApiError) {
        if (e.isNotFound) _errand.value = null
        !e.isNotFound && !e.isCancelled && e.status != 401
    }
}

/**
 * "That's what I needed", or "Send it again" with what is missing (web
 * `ErrandJudgement`): most people want their own town or their own paper
 * looked at next. It goes into a new note that is read before it is sent,
 * like the first. One for the errand's page and for the session, so what is
 * typed stays.
 */
class ErrandJudgementModel(val errandId: Int, private val app: AppState, private val scope: CoroutineScope) {
    data class State(
        val busy: Boolean = false,
        val problem: String? = null,
        /** The field for what is missing. */
        val open: Boolean = false,
        val missing: String = "",
        /** A new note is there already, changed elsewhere: not written over. */
        val newer: Int? = null,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    fun open(open: Boolean) = _state.update { it.copy(open = open, problem = null, newer = null) }

    fun setMissing(text: String) = _state.update { it.copy(missing = text) }

    fun fine(onChange: (Errand) -> Unit) = press {
        onChange(app.api.post(ApiPath.errand(errandId, "fine"), read = Errand::from))
    }

    /** "Add it to the note": the new note opens, to be read before it goes. */
    fun again() {
        val tab = app.router.selectedTab.value
        val path = app.router.path(tab)
        press {
            val next = app.api.post(
                ApiPath.errand(errandId, "again"), ErrandModel.body("missing" to JsonPrimitive(_state.value.missing)), Errand::from,
            )
            _state.update { it.copy(open = false, missing = "") }
            if (app.router.selectedTab.value == tab && app.router.path(tab) == path) app.open(AppRoute.Errand(next.id))
        }
    }

    private fun press(request: suspend () -> Unit) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, problem = null, newer = null) }
        scope.launch {
            try {
                request()
            } catch (e: ApiError) {
                if (!e.isCancelled) {
                    _state.update { s ->
                        s.copy(problem = Errands.problem(e), newer = e.body?.takeIf { it.code == "newer" }?.let { (it.extra as? JsonObject)?.int("errand_id") })
                    }
                }
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }
}
