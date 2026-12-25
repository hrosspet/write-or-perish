package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.model.ToolCallMeta
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath

/**
 * A write tool call waiting for the person's approval (port of
 * `ToolApproval`, 2026-11-12): an AI reply in a thread that holds text the
 * person did not write asks before it changes their data.
 */
data class ToolApproval(
    val id: Int,
    val nodeId: Int? = null,
    /** The reply whose turn made the call: calls are grouped by it. */
    val turnNodeId: Int,
    val tool: String = "",
    val kinds: List<String> = emptyList(),
    val title: String,
    val stale: Boolean = false,
    val kind: String? = null,
    val artifactTitle: String? = null,
    val created: Boolean = false,
    val baseVersion: Int? = null,
    val currentVersion: Int? = null,
    /** The artifact's text diff: `same`, `add` or `del` lines. */
    val lines: List<Line> = emptyList(),
    val titleChange: FieldChange? = null,
    val descriptionChange: FieldChange? = null,
    val error: String? = null,
    val proposalNodeId: Int? = null,
    val proposalText: String? = null,
) {
    data class Line(val type: String, val text: String)

    data class FieldChange(val from: String?, val to: String) {
        fun line(label: String) = if (from == null) "$label: $to" else "$label: $from → $to"
    }

    val isArtifactWrite: Boolean get() = tool == ARTIFACT_TOOL

    val fieldChangeLines: List<String> get() = listOfNotNull(titleChange?.line("Title"), descriptionChange?.line("Description"))

    val versionNote: String? get() = if (isArtifactWrite && baseVersion != null) "Based on v$baseVersion" else null

    val staleNote: String?
        get() {
            if (!stale) return null
            if (!isArtifactWrite) return "Already applied or replaced."
            val name = artifactTitle ?: kind ?: "artifact"
            val now = currentVersion?.let { " (now v$it)" } ?: ""
            return "Your $name changed since$now. Approving would save nothing."
        }

    val canApprove: Boolean get() = !stale

    companion object {
        const val ARTIFACT_TOOL = "update_artifact"

        fun from(o: JsonObject): ToolApproval {
            val id = o.requireInt("id")
            val nodeId = o.int("node_id")
            fun change(key: String) = o.obj(key)?.let { FieldChange(it.string("from"), it.string("to", "")) }
            return ToolApproval(
                id = id,
                nodeId = nodeId,
                turnNodeId = o.int("turn_node_id") ?: nodeId ?: id,
                tool = o.string("tool", ""),
                kinds = (o["kinds"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList(),
                title = o.string("title") ?: o.string("tool", ""),
                stale = o.bool("stale", false),
                kind = o.string("kind"),
                artifactTitle = o.string("artifact_title"),
                created = o.bool("created", false),
                baseVersion = o.int("base_version"),
                currentVersion = o.int("current_version"),
                lines = (o["lines"] as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let { l -> Line(l.string("type", "same"), l.string("text", "")) } }
                    ?: emptyList(),
                titleChange = change("title_change"),
                descriptionChange = change("description_change"),
                error = o.string("error"),
                proposalNodeId = o.int("proposal_node_id"),
                proposalText = o.string("proposal_text"),
            )
        }

        /** A list where an element that does not decode is skipped (`decodeList`). */
        fun list(array: JsonArray?): List<ToolApproval> =
            array?.mapNotNull { (it as? JsonObject)?.let { o -> runCatching { from(o) }.getOrNull() } } ?: emptyList()

        fun list(objects: List<JsonObject>): List<ToolApproval> = objects.mapNotNull { runCatching { from(it) }.getOrNull() }
    }
}

/** One reply's waiting calls, oldest reply first. */
data class ToolApprovalGroup(val turnNodeId: Int, val items: List<ToolApproval>) {
    val reason: String get() = reason(items.flatMap { it.kinds })

    companion object {
        fun groups(items: List<ToolApproval>): List<ToolApprovalGroup> =
            items.groupBy { it.turnNodeId }.toSortedMap().map { (turn, calls) -> ToolApprovalGroup(turn, calls) }

        /** Why Loore asks, naming the kinds of text the person did not write. */
        fun reason(kinds: List<String>): String {
            val names = listOf(
                "other_user" to "another person's writing", "saved_reference" to "a saved reference", "glean" to "tweets from Glean",
                "errand" to "what an errand brought back",
            )
            val present = names.filter { it.first in kinds }.map { it.second }
            val list = when (present.size) {
                0 -> ""
                1 -> present[0]
                else -> present.dropLast(1).joinToString(", ") + " and " + present.last()
            }
            val source = if (list.isEmpty()) "" else " ($list)"
            return "This thread holds text you didn't write$source, so Loore asks before the AI changes your data."
        }
    }
}

/** "Waiting for your approval" / "Declined" in Actions taken. */
fun ToolCallMeta.approvalLabel(owner: Boolean = true): String? = when (status) {
    "pending_approval" -> if (owner) "Waiting for your approval" else "Waiting for approval"
    "rejected" -> "Declined"
    else -> null
}

val ToolCallMeta.approvalActionName: String
    get() = when (name) {
        "update_artifact" -> "Artifact change"
        "apply_todo_changes" -> "Todo changes"
        "apply_github_issue" -> "GitHub issue"
        "apply_feedback" -> "Feedback"
        "apply_share" -> "Share draft"
        else -> name.ifEmpty { "Action" }
    }

/**
 * A thread's waiting calls and the approval dialog (port of
 * `ToolApprovalsModel`): opens by itself 0.6 s after the first load or a
 * finished reply; "Later" decides nothing; Approve and Reject send
 * `POST /api/tool-approvals/<id>/approve|reject`, and each answer replaces
 * that reply's calls.
 */
class ToolApprovalsModel(
    private val api: ApiClient,
    /** A node of the thread, to list its calls with. The Voice screen moves it along as the conversation goes on. */
    var nodeId: Int,
    private val scope: CoroutineScope,
    private val autoOpenDelayMs: Long = 600,
) {
    data class State(
        val pending: List<ToolApproval> = emptyList(),
        val shownTurnId: Int? = null,
        val busy: Set<Int> = emptySet(),
        val errors: Map<Int, String> = emptyMap(),
    ) {
        val groups: List<ToolApprovalGroup> get() = ToolApprovalGroup.groups(pending)
        val shownGroup: ToolApprovalGroup? get() = shownTurnId?.let { turn -> groups.firstOrNull { it.turnNodeId == turn } }
        val waitingLine: String? get() = if (pending.isEmpty()) null else waitingLine(pending.size)
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    private var autoOpen: Job? = null

    /** An approved call's change shows where it lives (the Todo, the artifacts). */
    var onApproved: (ToolApproval) -> Unit = {}
    /** A reply's last call was decided: its "Actions taken" are new. */
    var onGroupDone: () -> Unit = {}
    /** A decision changed what waits (the Voice conversation lets Record go again once nothing does). */
    var onPendingChanged: (List<ToolApproval>) -> Unit = {}

    fun update(items: List<ToolApproval>, autoOpen: Boolean) {
        _state.update { s ->
            s.copy(
                pending = items,
                errors = s.errors.filterKeys { id -> items.any { it.id == id } },
                shownTurnId = s.shownTurnId?.takeIf { turn -> items.any { it.turnNodeId == turn } },
            )
        }
        if (autoOpen && items.isNotEmpty()) scheduleAutoOpen()
    }

    /** `GET /api/tool-approvals?node=<id>`. */
    suspend fun refresh(autoOpen: Boolean) {
        val list = try {
            api.get(ApiPath.TOOL_APPROVALS, listOf("node" to "$nodeId")) { ToolApproval.list(it["pending"] as? JsonArray) }
        } catch (e: ApiError) {
            return
        }
        update(list, autoOpen)
    }

    private fun scheduleAutoOpen() {
        autoOpen?.cancel()
        autoOpen = scope.launch {
            if (autoOpenDelayMs > 0) delay(autoOpenDelayMs)
            _state.update { s -> if (s.shownTurnId != null) s else s.copy(shownTurnId = s.groups.firstOrNull()?.turnNodeId) }
        }
    }

    /** The waiting line's Review: the oldest reply's calls. */
    fun review() = _state.update { it.copy(shownTurnId = it.groups.firstOrNull()?.turnNodeId) }

    /** "Later" (or a tap outside): nothing is decided. */
    fun later() {
        autoOpen?.cancel()
        _state.update { it.copy(shownTurnId = null) }
    }

    fun stop() {
        autoOpen?.cancel()
        autoOpen = null
    }

    suspend fun decide(item: ToolApproval, approve: Boolean) {
        val s = _state.value
        if (item.id in s.busy || (approve && !item.canApprove)) return
        _state.update { it.copy(busy = it.busy + item.id, errors = it.errors - item.id) }
        val turn = item.turnNodeId
        try {
            val path = if (approve) ApiPath.toolApprovalApprove(item.id) else ApiPath.toolApprovalReject(item.id)
            val (outcome, pending, error) = api.post(path) { o ->
                Triple(o.string("outcome", ""), ToolApproval.list(o["pending"] as? JsonArray), o.string("error"))
            }
            _state.update { st ->
                st.copy(
                    busy = st.busy - item.id,
                    pending = st.pending.filter { it.turnNodeId != turn } + pending,
                    errors = if (outcome == "failed") st.errors + (item.id to (error ?: NOT_RUN_MESSAGE)) else st.errors,
                )
            }
            if (outcome == "approved") onApproved(item)
        } catch (e: ApiError) {
            if (e.status == 404) {
                // Decided elsewhere already: dropped without a word, the list read again.
                _state.update { st -> st.copy(busy = st.busy - item.id, pending = st.pending.filter { it.id != item.id }) }
                refresh(autoOpen = false)
            } else {
                _state.update { st -> st.copy(busy = st.busy - item.id, errors = st.errors + (item.id to (e.serverMessage ?: NOT_RUN_MESSAGE))) }
                return
            }
        }
        val after = _state.value
        onPendingChanged(after.pending)
        if (after.shownTurnId == turn && after.pending.none { it.turnNodeId == turn }) {
            _state.update { it.copy(shownTurnId = null) }
            onGroupDone()
        }
    }

    companion object {
        const val NOT_RUN_MESSAGE = "Loore couldn't make this change. It still waits for your approval."

        fun waitingLine(count: Int) = if (count == 1) "1 change waits for your approval" else "$count changes wait for your approval"
    }
}
