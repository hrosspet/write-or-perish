package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.string
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * The page asks for its entry again when it is shown again (Back, or from the background). An answer
 * that was asked for before a change saved on the page can hold the entry as it was before that: the
 * page keeps what it shows and asks once more.
 */
class LateAnswerTest : StubbedAppTest() {
    // What the server holds.
    @Volatile private var content = "- [ ] deploy"
    @Volatile private var settings = "\"privacy_level\":\"circles\",\"ai_usage\":\"chat\",\"reply_ai_usage\":\"chat\",\"pinned_at\":null"
    @Volatile private var replies = """{"id":11,"content":"a reply","node_type":"user","user_id":5,"username":"seowriter","privacy_level":"private","ai_usage":"chat"}"""
    @Volatile private var waiting = """{"id":31,"turn_node_id":10,"tool":"update_artifact","title":"Change your Memory"}"""

    /** Holds back the next answer for the entry, written before it waits. */
    @Volatile private var lateAnswer: CountDownLatch? = null
    /** Holds back a save, before it is stored. */
    @Volatile private var slowSave: CountDownLatch? = null

    private val timesAsked: Int get() = calls.count { it == "GET /api/nodes/10" }

    private suspend fun opened(): ThreadModel {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, """
                    {"id":10,"content":"$content","node_type":"user","user":{"id":5,"username":"seowriter"},$settings,
                     "child_count":0,"children":[$replies],"ancestors":[],"pending_approvals":[$waiting]}
                """.trimIndent()).also { lateAnswer?.run { lateAnswer = null; await(10, TimeUnit.SECONDS) } }
                "PUT /api/nodes/10" -> {
                    slowSave?.await(10, TimeUnit.SECONDS)
                    content = r.json?.string("content", "") ?: ""
                    json(200, """{"node":{"id":10,"content":"$content"}}""")
                }
                "POST /api/nodes/10/pin" -> {
                    settings = settings.replace("null", "\"2026-12-01T10:00:00Z\"")
                    json(200, """{"pinned_at":"2026-12-01T10:00:00Z"}""")
                }
                "DELETE /api/nodes/11" -> { replies = ""; json(200, """{"scheduled":1}""") }
                "POST /api/tool-approvals/31/reject" -> { waiting = ""; json(200, """{"outcome":"rejected","pending":[]}""") }
                else -> json(200, "{}")
            }
        }
        val model = ThreadModel(10, null, app, null, scope)
        model.setAutoGenerate(false)
        model.load()
        model.approvals.stop()
        return model
    }

    /** The page is shown again, [change] is made and saved, and only then the answer from before it arrives. */
    private suspend fun afterALateAnswer(change: suspend ThreadModel.() -> Unit): ThreadModel {
        val model = opened()
        val answer = CountDownLatch(1).also { lateAnswer = it }
        val shownAgain = scope.launch { model.reload() }
        assertTrue(eventually { timesAsked == 2 })
        model.change()
        val before = timesAsked
        answer.countDown()
        shownAgain.join()
        assertEquals("asked once more", before + 1, timesAsked)
        return model
    }

    @Test
    fun anEditStays() = test {
        val node = afterALateAnswer {
            content = "rewritten"
            settings = "\"privacy_level\":\"private\",\"ai_usage\":\"none\",\"reply_ai_usage\":\"none\""
            beginEdit(target(node!!))
            editSaved(NodeFormResult(id = 10, editedNode = node!!.copy(
                content = "rewritten", privacyLevel = PrivacyLevel.PRIVATE, aiUsage = AIUsage.OFF, replyAIUsage = AIUsage.OFF)))
        }.node!!
        assertEquals("rewritten", node.content)
        assertEquals(PrivacyLevel.PRIVATE, node.privacyLevel)
        assertEquals("what the reply form below starts with", AIUsage.OFF to AIUsage.OFF, node.aiUsage to node.replyAIUsage)
    }

    @Test
    fun anEditOfAReplyStays() = test {
        val model = afterALateAnswer {
            replies = replies.replace("a reply", "a better reply")
            beginEdit(target(node!!.children.single()))
            editSaved(NodeFormResult(id = 11))
        }
        assertEquals(listOf("a better reply"), model.node?.children?.map { it.content })
    }

    @Test
    fun aTickStays() = test {
        val model = afterALateAnswer {
            toggleCheckbox("deploy", checked = false)
            checklistsSettled()
        }
        assertEquals("- [x] deploy", model.node?.content)
    }

    @Test
    fun aTickStaysWhenTheAnswerComesDuringItsSave() = test { askedWhileATickIsSaved(answeredAfterTheSave = false) }

    @Test
    fun aTickStaysWhenTheAnswerComesAfterItsSave() = test { askedWhileATickIsSaved(answeredAfterTheSave = true) }

    private suspend fun askedWhileATickIsSaved(answeredAfterTheSave: Boolean) {
        val model = opened()
        val save = CountDownLatch(1).also { slowSave = it }
        val answer = CountDownLatch(if (answeredAfterTheSave) 1 else 0).also { lateAnswer = it }
        model.toggleCheckbox("deploy", checked = false)
        val shownAgain = scope.launch { model.reload() }
        assertTrue(eventually { timesAsked == 2 })
        delay(200)
        assertEquals("- [x] deploy", model.node?.content)
        save.countDown()
        model.checklistsSettled()
        answer.countDown()
        shownAgain.join()
        assertEquals("- [x] deploy", model.node?.content)
        assertEquals("asked once more", 3, timesAsked)
    }

    @Test
    fun aPinStays() = test {
        val model = afterALateAnswer {
            togglePin()
            assertTrue(eventually { !state.value.pinLoading })
        }
        assertNotNull(model.node?.pinnedAt)
    }

    @Test
    fun aDeletedReplyStaysDeleted() = test {
        val model = afterALateAnswer {
            beginDelete(target(node!!.children.single()))
            confirmDelete(withDescendants = false)
            assertTrue(eventually { node?.children?.isEmpty() == true })
        }
        assertEquals(emptyList<Int>(), model.node?.children?.map { it.id })
    }

    @Test
    fun aDecidedCallStaysDecided() = test {
        val model = afterALateAnswer { approvals.decide(approvals.state.value.pending.single(), approve = false) }
        assertEquals(emptyList<ToolApproval>(), model.approvals.state.value.pending)
    }
}
