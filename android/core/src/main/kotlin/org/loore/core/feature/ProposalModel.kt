package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.LLMStatus
import org.loore.core.model.ToolCallMeta
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState

/**
 * The accept buttons of a proposal under an AI reply (port of
 * `ProposalCard.swift`'s actions; there is no reject): "Apply changes to my
 * Todo" (`POST /api/todo/apply-draft`, then `llm-status` every 2 s until the
 * merge ends), "Create issue", "Send feedback", "Save to shares". Each
 * state starts from the reply's `tool_calls_meta`, and an accept is written
 * back to it through [onApplied].
 */
class ProposalModel(
    private val app: AppState,
    private val nodeId: Int,
    private val scope: CoroutineScope,
    private val onApplied: (String, JsonObject) -> Unit = { _, _ -> },
    private val pollMs: Long = 2_000,
    /** The session's starts in flight: an accept is sent once, also from the page opened again (review 3, finding 4). */
    private val inFlight: LLMRequestsInFlight? = null,
) {
    private fun begin(action: String): Boolean = inFlight?.begin("proposal/$nodeId/$action") ?: true
    private fun end(action: String) {
        inFlight?.end("proposal/$nodeId/$action")
    }

    data class State(
        val applyStatus: String? = null,
        val applyError: String? = null,
        /** A failed todo merge leaves the proposal applicable (#434): "Apply again". */
        val canApplyAgain: Boolean = false,
        val issueStatus: String? = null,
        val issueError: String? = null,
        val issueUrl: String? = null,
        val issueNumber: Int? = null,
        val feedbackStatus: String? = null,
        val feedbackError: String? = null,
        val shareStates: Map<Int, String> = emptyMap(),
        val shareErrors: Map<Int, String> = emptyMap(),
        val metaSavedAll: Boolean = false,
        val metaSavedIndexes: List<Int> = emptyList(),
    ) {
        fun shareState(index: Int): String? = shareStates[index] ?: if (metaSavedAll || index in metaSavedIndexes) "completed" else null
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    private var poll: Job? = null

    /** Ticks and "+" only while the Todo changes are not applied or being applied. */
    val toggleable: Boolean get() = _state.value.applyStatus != "completed" && _state.value.applyStatus != "started"

    fun readMeta(meta: List<ToolCallMeta>?) {
        meta ?: return
        fun find(name: String) = meta.firstOrNull { it.name == name }
        _state.update { s0 ->
            var s = s0
            val todo = find("propose_todo")
            if (todo != null) {
                s = when (todo.applyStatus) {
                    "completed" -> s.copy(applyStatus = "completed")
                    "failed" -> s.copy(applyStatus = "error", applyError = todo.applyError ?: "Todo merge failed",
                        canApplyAgain = todo.raw.bool("retryable", false))
                    "started" -> s.copy(applyStatus = "started")
                    else -> s
                }
            } else if (find("apply_todo_changes")?.status == "success") {
                s = s.copy(applyStatus = "completed")
            }
            val issue = find("propose_github_issue")
            val applyIssue = find("apply_github_issue")
            if (issue?.applyStatus == "completed") {
                s = s.copy(issueStatus = "completed", issueUrl = issue.raw.string("issue_url"), issueNumber = issue.raw.int("issue_number"))
            } else if (applyIssue?.status == "success") {
                s = s.copy(issueStatus = "completed", issueUrl = applyIssue.raw.string("issue_url"), issueNumber = applyIssue.raw.int("issue_number"))
            }
            if (find("propose_feedback")?.applyStatus == "completed" || find("apply_feedback")?.status == "success") {
                s = s.copy(feedbackStatus = "completed")
            }
            val share = find("propose_share")
            if (share?.applyStatus == "completed" || find("apply_share")?.status == "success") {
                s = s.copy(metaSavedAll = true)
            } else {
                val indexes = (share?.raw?.get("saved_indexes") as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content?.toIntOrNull() }
                if (!indexes.isNullOrEmpty()) s = s.copy(metaSavedIndexes = indexes)
            }
            s
        }
    }

    fun applyTodo() {
        if (!begin("apply")) return
        _state.update { it.copy(applyStatus = "started") }
        scope.launch {
            try {
                app.api.send(org.loore.core.net.ApiRequest.json("POST", ApiPath.TODO_APPLY_DRAFT, buildJsonObject { put("llm_node_id", nodeId) }))
                pollApply()
            } catch (e: ApiError) {
                // Applied already from another device or tab: follow that merge.
                if (e.code == "todo_merge_started") {
                    pollApply()
                    return@launch
                }
                // Nothing started, so the proposal is still pending, unless the server found none (404).
                _state.update { it.copy(applyStatus = "error", applyError = e.userMessage("Todo update failed"), canApplyAgain = e.status != 404) }
            } finally {
                end("apply")
            }
        }
    }

    private fun pollApply() {
        poll?.cancel()
        poll = scope.launch {
            while (isActive) {
                delay(pollMs)
                val status = try {
                    app.api.get(ApiPath.llmStatus(nodeId), poll = true, read = LLMStatus::from)
                } catch (e: ApiError) {
                    continue
                }
                val todo = status.toolCallsMeta?.firstOrNull { it.name == "propose_todo" }
                when (todo?.applyStatus) {
                    "completed" -> {
                        _state.update { it.copy(applyStatus = "completed") }
                        onApplied("propose_todo", buildJsonObject { put("apply_status", "completed") })
                        app.signals.postTodoChanged()
                        return@launch
                    }
                    "failed" -> {
                        val retryable = todo.raw.bool("retryable", false)
                        val error = todo.applyError ?: "Todo merge failed"
                        _state.update { it.copy(applyStatus = "error", applyError = error, canApplyAgain = retryable) }
                        onApplied("propose_todo", buildJsonObject {
                            put("apply_status", "failed")
                            put("apply_error", error)
                            put("retryable", retryable)
                        })
                        return@launch
                    }
                }
            }
        }
    }

    fun createIssue() {
        if (!begin("issue")) return
        _state.update { it.copy(issueStatus = "started") }
        scope.launch {
            try {
                val (url, number) = app.api.post(ApiPath.GITHUB_CREATE_ISSUE, buildJsonObject { put("llm_node_id", nodeId) }) {
                    it.string("issue_url") to it.int("issue_number")
                }
                _state.update { it.copy(issueStatus = "completed", issueUrl = url, issueNumber = number) }
                onApplied("propose_github_issue", buildJsonObject {
                    put("apply_status", "completed")
                    put("issue_url", url)
                    put("issue_number", number)
                })
            } catch (e: ApiError) {
                _state.update { it.copy(issueStatus = "error", issueError = e.userMessage("Issue creation failed")) }
            } finally {
                end("issue")
            }
        }
    }

    fun sendFeedback() {
        if (!begin("feedback")) return
        _state.update { it.copy(feedbackStatus = "started") }
        scope.launch {
            try {
                val id = app.api.post(ApiPath.FEEDBACK_SUBMIT, buildJsonObject { put("llm_node_id", nodeId) }) { it.int("feedback_id") }
                _state.update { it.copy(feedbackStatus = "completed") }
                onApplied("propose_feedback", buildJsonObject {
                    put("apply_status", "completed")
                    put("feedback_id", id)
                })
            } catch (e: ApiError) {
                _state.update { it.copy(feedbackStatus = "error", feedbackError = e.userMessage("Feedback send failed")) }
            } finally {
                end("feedback")
            }
        }
    }

    fun saveShare(index: Int) {
        if (!begin("share/$index")) return
        _state.update { it.copy(shareStates = it.shareStates + (index to "started")) }
        scope.launch {
            try {
                val answer = app.api.post(ApiPath.SHARE_SAVE_PROPOSAL, buildJsonObject {
                    put("node_id", nodeId)
                    put("share_index", index)
                }) { it }
                _state.update { it.copy(shareStates = it.shareStates + (index to "completed")) }
                onApplied("propose_share", buildJsonObject {
                    put("apply_status", if (answer.string("status") == "completed") "completed" else "partial")
                    put("share_id", answer.obj("share")?.get("id") ?: JsonNull)
                    put("saved_indexes", answer["saved_indexes"] ?: JsonNull)
                })
            } catch (e: ApiError) {
                _state.update {
                    it.copy(shareStates = it.shareStates + (index to "error"), shareErrors = it.shareErrors + (index to e.userMessage("Saving the share failed")))
                }
            } finally {
                end("share/$index")
            }
        }
    }

    fun stop() {
        poll?.cancel()
    }

    companion object {
        /** Whether the reply has anything for the card to show. */
        fun shows(content: String, meta: List<ToolCallMeta>?, shareOnly: Boolean = false): Boolean {
            val parsed = ProposalParser.parseOrientResponse(content)
            fun has(name: String) = meta?.any { it.name == name } == true
            val hasTodo = parsed.completed != null || parsed.newTasks != null || parsed.priority != null
            return (!shareOnly && (hasTodo || has("propose_todo"))) ||
                (!shareOnly && ((parsed.issueTitle != null && parsed.issueDescription != null) || has("propose_github_issue"))) ||
                (!shareOnly && (parsed.feedback != null || has("propose_feedback"))) ||
                ProposalParser.parseShareBlocks(content).isNotEmpty() || has("propose_share") ||
                (!shareOnly && meta?.any { it.name == "update_ai_preferences" && it.status == "success" } == true)
        }
    }
}
