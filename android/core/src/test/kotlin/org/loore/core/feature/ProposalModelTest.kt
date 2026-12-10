package org.loore.core.feature

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.ToolCallMeta

/** The proposal card's accepts: each sends its request once, follows the answer, and writes it back. */
class ProposalModelTest : StubbedAppTest() {
    private val applied = mutableListOf<Pair<String, JsonObject>>()
    private fun model() = ProposalModel(app, 77, scope, onApplied = { name, o -> applied += name to o }, pollMs = 20)
    private fun meta(json: String) = LooreJson.parseObject("""{"m":$json}""")["m"].let { arr ->
        (arr as kotlinx.serialization.json.JsonArray).map { ToolCallMeta.from(it as JsonObject) }
    }

    @Test
    fun applyingTheTodoChangesFollowsTheMergeToItsEnd() = test {
        var polls = 0
        backend.stub { r ->
            when (r.path) {
                "/api/todo/apply-draft" -> json(202, "{}")
                "/api/nodes/77/llm-status" -> {
                    polls += 1
                    if (polls < 2) json(200, """{"node_id":77,"status":"completed","tool_calls_meta":[{"name":"propose_todo","apply_status":"started"}]}""")
                    else json(200, """{"node_id":77,"status":"completed","tool_calls_meta":[{"name":"propose_todo","apply_status":"completed"}]}""")
                }
                else -> json(200, "{}")
            }
        }
        val model = model()
        model.applyTodo()
        assertEquals("started", model.state.value.applyStatus)
        assertTrue(eventually { model.state.value.applyStatus == "completed" })
        assertEquals(77, body("POST /api/todo/apply-draft")?.get("llm_node_id")?.jsonPrimitive?.int)
        assertEquals("propose_todo", applied.single().first)
        assertFalse(model.toggleable)
    }

    @Test
    fun aRefusedApplyCanBeTriedAgainUnlessNothingWasPending() = test {
        backend.stub { json(404, """{"error":"No pending proposal"}""") }
        val model = model()
        model.applyTodo()
        assertTrue(eventually { model.state.value.applyStatus == "error" })
        assertEquals("No pending proposal", model.state.value.applyError)
        assertFalse(model.state.value.canApplyAgain)
    }

    @Test
    fun anIssueFeedbackAndShareAreSentWithTheReplysIds() = test {
        backend.stub { r ->
            when (r.path) {
                "/api/github/create-issue" -> json(200, """{"issue_url":"https://example.com/i/12","issue_number":12}""")
                "/api/feedback/submit" -> json(200, """{"feedback_id":3}""")
                "/api/share/save-proposal" -> json(200, """{"status":"completed","share":{"id":9},"saved_indexes":[1]}""")
                else -> json(200, "{}")
            }
        }
        val model = model()
        model.createIssue()
        model.sendFeedback()
        model.saveShare(1)
        assertTrue(eventually { model.state.value.issueStatus == "completed" && model.state.value.feedbackStatus == "completed" && model.state.value.shareState(1) == "completed" })
        assertEquals(12, model.state.value.issueNumber)
        assertEquals(77, body("POST /api/github/create-issue")?.get("llm_node_id")?.jsonPrimitive?.int)
        assertEquals(77, body("POST /api/feedback/submit")?.get("llm_node_id")?.jsonPrimitive?.int)
        assertEquals(1, body("POST /api/share/save-proposal")?.get("share_index")?.jsonPrimitive?.int)
        assertEquals(77, body("POST /api/share/save-proposal")?.get("node_id")?.jsonPrimitive?.int)
        assertEquals(setOf("propose_github_issue", "propose_feedback", "propose_share"), applied.map { it.first }.toSet())
    }

    @Test
    fun theStateStartsFromTheRepliesMeta() = test {
        val model = model()
        model.readMeta(meta("""[{"name":"propose_todo","apply_status":"failed","apply_error":"Busy","retryable":true},
            {"name":"apply_github_issue","status":"success","issue_url":"u","issue_number":4},
            {"name":"apply_feedback","status":"success"},{"name":"propose_share","saved_indexes":[0,2]}]"""))
        val s = model.state.value
        assertEquals("error", s.applyStatus)
        assertEquals("Busy", s.applyError)
        assertTrue(s.canApplyAgain)
        assertEquals(4, s.issueNumber)
        assertEquals("completed", s.feedbackStatus)
        assertEquals("completed", s.shareState(2))
        assertEquals(null, s.shareState(1))
        assertTrue(calls.isEmpty())
    }
}
