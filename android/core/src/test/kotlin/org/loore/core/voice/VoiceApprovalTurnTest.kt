package org.loore.core.voice

import kotlinx.coroutines.delay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.LLMStatus
import org.loore.core.net.ApiError
import org.loore.core.voice.VoiceTurnController.Phase
import org.loore.core.voice.VoiceTurnController.State

/**
 * A Voice conversation whose thread has write tool calls waiting for the
 * person's approval (Peter, 2026-11-12): the dialog on the Voice screen after
 * the reply's audio, no new turn until every call is decided, and nothing new
 * for a thread with only the person's own text (port of `VoiceApprovalTurnTests`).
 */
class VoiceApprovalTurnTest : VoiceTurnTestBase() {
    private fun approvalLLM(id: Int, status: String, content: String? = null): LLMStatus {
        var json = """{"node_id":$id,"status":"$status","tts_streaming":false,"warnings":[],"tts_task_status":"pending""""
        if (content != null) json += ""","content":"$content""""
        return llmStatus("$json}")
    }

    private val inits: Int get() = backend.log.count { it.startsWith("init") }

    /** A recorded turn whose reply (node 101) is written, spoken and played to its end. */
    private suspend fun runTurnToItsEnd() {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(approvalLLM(101, "completed", content = "I noted it."))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/r0.mp3","duration":3}""")
        wait("playing") { turn.state == State.PLAYING }
        backend.push(101, "chunk_ready", """{"chunk_index":1,"audio_url":"/media/r1.mp3","duration":4}""")
        wait("second chunk") { audio.fakeQueue.urls.size == 2 }
        backend.push(101, "all_complete", """{"continuation_node_id":null,"preview":"I noted it."}""")
        wait("generated") { !audio.fakeQueue.generatingTTS }
    }

    private val clip = "/api/voice/approval-announcement/one.mp3?v=k1"

    @Test
    fun theAnnouncementFollowsTheReplyAndThenTheDialogOpens() = test {
        backend.approvalLists[101] = listOf(waitingCall(31, 101))
        backend.announcements[101] = ApprovalAnnouncement(1, clip, 4.5)
        runTurnToItsEnd()
        wait("listed") { turn.approvalWaiting }
        assertEquals("asked once, when the reply was written", listOf(101), backend.approvalRequests)
        assertEquals(listOf(101), backend.announcementRequests)
        // The reply's chunks, then the announcement as one more chunk of the same queue.
        assertEquals(listOf("/media/r0.mp3", "/media/r1.mp3", clip), audio.fakeQueue.urls)
        // Not a chapter: the reply's chapters stay as they were.
        assertEquals(listOf(0), audio.fakeQueue.chapters.map { it.first })
        assertEquals(listOf("I noted it."), audio.fakeQueue.chapters.map { it.second })
        assertTrue(audio.events.contains("announcement 101 $clip"))
        assertEquals(State.PLAYING, turn.state)
        assertFalse("not over the reply while it plays (or is paused)", turn.approvalDialogDue)

        // The queue (announcement included) played to its end: the dialog.
        turn.queueFinished()
        assertEquals(State.DONE, turn.state)
        assertTrue(turn.approvalDialogDue)
        turn.approvalDialogOpened()
        assertFalse(turn.approvalDialogDue)
        // Replaying the loaded queue while the change waits says it again.
        assertEquals(clip, audio.fakeQueue.urls.last())
    }

    @Test
    fun withoutAClipTheReplyEndsAsBeforeAndTheDialogStillOpens() = test {
        backend.approvalLists[101] = listOf(waitingCall(31, 101))
        // The clip could not be made (no TTS key, a provider error).
        backend.announcements[101] = ApprovalAnnouncement(1, null)
        runTurnToItsEnd()
        wait("listed") { turn.approvalWaiting }
        assertEquals(listOf("/media/r0.mp3", "/media/r1.mp3"), audio.fakeQueue.urls)
        assertFalse(audio.events.any { it.startsWith("announcement") })
        turn.queueFinished()
        assertTrue(turn.approvalDialogDue)
    }

    @Test
    fun aSlowAnswerEndsTheQueueWithoutTheAnnouncement() = test {
        turn.timings.announcementWait = 0.2
        backend.announcementDelay = 1.0
        backend.announcements[101] = ApprovalAnnouncement(1, clip, 4.5)
        val started = elapsedMs
        runTurnToItsEnd()
        assertTrue("the queue did not wait for the answer", elapsedMs - started < 900)
        assertEquals(listOf("/media/r0.mp3", "/media/r1.mp3"), audio.fakeQueue.urls)
        // The late answer adds nothing afterwards.
        delay(1000)
        assertEquals(listOf("/media/r0.mp3", "/media/r1.mp3"), audio.fakeQueue.urls)
        assertEquals(listOf(101), backend.announcementRequests)
    }

    @Test
    fun aReplyWithNothingToSpeakStillSaysAChangeWaits() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(approvalLLM(101, "completed", content = ""))
        backend.announcements[101] = ApprovalAnnouncement(1, clip, 4.5)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("announcement loaded") { audio.fakeQueue.urls == listOf(clip) }
        assertTrue(audio.fakeQueue.chapters.isEmpty())
        assertEquals(State.PLAYING, turn.state)
        wait("generated") { !audio.fakeQueue.generatingTTS }
    }

    @Test
    fun aThreadWithOnlyThePersonsTextGetsNoExtraChunk() = test {
        runTurnToItsEnd()
        assertEquals(listOf(101), backend.announcementRequests)
        assertEquals(listOf("/media/r0.mp3", "/media/r1.mp3"), audio.fakeQueue.urls)
    }

    @Test
    fun recordAndContinueAreRefusedWhileAChangeWaitsAndWorkAfter() = test {
        backend.approvalLists[101] = listOf(waitingCall(31, 101), waitingCall(32, 101, tool = "apply_todo_changes"))
        runTurnToItsEnd()
        wait("listed") { turn.approvalWaiting }
        assertEquals(VoiceApproval.recordRefusal(2), turn.newTurnRefusal)

        // Continue while the reply plays: refused, and the reply keeps playing.
        val stopped = audio.fakeQueue.stopped
        turn.continueConversation()
        assertEquals(State.PLAYING, turn.state)
        assertEquals(stopped, audio.fakeQueue.stopped)
        turn.queueFinished()
        turn.continueConversation()
        turn.start()
        assertEquals(State.DONE, turn.state)
        assertEquals("no new session was asked for", 1, inits)

        // One call decided: still refused.
        turn.approvalsChanged(listOf(waitingCall(32, 101, tool = "apply_todo_changes")))
        turn.continueConversation()
        assertEquals(State.DONE, turn.state)
        assertEquals(VoiceApproval.recordRefusal(1), turn.newTurnRefusal)

        // Every call decided: the next turn starts.
        turn.approvalsChanged(emptyList())
        assertNull(turn.newTurnRefusal)
        assertFalse(turn.approvalDialogDue)
        turn.continueConversation()
        wait("recording again") { turn.state == State.RECORDING }
        assertEquals(2, inits)
    }

    @Test
    fun aThreadOpenedWithChangesWaitingAsksAtOnce() = test {
        backend.approvalLists[60] = listOf(waitingCall(40, 58))
        turn.startNewConversation(60)
        wait("dialog due") { turn.approvalDialogDue }
        assertEquals(Phase.READY, turn.phase)
        assertEquals(listOf(60), backend.approvalRequests)
        turn.start()
        assertEquals(State.IDLE, turn.state)
        assertEquals(0, inits)

        // A new conversation elsewhere drops the list.
        turn.startNewConversation(null)
        assertFalse(turn.approvalWaiting)
        assertFalse(turn.approvalDialogDue)
        assertEquals("a fresh conversation asks nothing", listOf(60), backend.approvalRequests)
    }

    @Test
    fun theServersRefusalShowsTheWaitingChangesNotAnError() = test {
        backend.startResult = Result.failure(
            apiError(409, """{"error":"A change to your data waits for your approval.","code":"approval_pending","pending":1}"""),
        )
        backend.approvalLists[50] = listOf(waitingCall(31, 49))
        turn.start()
        wait("back to ready") { turn.state == State.IDLE && turn.approvalWaiting }
        assertTrue(turn.approvalDialogDue)
        assertEquals(listOf(50), backend.approvalRequests)
        assertTrue("the dialog says it, not a toast", notices.toasts.isEmpty())
        assertFalse(turn.hasError)
        assertFalse(audio.events.contains("sound.error"))
        assertNull(turn.aiBlock)
        assertTrue("the microphone never started", recorder.calls.isEmpty())
    }

    @Test
    fun theServersRefusalUnlistedSaysWhyInAToast() = test {
        backend.startResult = Result.failure(
            apiError(409, """{"error":"A change to your data waits for your approval.","code":"approval_pending","pending":1}"""),
        )
        backend.approvalError = ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline")
        turn.start()
        wait("back to ready") { turn.state == State.IDLE }
        assertEquals(listOf("A change to your data waits for your approval."), notices.toasts)
        assertFalse(turn.approvalWaiting)
        assertFalse(audio.events.contains("sound.error"))
    }

    @Test
    fun aThreadWithOnlyThePersonsTextShowsNothing() = test {
        runTurnToItsEnd()
        wait("asked") { backend.approvalRequests == listOf(101) }
        turn.queueFinished()
        assertFalse(turn.approvalWaiting)
        assertFalse(turn.approvalDialogDue)
        assertNull(turn.newTurnRefusal)
        // The app coming back asks nothing more.
        turn.appDidBecomeActive()
        delay(50)
        assertEquals(listOf(101), backend.approvalRequests)
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
    }

    @Test
    fun decidedOnAnotherDeviceShowsWhenTheAppComesBack() = test {
        backend.approvalLists[60] = listOf(waitingCall(40, 58))
        turn.startNewConversation(60)
        wait("waiting") { turn.approvalWaiting }
        backend.approvalLists[60] = emptyList()
        turn.appDidBecomeActive()
        wait("refreshed") { !turn.approvalWaiting }
        assertEquals(listOf(60, 60), backend.approvalRequests)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
    }
}

/**
 * Two reasons to refuse a new Voice turn go through the one gate
 * ([VoiceTurnController.newTurnRefusalReason]): a change the AI proposed that
 * waits for approval and a thread too long for another reply (#648). When
 * both apply the waiting change comes first (port of `VoiceLimitAndApprovalTurnTests`).
 */
class VoiceLimitAndApprovalTest : VoiceTurnTestBase() {
    private val inits: Int get() = backend.log.count { it.startsWith("init") }

    @Test
    fun bothTheWaitingChangeComesFirstThenTheLength() = test {
        backend.approvalLists[50] = listOf(waitingCall(31, 49))
        turn.refreshApprovals(50, openDialog = true)
        turn.noteThreadLength(org.loore.core.model.ThreadLength.LIMIT)
        assertTrue(turn.approvalWaiting)
        assertEquals(true, turn.aiBlock?.isThreadTooLong)

        assertEquals(VoiceTurnController.NewTurnRefusal.ApprovalWaiting(1), turn.newTurnRefusalReason)
        assertEquals(VoiceApproval.recordRefusal(1), turn.newTurnRefusal)
        turn.start()
        assertEquals(State.IDLE, turn.state)
        assertEquals("no session was asked for", 0, inits)
        assertTrue("the change is decided first", turn.approvalDialogDue)

        // Decided: the length is what refuses now.
        turn.approvalsChanged(emptyList())
        assertEquals(VoiceTurnController.NewTurnRefusal.ThreadTooLong(VoiceAIBlock.threadTooLong()), turn.newTurnRefusalReason)
        assertEquals(org.loore.core.model.ThreadLength.LIMIT_TEXT, turn.newTurnRefusal)
        turn.start()
        assertEquals(State.IDLE, turn.state)
        assertEquals(0, inits)
        assertTrue("the screen shows the block; nothing was said for a press it hides", spoken.isEmpty())
    }

    @Test
    fun eachAlone() = test {
        // The length alone.
        turn.noteThreadLength(org.loore.core.model.ThreadLength.LIMIT)
        assertEquals(VoiceTurnController.NewTurnRefusal.ThreadTooLong(VoiceAIBlock.threadTooLong()), turn.newTurnRefusalReason)
        turn.start()
        assertEquals(0, inits)

        // A new thread clears it; a change waiting there alone refuses.
        backend.approvalLists[60] = listOf(waitingCall(40, 58))
        turn.clearAIBlock()
        turn.startNewConversation(60)
        assertNull(turn.newTurnRefusalReason)
        wait("listed") { turn.approvalWaiting && backend.approvalRequests == listOf(60) }
        assertEquals(VoiceTurnController.NewTurnRefusal.ApprovalWaiting(1), turn.newTurnRefusalReason)
        turn.start()
        assertEquals(0, inits)

        // Neither: the turn starts.
        turn.approvalsChanged(emptyList())
        assertNull(turn.newTurnRefusalReason)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertEquals(1, inits)
    }

    @Test
    fun aReplyThatWaitsAndReachesTheLimitPlaysOutThenTheDialogThenTheLimit() = test {
        val clip = "/api/voice/approval-announcement/one.mp3?v=k1"
        backend.approvalLists[101] = listOf(waitingCall(31, 101))
        backend.announcements[101] = ApprovalAnnouncement(1, clip, 4.5)
        backend.statuses = mutableListOf(
            sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"""),
        )
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"completed","tts_streaming":false,"tts_task_status":"pending","content":"I noted it.","warnings":[],"thread_length":"limit"}"""),
        )
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/r0.mp3","duration":3}""")
        wait("playing") { turn.state == State.PLAYING }
        backend.push(101, "all_complete", """{"continuation_node_id":null,"preview":"I noted it."}""")
        wait("generated") { !audio.fakeQueue.generatingTTS }
        wait("listed") { turn.approvalWaiting }

        // The reply plays on, with the announcement after it: the limit is shown,
        // not said, and it does not cut the reply.
        assertEquals(true, turn.aiBlock?.isThreadTooLong)
        assertEquals(State.PLAYING, turn.state)
        assertEquals(listOf("/media/r0.mp3", clip), audio.fakeQueue.urls)
        assertTrue(spoken.isEmpty())
        assertEquals(VoiceTurnController.NewTurnRefusal.ApprovalWaiting(1), turn.newTurnRefusalReason)
        assertFalse(turn.approvalDialogDue)

        // Heard to its end: the dialog (the change first).
        turn.queueFinished()
        assertTrue(turn.approvalDialogDue)
        turn.continueConversation()
        assertEquals("no new turn", State.DONE, turn.state)

        // Decided: the limit remains, and Continue stays refused.
        turn.approvalsChanged(emptyList())
        assertEquals(VoiceTurnController.NewTurnRefusal.ThreadTooLong(VoiceAIBlock.threadTooLong()), turn.newTurnRefusalReason)
        turn.continueConversation()
        assertEquals(State.DONE, turn.state)
        assertEquals("only the first turn's session", 1, inits)
    }
}
