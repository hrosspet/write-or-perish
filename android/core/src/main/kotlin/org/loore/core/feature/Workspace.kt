package org.loore.core.feature

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.json.array
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.text.JsText
import java.text.Collator
import java.time.Instant

/** One artifact from `GET /api/artifacts/` (placeholders have no id and no date). */
data class ArtifactDoc(
    val kind: String,
    val rowId: Int? = null,
    val title: String,
    val description: String? = null,
    val content: String = "",
    val generatedBy: String? = null,
    val createdAt: Instant? = null,
    /** The user may delete it (#603): custom kinds only; a list without the field offers no Delete. */
    val deletable: Boolean = false,
) {
    /** The kind has a saved version (the web checks `created_at`). */
    val exists: Boolean get() = createdAt != null

    companion object {
        fun from(o: JsonObject): ArtifactDoc? {
            val kind = o.string("kind") ?: return null
            return ArtifactDoc(
                kind = kind, rowId = o.int("id"), title = o.string("title", ""), description = o.string("description"),
                content = o.string("content", ""), generatedBy = o.string("generated_by"), createdAt = o.instant("created_at"),
                deletable = o.bool("deletable", false),
            )
        }
    }
}

/** `{artifacts, deleted_kinds}`. */
data class ArtifactList(val artifacts: List<ArtifactDoc>, val deletedKinds: List<String>) {
    companion object {
        fun from(o: JsonObject) = ArtifactList(
            o.objects("artifacts").mapNotNull(ArtifactDoc::from),
            o.array("deleted_kinds")?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList(),
        )
    }
}

/** A version id: a row id, or the prompts' synthetic `"default"` (v0). */
sealed interface VersionId {
    data class Row(val id: Int) : VersionId
    data object FileDefault : VersionId

    val rowId: Int? get() = (this as? Row)?.id
}

/** One row of a `…/versions` list (profile, todo, artifact, prompt), newest first. */
data class VersionSummary(
    val id: VersionId,
    val versionNumber: Int,
    val createdAt: Instant? = null,
    val generatedBy: String? = null,
    val generationType: String? = null,
    val sourceTokensUsed: Int? = null,
    val tokensUsed: Int? = null,
) {
    companion object {
        fun from(o: JsonObject): VersionSummary? {
            val raw = o["id"] as? JsonPrimitive ?: return null
            val id = when {
                raw.isString -> raw.content.toIntOrNull()?.let { VersionId.Row(it) } ?: VersionId.FileDefault
                else -> raw.content.toDoubleOrNull()?.toInt()?.let { VersionId.Row(it) } ?: return null
            }
            return VersionSummary(
                id, o.int("version_number") ?: o.string("version_number")?.toIntOrNull() ?: 0, o.instant("created_at"),
                o.string("generated_by"), o.string("generation_type"), o.int("source_tokens_used"), o.int("tokens_used"),
            )
        }

        /** `{versions: […]}`. */
        fun list(o: JsonObject): List<VersionSummary> = o.objects("versions").mapNotNull(::from)

        /** A version's text, whichever envelope key the route uses. */
        fun content(o: JsonObject): String {
            for (key in listOf("profile", "todo", "artifact", "prompt")) {
                (o[key] as? JsonObject)?.let { return it.string("content", "") }
            }
            return ""
        }
    }
}

/** Artifact kind ordering and naming (port of `ArtifactKinds.swift` / `utils/artifactKinds.js`). */
object ArtifactKinds {
    val builtinKindOrder = listOf("intentions", "predictions", "memory", "scratchpad", "ai_preferences")

    fun isBuiltinKind(kind: String) = kind in builtinKindOrder

    /** The web's `localeCompare` on the device's locale. */
    private fun collator(): Collator = Collator.getInstance()

    fun compare(kindA: String, titleA: String?, kindB: String, titleB: String?): Int {
        val ra = builtinKindOrder.indexOf(kindA).let { if (it < 0) Int.MAX_VALUE else it }
        val rb = builtinKindOrder.indexOf(kindB).let { if (it < 0) Int.MAX_VALUE else it }
        if (ra != rb) return ra.compareTo(rb)
        val a = titleA?.takeIf { it.isNotEmpty() } ?: kindA
        val b = titleB?.takeIf { it.isNotEmpty() } ?: kindB
        return collator().compare(a, b)
    }

    fun titleSortsBefore(a: String, b: String) = collator().compare(a, b) < 0

    val titleComparator: Comparator<String> get() = Comparator { a, b -> collator().compare(a, b) }

    /** "-" and "_" become spaces; the first ASCII word character after a non-word one is uppercased. */
    fun titleFromKind(kind: String): String {
        val out = StringBuilder()
        var previousIsWord = false
        for (ch in kind) {
            val c = if (ch == '-' || ch == '_') ' ' else ch
            val isWord = c in 'a'..'z' || c in 'A'..'Z' || c in '0'..'9' || c == '_'
            out.append(if (isWord && !previousIsWord && c in 'a'..'z') c.uppercaseChar() else c)
            previousIsWord = isWord
        }
        return out.toString()
    }

    private fun isSlugAlnum(c: Char) = c in 'a'..'z' || c in '0'..'9'

    /** The backend's `_KIND_RE`: `^[a-z0-9][a-z0-9_-]{0,47}$` (no trailing newline). */
    fun isValidKind(kind: String): Boolean {
        if (kind.isEmpty() || kind.length > 48 || !isSlugAlnum(kind[0])) return false
        return kind.drop(1).all { isSlugAlnum(it) || it == '_' || it == '-' }
    }

    /** The create form's filter: lowercase, then every UTF-16 unit outside `[a-z0-9_-]` becomes "-". */
    fun sanitizeKindInput(input: String): String =
        input.lowercase().map { if (isSlugAlnum(it) || it == '_' || it == '-') it else '-' }.joinToString("")
}

/** One bubble of the workspace row. */
data class WorkspaceBubble(val document: WorkspaceDocument, val title: String, val artifact: ArtifactDoc? = null)

enum class WorkspaceMenuItem { EDIT, DELETE }

/** The row's order, each bubble's menu, and the selection after a delete (#603). */
object WorkspaceMenu {
    /** Profile, Intentions, Todo, the other built-in kinds, the rest by title, then "+". */
    fun bubbles(artifacts: List<ArtifactDoc>): List<WorkspaceBubble> {
        val byKind = LinkedHashMap<String, ArtifactDoc>()
        artifacts.forEach { byKind.putIfAbsent(it.kind, it) }
        val pinned = ArtifactKinds.builtinKindOrder.filter { it != "intentions" }.mapNotNull { byKind[it] }
        val seen = HashSet<String>()
        val custom = artifacts.filter { !ArtifactKinds.isBuiltinKind(it.kind) && seen.add(it.kind) }
            .sortedWith { a, b -> ArtifactKinds.titleComparator.compare(label(a), label(b)) }
        val row = mutableListOf(WorkspaceBubble(WorkspaceDocument.Profile, "Profile"))
        byKind["intentions"]?.let { row += bubble(it) }
        row += WorkspaceBubble(WorkspaceDocument.Todo, "Todo")
        row += pinned.map(::bubble)
        row += custom.map(::bubble)
        row += WorkspaceBubble(WorkspaceDocument.Create, "+")
        return row
    }

    /** Custom artifacts: Edit and Delete (as the list's `deletable` says); the rest Edit; "+" nothing. */
    fun items(bubble: WorkspaceBubble): List<WorkspaceMenuItem> = when (bubble.document) {
        WorkspaceDocument.Create -> emptyList()
        WorkspaceDocument.Profile, WorkspaceDocument.Todo -> listOf(WorkspaceMenuItem.EDIT)
        is WorkspaceDocument.Artifact ->
            if (bubble.artifact?.deletable == true) listOf(WorkspaceMenuItem.EDIT, WorkspaceMenuItem.DELETE) else listOf(WorkspaceMenuItem.EDIT)
    }

    /** The next bubble after deleting the open [kind], or the previous when it was last; null when another was open. */
    fun selectionAfterDeleting(kind: String, active: WorkspaceDocument, row: List<WorkspaceBubble>): WorkspaceDocument? {
        val deleted = WorkspaceDocument.Artifact(kind)
        if (active != deleted) return null
        val documents = row.map { it.document }.filter { it != WorkspaceDocument.Create }
        val index = documents.indexOf(deleted)
        if (index < 0) return null
        if (index + 1 < documents.size) return documents[index + 1]
        return if (index > 0) documents[index - 1] else null
    }

    fun label(artifact: ArtifactDoc) = artifact.title.ifEmpty { artifact.kind }

    private fun bubble(artifact: ArtifactDoc) = WorkspaceBubble(WorkspaceDocument.Artifact(artifact.kind), label(artifact), artifact)
}

/**
 * The artifact list behind the bubbles (port of `ArtifactsStore`): shown at
 * once on every visit, refreshed in the background and after
 * `artifactsChanged`. Calls are expected on one thread.
 */
class ArtifactsStore(private val api: ApiClient) {
    data class State(val artifacts: List<ArtifactDoc> = emptyList(), val deletedKinds: List<String> = emptyList(), val loaded: Boolean = false)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    val artifacts: List<ArtifactDoc> get() = _state.value.artifacts
    val loaded: Boolean get() = _state.value.loaded

    private var inFlight: CompletableDeferred<Unit>? = null

    /** Bumped by every delete, so a list fetched before it is not applied. */
    private var deletes = 0

    /** `GET /api/artifacts/`. Errors keep the cached list. */
    suspend fun refresh() {
        inFlight?.let {
            it.await()
            return
        }
        val done = CompletableDeferred<Unit>()
        inFlight = done
        try {
            // A delete that lands while the list is on its way may still be in it: fetch once more.
            for (attempt in 0 until 2) {
                val deletesBefore = deletes
                try {
                    val list = api.get(ApiPath.ARTIFACTS, read = ArtifactList::from)
                    if (deletes != deletesBefore) continue
                    _state.value = State(list.artifacts, list.deletedKinds, loaded = true)
                } catch (e: ApiError) {
                    // The cached list stays (Profile and Todo still show).
                }
                return
            }
        } finally {
            inFlight = null
            done.complete(Unit)
        }
    }

    fun artifact(kind: String): ArtifactDoc? = artifacts.firstOrNull { it.kind == kind }

    /** The user deleted [kind] and has not made it again. */
    fun isDeleted(kind: String) = kind in _state.value.deletedKinds && artifact(kind) == null

    /**
     * The listed artifact; null for a deleted kind ("This artifact was
     * deleted."); else an empty one under its name, so a link to an unused
     * name opens an artifact the person can write.
     */
    fun resolve(kind: String): ArtifactDoc? {
        artifact(kind)?.let { return it }
        if (isDeleted(kind)) return null
        return ArtifactDoc(kind = kind, title = ArtifactKinds.titleFromKind(kind))
    }

    sealed interface DeleteResult {
        data object Deleted : DeleteResult
        data class Failed(val message: String) : DeleteResult
    }

    /** `DELETE /api/artifacts/<kind>`; a 404 saying it was already deleted counts as done. The list stays. */
    suspend fun delete(kind: String): DeleteResult = try {
        api.send(ApiRequest("DELETE", ApiPath.artifact(kind)))
        DeleteResult.Deleted
    } catch (e: ApiError) {
        val alreadyDeleted = e.isNotFound && (e.body?.extra?.get("deleted") as? JsonPrimitive)?.booleanOrNull == true
        if (alreadyDeleted) DeleteResult.Deleted else DeleteResult.Failed(e.userMessage(DELETE_FAILED_MESSAGE))
    }

    /** Drops [kind] from the list and remembers it as deleted. */
    fun markDeleted(kind: String) {
        deletes += 1
        _state.value = _state.value.let { s ->
            s.copy(artifacts = s.artifacts.filter { it.kind != kind }, deletedKinds = if (kind in s.deletedKinds) s.deletedKinds else s.deletedKinds + kind)
        }
    }

    companion object {
        const val DELETE_FAILED_MESSAGE = "Could not delete the artifact."
    }
}

/** The artifact page's texts and Save body (port of `ArtifactsPage`'s statics). */
object ArtifactTexts {
    const val NEWER_ARTIFACT_EDIT_MESSAGE =
        "There's a newer version of this artifact, so your edit wasn't saved. Your text is still here: copy it, leave this artifact and open it again, then apply your changes to the newer version."

    val kindBlurbs = mapOf(
        "memory" to "Durable facts the AI remembers about you across sessions. It updates this on its own as you talk.",
        "scratchpad" to "The AI's working notes for ongoing threads — where it left off, open questions.",
        "intentions" to "Your longer-running aspirations — noticed, clarified, and tracked together with the AI. Fulfilled or consciously released, both count.",
    )

    val kindEmptyIntros = mapOf(
        "intentions" to "Intentions are your longer-running aspirations — the communication layer between your conscious goals and your subconscious orientation: directional rather than specific, quietly shaping which opportunities you notice and reach for.",
        "ai_preferences" to "AI Interaction Preferences are your standing notes on how the AI should work with you — tone, style, boundaries, topics to leave alone — written by you or noted by the AI when you express one, and honored in every conversation.",
        "external_digest" to "The Saved References Digest is a compact topic map of the tweets and bookmarks you saved elsewhere and imported into Loore — the AI reads it to judge whether your references hold something relevant before searching them, and it rebuilds itself after each import.",
    )

    /** `description` → the kind's blurb → the generic line, plus " · last updated by …". */
    fun subtitle(artifact: ArtifactDoc): String {
        var text = artifact.description?.takeIf { it.isNotEmpty() } ?: kindBlurbs[artifact.kind]
            ?: "A persistent document shared between you and the AI."
        if (artifact.exists) text += " · last updated by ${updatedByLabel(artifact.generatedBy)}"
        return text
    }

    fun updatedByLabel(generatedBy: String?) = when (generatedBy) {
        "user", "manual" -> "edited manually"
        "agentic_session" -> "AI session"
        else -> generatedBy ?: ""
    }

    /** The Save's body; with [base] (the text the form opened on, #799) the server refuses it when the artifact changed since. */
    fun saveBody(content: String, description: String, base: String?): JsonObject = buildJsonObject {
        put("content", content)
        put("description", JsText.trim(description))
        put("generated_by", "user")
        base?.let { put("base_content", it) }
    }

    /** The delete dialog's text; the title is shown in bold. */
    fun deleteBody(title: String, unsavedEdits: Boolean): String =
        "$title and its version history will be removed. The AI will no longer see it." +
            if (unsavedEdits) " Your unsaved edits go with it." else ""
}

/** Parser for the intentions artifact (port of `IntentionsParser.swift` / `utils/intentions.js`). */
object IntentionsParser {
    data class Entry(val name: String, val status: String = "", val body: List<String> = emptyList(), val notes: List<String> = emptyList())
    data class Section(val title: String, val entries: List<Entry>)

    enum class Status { FULFILLED, RELEASED, INFERRED, ACTIVE }

    private val WS = JsText.WS
    private val h1 = Regex("^#$WS+(.+)")
    private val h2 = Regex("^##$WS+(.+)")
    private val note = Regex("^$WS*[-*]$WS+(.+)")
    private val starItalic = Regex("^\\*(.+)\\*$")
    private val underscoreItalic = Regex("^_(.+)_$")

    /**
     * "# " lines open sections, "## " lines open entries; an entry's first
     * italic line (before any body) is its status, "- "/"* " lines are notes,
     * other non-blank lines are body. Entries before any "# " go into "".
     */
    fun parse(md: String?): List<Section> {
        val sections = mutableListOf<Pair<String, MutableList<Entry>>>()
        var entry: Entry? = null
        fun flush() {
            entry?.let { e -> sections.lastOrNull()?.second?.add(e) }
            entry = null
        }
        for (raw in (md ?: "").split("\n")) {
            val line = JsText.trim(raw)
            val h2m = h2.find(raw)
            if (h2m != null) {
                flush()
                if (sections.isEmpty()) sections += "" to mutableListOf()
                entry = Entry(JsText.trim(h2m.groupValues[1]))
                continue
            }
            val h1m = h1.find(raw)
            if (h1m != null) {
                flush()
                sections += JsText.trim(h1m.groupValues[1]) to mutableListOf()
                continue
            }
            val current = entry ?: continue
            val n = note.find(raw)
            if (n != null) {
                entry = current.copy(notes = current.notes + JsText.trim(n.groupValues[1]))
                continue
            }
            if (line.isEmpty()) continue
            val italic = starItalic.find(line) ?: underscoreItalic.find(line)
            entry = if (italic != null && current.status.isEmpty() && current.body.isEmpty()) {
                current.copy(status = JsText.trim(italic.groupValues[1]))
            } else {
                current.copy(body = current.body + line)
            }
        }
        flush()
        return sections.map { (title, entries) -> Section(title, entries.toList()) }
    }

    fun statusState(status: String?): Status {
        val s = (status ?: "").lowercase()
        return when {
            "fulfilled" in s -> Status.FULFILLED
            "released" in s -> Status.RELEASED
            "inferred" in s || "unconfirmed" in s -> Status.INFERRED
            else -> Status.ACTIVE
        }
    }
}
