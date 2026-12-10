package org.loore.core.feature

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.markdown.MarkdownEdits
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.time.Instant

/** The todo list's newest version (`GET /api/todo/` → `{todo}`). */
data class TodoDoc(
    val id: Int,
    val content: String,
    val generatedBy: String? = null,
    val createdAt: Instant? = null,
    val versionNumber: Int? = null,
    /** What every save sends back as `base_revision` (#477). */
    val revision: String? = null,
) {
    companion object {
        fun from(o: JsonObject) = TodoDoc(
            id = o.int("id") ?: 0, content = o.string("content", ""), generatedBy = o.string("generated_by"),
            createdAt = o.instant("created_at"), versionNumber = o.int("version_number"), revision = o.string("revision"),
        )

        fun envelope(o: JsonObject): TodoDoc? = o.obj("todo")?.let(::from)
    }
}

/** The list's `##` sections and their items, nested by indent (port of `TodoSections`). */
object TodoSections {
    data class Item(val checked: Boolean?, val text: String, val raw: String, val depth: Int, val children: List<Item> = emptyList())
    data class Section(val title: String, val items: List<Item>)

    private val WS = JsText.WS
    private val heading = Regex("^##$WS+(.+)")
    private val checkbox = Regex("^($WS*)- \\[([ xX])\\]$WS+(.+)")
    private val plain = Regex("^($WS*)- (.+)")

    private class MutableItem(val item: Item) {
        val children = mutableListOf<MutableItem>()
        fun freeze(): Item = item.copy(children = children.map { it.freeze() })
    }

    fun parse(content: String?): List<Section> {
        if (content.isNullOrEmpty()) return emptyList()
        val sections = mutableListOf<Pair<String, MutableList<MutableItem>>>()
        for (line in content.split("\n")) {
            val h = heading.find(line)
            if (h != null) {
                sections += JsText.trim(h.groupValues[1]) to mutableListOf<MutableItem>()
                continue
            }
            val box = checkbox.find(line)
            val match = box ?: plain.find(line) ?: continue
            if (sections.isEmpty()) sections += "" to mutableListOf<MutableItem>()
            val depth = match.groupValues[1].length / 2
            val item = if (box != null) {
                Item(box.groupValues[2] != " ", JsText.trim(box.groupValues[3]), line, depth)
            } else {
                Item(null, JsText.trim(match.groupValues[2]), line, depth)
            }
            val items = sections.last().second
            if (depth == 0 || !attach(MutableItem(item), depth - 1, items)) items += MutableItem(item)
        }
        return sections.map { (title, items) -> Section(title, items.map { it.freeze() }) }
    }

    /** Under the last item at [targetDepth] (walked down the last children, without recursion). */
    private fun attach(item: MutableItem, targetDepth: Int, items: MutableList<MutableItem>): Boolean {
        var level = items
        while (level.isNotEmpty()) {
            val last = level.last()
            if (last.item.depth == targetDepth) {
                last.children += item
                return true
            }
            if (last.children.isEmpty()) return false
            level = last.children
        }
        return false
    }

    fun countAll(items: List<Item>): Int = items.sumOf { 1 + countAll(it.children) }

    fun updatedByLabel(generatedBy: String?): String = when (generatedBy) {
        "user", "manual" -> "edited manually"
        "orient_session" -> "Orient session"
        "voice_session" -> "Voice"
        "revert" -> "reverted"
        "import" -> "imported"
        else -> generatedBy ?: ""
    }
}

/**
 * The todo document and its saves (port of `TodoModel.swift`). Every in-place
 * `PATCH` sends the revision of the list it edited (#477). A tick or the row
 * "+" is applied to the version the page shows and, refused (409
 * `todo_changed`), undone with a toast (#795). Quick-add re-fetches right
 * before its `PATCH`, applies its edit to the fresh list and, refused, to the
 * newest list once more (#430). The editor's Save sends the revision it was
 * opened on (#476); a refusal comes back as [SaveResult.Changed]. In-place
 * edits are saved one at a time, in tap order. Calls are expected on one thread.
 */
class TodoModel(private val app: AppState, private val scope: CoroutineScope) {
    private val _todo = MutableStateFlow<TodoDoc?>(null)
    val todo: StateFlow<TodoDoc?> = _todo.asStateFlow()
    private val _loading = MutableStateFlow(true)
    val loading: StateFlow<Boolean> = _loading.asStateFlow()

    /** The last todo the server returned. */
    private var confirmed: TodoDoc? = null

    private class PendingEdit(val apply: (String) -> String, val onShownVersion: Boolean)

    private val pending = mutableListOf<PendingEdit>()
    private var saveQueue: Job? = null

    /** The editor's texts kept by "Show the newest list" (#476). */
    private val _keptTexts = MutableStateFlow<List<String>>(emptyList())
    val keptTexts: StateFlow<List<String>> = _keptTexts.asStateFlow()

    sealed interface SaveResult {
        data object Saved : SaveResult
        data class Changed(val newest: TodoDoc) : SaveResult
        data object Failed : SaveResult
    }

    /** `GET /api/todo/`; the list stays on failure. */
    suspend fun fetch(): TodoDoc? {
        try {
            showServer(app.api.get(ApiPath.TODO, poll = true, read = TodoDoc::envelope))
        } catch (e: ApiError) {
            // The list shown stays.
        }
        _loading.value = false
        return _todo.value
    }

    /** `PUT /api/todo/ {content, generated_by:"user", base_revision}`: the editor's Save. */
    suspend fun save(content: String, base: TodoDoc?): SaveResult {
        if (JsText.trim(content).isEmpty()) return SaveResult.Failed
        val body = buildJsonObject {
            put("content", content)
            put("generated_by", "user")
            base?.revision?.let { put("base_revision", it) }
        }
        return try {
            showServer(app.api.put(ApiPath.TODO, body, TodoDoc::envelope))
            app.signals.postTodoChanged()
            SaveResult.Saved
        } catch (e: ApiError) {
            newestTodo(e)?.let { newest ->
                showServer(newest)
                return SaveResult.Changed(newest)
            }
            app.toasts.show("Couldn't save the todo list (${e.serverMessage ?: e.message ?: "Unknown error"})")
            SaveResult.Failed
        }
    }

    /** The raw editor: its text and the version it was opened on (null: the first list). */
    data class Editor(val text: String, val openedOn: TodoDoc?)

    private val _editor = MutableStateFlow<Editor?>(null)
    val editor: StateFlow<Editor?> = _editor.asStateFlow()

    /** The newest list a refused Save brought (#476): the question is open while set. */
    private val _conflict = MutableStateFlow<TodoDoc?>(null)
    val conflict: StateFlow<TodoDoc?> = _conflict.asStateFlow()

    private val _saving = MutableStateFlow(false)
    val saving: StateFlow<Boolean> = _saving.asStateFlow()

    fun openEditor(on: TodoDoc?) {
        _editor.value = Editor(on?.content ?: "", on)
    }

    fun setEditorText(text: String) {
        _editor.value = _editor.value?.copy(text = text)
    }

    fun closeEditor() {
        _editor.value = null
    }

    /**
     * The editor's Save over [base] (the version it opened on, or the newest
     * one for "Save mine anyway"). Saved closes the editor; a refusal opens
     * the question with the newest list.
     */
    suspend fun saveEditor(base: TodoDoc? = _editor.value?.openedOn) {
        val text = _editor.value?.text ?: return
        if (_saving.value) return
        _saving.value = true
        when (val result = save(text, base)) {
            SaveResult.Saved -> _editor.value = null
            is SaveResult.Changed -> _conflict.value = result.newest
            SaveResult.Failed -> {}
        }
        _saving.value = false
    }

    /** "Save mine anyway". */
    suspend fun saveMineAnyway() {
        val newest = _conflict.value ?: return
        _conflict.value = null
        saveEditor(newest)
    }

    /** "Show the newest list": the person's text is kept below; the editor gets the newest list. */
    fun showNewest() {
        val newest = _conflict.value ?: return
        _conflict.value = null
        _editor.value?.let { keep(it.text) }
        openEditor(newest)
    }

    /** "Keep editing". */
    fun dismissConflict() {
        _conflict.value = null
    }

    fun keep(text: String) {
        if (text !in _keptTexts.value) _keptTexts.value = _keptTexts.value + text
    }

    fun discardKept(index: Int) {
        if (index in _keptTexts.value.indices) _keptTexts.value = _keptTexts.value.toMutableList().also { it.removeAt(index) }
    }

    fun adopt(todo: TodoDoc?) = showServer(todo)

    /** Tick / untick by the item's stripped label; saved only on the version the page shows (#795). */
    suspend fun toggle(item: TodoSections.Item): Boolean {
        val key = JsText.trim(MarkdownEdits.stripInlineMarkdown(item.text))
        val checked = item.checked ?: false
        return patch("Couldn't save change — reverted", onShownVersion = true) { MarkdownEdits.toggleCheckbox(it, key, checked) }
    }

    /** The row "+": a sibling after the item and its subtree, on the version the page shows. */
    suspend fun insertAfter(item: TodoSections.Item, text: String): Boolean {
        val key = JsText.trim(MarkdownEdits.stripInlineMarkdown(item.text))
        return patch("Couldn't add task — reverted", skipUnchanged = true, onShownVersion = true) { MarkdownEdits.insertItemAfter(it, key, text) }
    }

    /** Quick-add to Today (made at the top when missing). False on failure (no toast, as on the web). */
    suspend fun quickAdd(task: String): Boolean {
        val clean = JsText.trim(task)
        if (clean.isEmpty() || _todo.value == null) return false
        return patch(null) { MarkdownEdits.appendItemToSection(it, "Today", clean, createAtStart = true) }
    }

    /** Optimistic in-place edit, then (after the edits before it) its `PATCH`. */
    suspend fun patch(failure: String?, skipUnchanged: Boolean = false, onShownVersion: Boolean = false, edit: (String) -> String): Boolean {
        val current = _todo.value ?: return false
        val optimistic = edit(current.content)
        if (skipUnchanged && optimistic == current.content) return false
        val entry = PendingEdit(edit, onShownVersion)
        pending += entry
        _todo.value = current.copy(content = optimistic)
        val previous = saveQueue
        val step = scope.async {
            previous?.join()
            if (onShownVersion) sendOnShownVersion(entry, current.content, failure) else send(entry, current.content, failure)
        }
        saveQueue = step
        return step.await()
    }

    private suspend fun sendOnShownVersion(entry: PendingEdit, fallback: String, failure: String?): Boolean {
        if (entry !in pending) return false
        return try {
            finish(entry, sendPatch(entry, confirmed, fallback))
            true
        } catch (e: ApiError) {
            if (newestTodo(e) != null) {
                // The ticks still waiting were made on the same version: undone too, with one toast.
                pending.removeAll { it.onShownVersion }
                showServer(confirmed)
                app.toasts.show(NEWER_TODO_MESSAGE, 8.0)
                return false
            }
            finish(entry, confirmed)
            failure?.let { app.toasts.show("$it (${e.serverMessage ?: e.message ?: "Unknown error"})") }
            false
        }
    }

    private suspend fun send(entry: PendingEdit, fallback: String, failure: String?): Boolean {
        val shownBase = confirmed
        var moved = false
        try {
            val fresh = app.api.get(ApiPath.TODO, poll = true, read = TodoDoc::envelope)
            if (fresh != null) {
                moved = fresh.revision != shownBase?.revision || fresh.content != shownBase?.content
                confirmed = fresh
            }
            var base = fresh
            var retried = false
            while (true) {
                try {
                    val saved = sendPatch(entry, base, fallback)
                    undoTicksMadeBefore(moved)
                    finish(entry, saved)
                    return true
                } catch (e: ApiError) {
                    val newest = newestTodo(e)
                    if (retried || newest == null) throw e
                    retried = true
                    moved = true
                    confirmed = newest
                    base = newest
                }
            }
        } catch (e: ApiError) {
            newestTodo(e)?.let {
                confirmed = it
                moved = true
            }
            undoTicksMadeBefore(moved)
            finish(entry, confirmed)
            failure?.let { app.toasts.show("$it (${e.serverMessage ?: e.message ?: "Unknown error"})") }
            return false
        }
    }

    private fun undoTicksMadeBefore(moved: Boolean) {
        if (!moved || pending.none { it.onShownVersion }) return
        pending.removeAll { it.onShownVersion }
        app.toasts.show(NEWER_TODO_SHOWN_MESSAGE, 8.0)
    }

    /** `PATCH /api/todo/ {content, base_revision}` with the edit applied to [base]. */
    private suspend fun sendPatch(entry: PendingEdit, base: TodoDoc?, fallback: String): TodoDoc? {
        val updated = entry.apply(base?.content ?: fallback)
        val body = buildJsonObject {
            put("content", updated)
            base?.revision?.let { put("base_revision", it) }
        }
        val answer = app.api.patch(ApiPath.TODO, body, TodoDoc::envelope)
        return answer ?: confirmed?.copy(content = updated)
    }

    private fun finish(entry: PendingEdit, server: TodoDoc?) {
        pending.remove(entry)
        showServer(server)
    }

    /** Shows [server] with the edits still being saved applied on top. */
    private fun showServer(server: TodoDoc?) {
        confirmed = server
        _todo.value = server?.let { s -> s.copy(content = pending.fold(s.content) { text, edit -> edit.apply(text) }) }
    }

    companion object {
        const val NEWER_TODO_MESSAGE =
            "There's a newer version of your todo list, so your change wasn't saved. Leave the list and open it again before continuing."
        const val NEWER_TODO_SHOWN_MESSAGE =
            "Your todo list changed elsewhere, so your change wasn't saved. The newest list is shown now: make your change again."

        /** The newest version a 409 `todo_changed` answer carries, or null. */
        fun newestTodo(error: ApiError): TodoDoc? {
            if (error.status != 409 || error.code != "todo_changed") return null
            val todo = error.body?.extra?.get("todo") as? JsonObject ?: return null
            return runCatching { TodoDoc.from(todo) }.getOrNull()
        }
    }
}
