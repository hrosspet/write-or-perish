package org.loore.core.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.feature.ToolApproval

/**
 * The Voice screen's approval dialog model on the live backend against a
 * stubbed server (ports of `VoiceApprovalAppTests`'
 * `testTheVoiceDialogShowsEachReplyInTurnAndFreesRecordWhenAllAreDecided` and
 * `testOwnOnlyThreadsCostNoRequestOnReturn`, with `VoiceApprovals` in place of
 * `AudioCenter.makeVoiceApprovals`).
 */
class VoiceApprovalsTest : StubbedAppTest() {
    private val voice = VoiceTurnController(
        LiveVoiceBackend(api = { backend.client }, deviceKey = { "device-1" }),
        FakeRecorder(scope), FakeAudio(), FakeNotices(), scope, parentId = null,
    )

    @Test
    fun theVoiceDialogShowsEachReplyInTurnAndFreesRecordWhenAllAreDecided() = test {
        val first = """{"id":1,"node_id":70,"turn_node_id":70,"tool":"apply_share","title":"Save the proposed share as a private draft","proposal_text":"x"}"""
        val second = """{"id":31,"node_id":77,"turn_node_id":77,"tool":"update_artifact","title":"Change your Memory","lines":[]}"""
        backend.stub { r ->
            when (r.call) {
                "GET /api/tool-approvals" -> json(200, """{"pending":[$first,$second]}""")
                "POST /api/tool-approvals/1/reject" -> json(200, """{"outcome":"rejected","pending":[]}""")
                "POST /api/tool-approvals/31/approve" -> json(200, """{"outcome":"approved","pending":[]}""")
                else -> json(500, "{}")
            }
        }
        val approved = mutableListOf<ToolApproval>()
        val approvals = VoiceApprovals(backend.client, voice, scope, onApproved = { approved += it })
        voice.refreshApprovals(77, openDialog = true)
        assertEquals(listOf(1, 31), voice.waitingApprovals.map { it.id })
        assertTrue("nothing plays: at once", voice.approvalDialogDue)
        val model = approvals.model
        assertEquals(77, model.nodeId)
        assertEquals(listOf(1, 31), model.state.value.pending.map { it.id })

        assertFalse("not over another screen", approvals.openIfDue(screenVisible = false))
        assertTrue(approvals.openIfDue(screenVisible = true))
        assertFalse(voice.approvalDialogDue)
        assertEquals("the oldest reply first", 70, model.state.value.shownTurnId)
        model.decide(model.state.value.pending[0], approve = false)
        assertEquals("the next reply's calls follow, no Later", 77, model.state.value.shownTurnId)
        assertEquals(listOf(31), voice.waitingApprovals.map { it.id })
        assertNotNull(voice.newTurnRefusal)

        model.decide(model.state.value.pending[0], approve = true)
        assertNull(model.state.value.shownTurnId)
        assertTrue(voice.waitingApprovals.isEmpty())
        assertNull("Record (and the lock screen's) is offered again", voice.newTurnRefusal)
        assertEquals(listOf(31), approved.map { it.id })
    }

    @Test
    fun ownOnlyThreadsCostNoRequestOnReturn() = test {
        backend.stub { json(500, "{}") }
        VoiceApprovals(backend.client, voice, scope)
        voice.refreshApprovalsIfWaiting(openDialog = true)
        voice.appDidBecomeActive()
        kotlinx.coroutines.delay(100) // anything launched has run
        assertTrue(calls.isEmpty())
    }
}
