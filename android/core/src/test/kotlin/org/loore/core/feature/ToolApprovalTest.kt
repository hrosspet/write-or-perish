package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.ToolCallMeta

/** Port of `ToolApprovalTests`: decoding, grouping, the reason, and the dialog's decisions. */
class ToolApprovalDecodingTest {
    private fun one(json: String) = ToolApproval.from(LooreJson.parseObject(json))

    @Test
    fun anArtifactWriteDecodesWithItsDiff() {
        val item = one("""{"id":3,"node_id":40,"turn_node_id":41,"tool":"update_artifact","kinds":["other_user"],"title":"Update your memory",
            "kind":"memory","artifact_title":"Memory","base_version":4,"current_version":4,
            "lines":[{"type":"same","text":"a"},{"type":"del","text":"b"},{"type":"add","text":"c"}]}""")
        assertEquals(41, item.turnNodeId)
        assertTrue(item.isArtifactWrite)
        assertEquals("Based on v4", item.versionNote)
        assertEquals(listOf("same", "del", "add"), item.lines.map { it.type })
        assertTrue(item.canApprove)
    }

    @Test
    fun aStaleArtifactWriteCannotBeApproved() {
        val item = one("""{"id":3,"tool":"update_artifact","title":"t","stale":true,"artifact_title":"Memory","current_version":6}""")
        assertFalse(item.canApprove)
        assertEquals("Your Memory changed since (now v6). Approving would save nothing.", item.staleNote)
        assertEquals("Already applied or replaced.", one("""{"id":4,"tool":"apply_todo_changes","title":"t","stale":true}""").staleNote)
    }

    @Test
    fun titleAndDescriptionChangesDecodeIntoTheirLines() {
        val item = one("""{"id":3,"tool":"update_artifact","title":"t","title_change":{"from":"Old","to":"New"},"description_change":{"to":"Desc"}}""")
        assertEquals(listOf("Title: Old → New", "Description: Desc"), item.fieldChangeLines)
    }

    @Test
    fun anApplyCallDecodesWithItsProposalAndTheTurnFallsBackToTheNode() {
        val item = one("""{"id":9,"node_id":50,"tool":"apply_todo_changes","proposal_node_id":50,"proposal_text":"- [ ] x"}""")
        assertEquals(50, item.turnNodeId)
        assertEquals("apply_todo_changes", item.title)
        assertEquals("- [ ] x", item.proposalText)
    }

    @Test
    fun theListSkipsAnItemThatDoesNotDecode() {
        val list = ToolApproval.list(LooreJson.parse("""[{"id":1,"title":"a"},{"title":"no id"},{"id":2,"title":"b"}]""") as JsonArray)
        assertEquals(listOf(1, 2), list.map { it.id })
    }

    @Test
    fun callsAreGroupedByReplyOldestFirst() {
        val items = listOf(
            ToolApproval(id = 1, turnNodeId = 20, title = "a"), ToolApproval(id = 2, turnNodeId = 10, title = "b"),
            ToolApproval(id = 3, turnNodeId = 20, title = "c"),
        )
        val groups = ToolApprovalGroup.groups(items)
        assertEquals(listOf(10, 20), groups.map { it.turnNodeId })
        assertEquals(listOf(1, 3), groups[1].items.map { it.id })
    }

    @Test
    fun theReasonNamesTheKindsOfText() {
        assertEquals("This thread holds text you didn't write, so Loore asks before the AI changes your data.", ToolApprovalGroup.reason(emptyList()))
        assertEquals(
            "This thread holds text you didn't write (another person's writing, a saved reference and tweets from Glean), so Loore asks before the AI changes your data.",
            ToolApprovalGroup.reason(listOf("glean", "other_user", "saved_reference")),
        )
    }

    @Test
    fun actionsTakenLabelsForWaitingAndDeclinedCalls() {
        val waiting = ToolCallMeta.from(LooreJson.parseObject("""{"name":"apply_todo_changes","status":"pending_approval"}"""))
        assertEquals("Waiting for your approval", waiting.approvalLabel())
        assertEquals("Waiting for approval", waiting.approvalLabel(owner = false))
        assertEquals("Todo changes", waiting.approvalActionName)
        assertEquals("Declined", ToolCallMeta.from(LooreJson.parseObject("""{"name":"x","status":"rejected"}""")).approvalLabel())
        assertNull(ToolCallMeta.from(LooreJson.parseObject("""{"name":"x","status":"completed"}""")).approvalLabel())
        assertEquals("1 change waits for your approval", ToolApprovalsModel.waitingLine(1))
        assertEquals("2 changes wait for your approval", ToolApprovalsModel.waitingLine(2))
    }
}

class ToolApprovalsModelTest : StubbedAppTest() {
    private val a = ToolApproval(id = 1, turnNodeId = 10, title = "a")
    private val b = ToolApproval(id = 2, turnNodeId = 10, title = "b")
    private val c = ToolApproval(id = 3, turnNodeId = 20, title = "c")

    private fun model(delayMs: Long = 0) = ToolApprovalsModel(app.api, 10, scope, delayMs)

    @Test
    fun itOpensByItselfOnTheOldestReplyAndLaterDecidesNothing() = test {
        val model = model(delayMs = 10)
        model.update(listOf(c, a), autoOpen = true)
        assertTrue(eventually { model.state.value.shownTurnId == 10 })
        model.later()
        assertNull(model.state.value.shownTurnId)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun withoutAutoOpenItWaitsForReview() = test {
        val model = model()
        model.update(listOf(a), autoOpen = false)
        delay(30)
        assertNull(model.state.value.shownTurnId)
        model.review()
        assertEquals(10, model.state.value.shownTurnId)
    }

    @Test
    fun aDecisionOnTheThreadPageTellsAWaitingVoiceConversation() = test {
        backend.stub { json(200, """{"outcome":"approved","pending":[]}""") }
        val thread = ThreadModel(10, null, app, NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) }), scope)
        val before = app.signals.approvalsDecided.value
        thread.approvals.update(listOf(a), autoOpen = false)
        assertEquals("a refresh alone says nothing", before, app.signals.approvalsDecided.value)
        thread.approvals.decide(a, approve = true)
        assertEquals(before + 1, app.signals.approvalsDecided.value)
    }

    @Test
    fun eachAnswerReplacesTheRepliesCallsAndTheLastClosesTheDialog() = test {
        var approved = 0
        var done = 0
        backend.stub { r ->
            if (r.path == "/api/tool-approvals/1/approve") json(200, """{"outcome":"approved","pending":[{"id":2,"turn_node_id":10,"title":"b"}]}""")
            else json(200, """{"outcome":"rejected","pending":[]}""")
        }
        val model = model().also {
            it.onApproved = { approved += 1 }
            it.onGroupDone = { done += 1 }
        }
        model.update(listOf(a, b, c), autoOpen = false)
        model.review()
        model.decide(a, approve = true)
        assertEquals(listOf(3, 2), model.state.value.pending.map { it.id })
        assertEquals(10, model.state.value.shownTurnId)
        model.decide(b, approve = false)
        assertEquals(listOf(3), model.state.value.pending.map { it.id })
        assertNull(model.state.value.shownTurnId)
        assertEquals(1, approved)
        assertEquals(1, done)
        assertEquals(listOf("POST /api/tool-approvals/1/approve", "POST /api/tool-approvals/2/reject"), calls)
    }

    @Test
    fun aFailedRunShowsItsErrorAndTheCallStillWaits() = test {
        backend.stub { json(200, """{"outcome":"failed","error":"The artifact is locked.","pending":[{"id":1,"turn_node_id":10,"title":"a"}]}""") }
        val model = model()
        model.update(listOf(a), autoOpen = false)
        model.decide(a, approve = true)
        assertEquals("The artifact is locked.", model.state.value.errors[1])
        assertEquals(listOf(1), model.state.value.pending.map { it.id })
    }

    @Test
    fun anAlreadyDecidedCallIsDroppedSilently() = test {
        backend.stub { r -> if (r.method == "POST") json(404, """{"error":"gone"}""") else json(200, """{"pending":[]}""") }
        val model = model()
        model.update(listOf(a), autoOpen = false)
        model.decide(a, approve = false)
        assertTrue(model.state.value.pending.isEmpty())
        assertTrue(model.state.value.errors.isEmpty())
        assertTrue(calls.contains("GET /api/tool-approvals"))
    }

    @Test
    fun aServerErrorKeepsTheCallWithTheMessage() = test {
        backend.stub { json(500, """{"error":"Try again later."}""") }
        val model = model()
        model.update(listOf(a), autoOpen = false)
        model.decide(a, approve = true)
        assertEquals("Try again later.", model.state.value.errors[1])
        assertEquals(listOf(1), model.state.value.pending.map { it.id })
    }

    @Test
    fun aStaleCallIsNotSentForApproval() = test {
        val model = model()
        val stale = a.copy(stale = true)
        model.update(listOf(stale), autoOpen = false)
        model.decide(stale, approve = true)
        assertTrue(calls.isEmpty())
    }
}
