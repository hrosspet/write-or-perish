package org.loore.core.voice

import kotlinx.coroutines.delay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.feature.ToolApproval
import org.loore.core.model.ThreadLength
import org.loore.core.net.ApiError
import org.loore.core.text.SpendCap
import org.loore.core.voice.VoiceTurnController.Phase
import org.loore.core.voice.VoiceTurnController.State

private const val SPEND_CAP = """{"error":"monthly_spend_limit_reached","message":"You've reached your monthly usage limit."}"""
private const val AI_USAGE_NONE = """{"error":"Voice mode needs AI.","code":"ai_usage_none","scope":"thread"}"""
private const val APPROVAL_PENDING = """{"error":"A change to your data waits for your approval.","code":"approval_pending","pending":1}"""

/**
 * #651: every refusal of a Voice turn is said aloud, as the thread's length is
 * (#648): the monthly usage limit, AI usage None, a change waiting for
 * approval. Never over the reply, and a new recording stops it. The toasts,
 * the banner and the blocks stay (port of `VoiceRefusalSpeechTurnTests`).
 */
class VoiceRefusalSpeechTest : VoiceTurnTestBase() {
    private fun warned(warning: String, warningCode: String?) = status("completed", warning = warning, warningCode = warningCode)

    private val memoryChange = ToolApproval(
        id = 31, nodeId = 49, turnNodeId = 49, tool = "update_artifact", kinds = listOf("other_user"),
        title = "Change your Memory", kind = "memory", artifactTitle = "Memory",
    )

    // MARK: A refused start

    @Test
    fun aStartRefusedForTheUsageLimitIsSaid() = test {
        backend.startResult = Result.failure(apiError(402, SPEND_CAP))
        turn.start()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(SpokenRefusal.USAGE_LIMIT.text), spoken)
        assertEquals("the toast stays", listOf(SpendCap.toastMessage(SpendCap.Action.RECORD)), notices.toasts)
        assertEquals("and the banner", 1, notices.capped)
        assertTrue("the mic never opens", recorder.calls.isEmpty())
        assertEquals(State.IDLE, turn.state)
        assertFalse(turn.hasError)
        assertEquals("a refusal, not a failure", 0, errorSounds)
        // Said first, then the audio is released.
        wait("deactivated") { audio.events.last() == "deactivate" }
    }

    @Test
    fun aStartRefusedForAIUsageIsSaidAndBlocks() = test {
        backend.startResult = Result.failure(apiError(403, AI_USAGE_NONE))
        turn.start()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(SpokenRefusal.AI_USAGE.text), spoken)
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), turn.aiBlock)
        assertTrue("the screen explains", notices.toasts.isEmpty())
        assertEquals(0, errorSounds)
    }

    @Test
    fun aStartRefusedForAWaitingChangeIsSaidAndListsIt() = test {
        backend.startResult = Result.failure(apiError(409, APPROVAL_PENDING))
        backend.approvalLists[50] = listOf(memoryChange)
        turn.start()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(SpokenRefusal.APPROVAL_WAITING.text), spoken)
        assertTrue(turn.approvalWaiting)
        assertEquals(0, errorSounds)
    }

    /** #1032: whoever talks without looking would talk into nothing. */
    @Test
    fun aRecordingThatDidNotStartBecauseLooreIsNotReachedIsSaid() = test {
        val failures = listOf(
            ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline"), ApiError.Transport(ApiError.TransportKind.OTHER, "tls"),
            ApiError.Server(502, null), apiError(500, """{"error":"boom"}"""), ApiError.Decoding("a hotel's page"),
        )
        for (failure in failures) {
            audio.events = mutableListOf()
            notices.toasts = mutableListOf()
            backend.startResult = Result.failure(failure)
            turn.start()
            wait("said") { spoken.isNotEmpty() }
            assertEquals(listOf("Recording didn't start. Loore can't be reached."), spoken)
            assertEquals("the message stays", 1, notices.toasts.size)
            assertTrue(turn.hasError)
            assertEquals(State.IDLE, turn.state)
            assertTrue("the mic never opens", recorder.calls.isEmpty())
            // Said first, then the audio is released.
            wait("deactivated") { audio.events.last() == "deactivate" }
        }
        // The next press works, and nothing is said into it.
        backend.startResult = Result.success(StreamingInitResponse("sid-1"))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
    }

    @Test
    fun aContinuedRecordingThatDoesNotReachLooreIsSaid() = test {
        backend.claimResult = Result.failure(ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline"))
        turn.resumeInterrupted(InterruptedDraft(id = 3, sessionId = "old", chunkCount = 4))
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(SpokenRefusal.NOT_REACHED.text), spoken)
        assertEquals(listOf(VoiceTurnController.CLAIM_FAILED_MESSAGE), notices.toasts)
        assertEquals(State.IDLE, turn.state)
    }

    /** The server's own words say why, or it is this phone's microphone. */
    @Test
    fun aRecordingThatDidNotStartForAnotherReasonSaysNothing() = test {
        val refusals = listOf(
            apiError(410, """{"error":"Parent node has been deleted"}"""),
            apiError(503, """{"error":"Loore is busy. Try again in a minute.","code":"recordings_busy"}"""),
        )
        for (refusal in refusals) {
            backend.startResult = Result.failure(refusal)
            turn.start()
            wait("idle") { turn.state == State.IDLE }
        }
        backend.startResult = Result.success(StreamingInitResponse("sid-1"))
        recorder.startError = IllegalStateException("no microphone")
        turn.start()
        wait("idle") { turn.state == State.IDLE }
        delay(50)
        assertTrue(spoken.isEmpty())
        assertEquals(
            listOf("Parent node has been deleted", "Loore is busy. Try again in a minute.", VoiceTurnController.MICROPHONE_FAILED_MESSAGE),
            notices.toasts,
        )
    }

    // MARK: A recording saved without a reply

    @Test
    fun eachSkippedReplyIsSaidByItsCode() = test {
        for (refusal in listOf(SpokenRefusal.USAGE_LIMIT, SpokenRefusal.AI_USAGE, SpokenRefusal.APPROVAL_WAITING)) {
            audio.events = mutableListOf()
            notices.toasts = mutableListOf()
            backend.statuses = mutableListOf(warned("Your recording is saved.", refusal.code))
            recordAndStop()
            wait("said $refusal") { spoken.isNotEmpty() }
            assertEquals(listOf(refusal.text), spoken)
            assertEquals("the toast stays", listOf("Your recording is saved."), notices.toasts)
            assertEquals(State.IDLE, turn.state)
            assertNull("a refused recording shows no block: the next press asks again", turn.aiBlock)
            assertEquals(0, errorSounds)
            assertFalse(audio.cueOn)
        }
    }

    @Test
    fun aRecordingSkippedForAWaitingChangeBringsItsDialog() = test {
        backend.approvalLists[50] = listOf(memoryChange)
        backend.statuses = mutableListOf(warned("Your recording is saved.", "approval_pending"))
        recordAndStop()
        wait("listed") { turn.approvalWaiting }
        wait("dialog") { turn.approvalDialogDue }
    }

    // MARK: The legacy reply request

    @Test
    fun theLegacyReplyRefusedForEachReasonIsSaid() = test {
        val cases = listOf(
            apiError(402, SPEND_CAP) to SpokenRefusal.USAGE_LIMIT,
            apiError(403, AI_USAGE_NONE) to SpokenRefusal.AI_USAGE,
            apiError(409, APPROVAL_PENDING) to SpokenRefusal.APPROVAL_WAITING,
        )
        for ((error, refusal) in cases) {
            audio.events = mutableListOf()
            turn.clearAIBlock()
            backend.statuses = mutableListOf(sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]}"""))
            backend.legacyError = error
            recordAndStop()
            wait("said $refusal") { spoken.isNotEmpty() }
            assertEquals(listOf(refusal.text), spoken)
            assertEquals("$refusal is a refusal, not a failure", 0, errorSounds)
            assertFalse(turn.hasError)
            assertEquals(State.IDLE, turn.state)
        }
    }

    // MARK: The access ended while the turn was recorded (#438)

    private val accessEnded = listOf(
        SpokenRefusal.SUBSCRIPTION_ENDED, SpokenRefusal.PAYMENT_FAILED, SpokenRefusal.FREE_MONTH_ENDED, SpokenRefusal.NO_SUBSCRIPTION,
    )

    @Test
    fun aRecordingKeptAfterTheAccessEndedIsSaid() = test {
        for (refusal in accessEnded) {
            audio.events = mutableListOf()
            notices.toasts = mutableListOf()
            backend.statuses = mutableListOf(warned(refusal.text, refusal.code))
            recordAndStop()
            wait("said $refusal") { spoken.isNotEmpty() }
            assertEquals(listOf(refusal.text), spoken)
            assertEquals("the toast stays", listOf(refusal.text), notices.toasts)
            assertEquals(State.IDLE, turn.state)
            assertNull(turn.aiBlock)
            assertEquals("a refusal, not a failure", 0, errorSounds)
            assertFalse(turn.hasError)
        }
    }

    @Test
    fun theLegacyReplyKeptAfterTheAccessEndedIsSaid() = test {
        val refusal = SpokenRefusal.PAYMENT_FAILED
        backend.statuses = mutableListOf(sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]}"""))
        backend.legacyError = apiError(
            402,
            """{"error":"subscription_required","message":"${refusal.text}","code":"${refusal.code}","user_node_id":8}""",
        )
        recordAndStop()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(refusal.text), spoken)
        assertEquals(0, errorSounds)
        assertFalse(turn.hasError)
        assertEquals(State.IDLE, turn.state)
    }

    @Test
    fun theLegacyReplyRefusedForTheSubscriptionIsNotAFailure() = test {
        // A 402 that kept nothing (no recording of the turn): the banner says why;
        // nothing is said, and no error sound.
        backend.statuses = mutableListOf(sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]}"""))
        backend.legacyError = apiError(
            402,
            """{"error":"subscription_required","message":"Your subscription has ended, so Loore doesn't reply. Your writing is saved."}""",
        )
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        delay(100)
        assertTrue(spoken.isEmpty())
        assertEquals(0, errorSounds)
        assertFalse(turn.hasError)
    }

    @Test
    fun aQueuedReplyRefusedAfterTheAccessEndedIsSaid() = test {
        val refusal = SpokenRefusal.SUBSCRIPTION_ENDED
        backend.statuses = mutableListOf(
            sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"""),
        )
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"failed","error":"${refusal.text}","error_code":"${refusal.code}","warnings":[]}"""),
        )
        recordAndStop()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(refusal.text), spoken)
        assertEquals(listOf(refusal.text), notices.toasts)
        assertEquals("said instead of the error sound", 0, errorSounds)
        assertFalse(turn.hasError)
        assertEquals(State.IDLE, turn.state)
    }

    // MARK: A press refused on the phone

    @Test
    fun aPressRefusedForTheKnownLimitIsSaid() = test {
        turn.announceUsageLimit()
        assertEquals(listOf(SpokenRefusal.USAGE_LIMIT.text), spoken)
        assertTrue("no request", backend.log.isEmpty())
        assertEquals(State.IDLE, turn.state)
    }

    @Test
    fun continueRefusedForTheLimitStopsTheReplyThenSaysIt() = test {
        backend.statuses = mutableListOf(
            sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"""),
        )
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"completed","tts_task_status":"processing","content":"The ice moves.","warnings":[]}"""),
        )
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}""")
        wait("playing") { turn.phase == Phase.PLAYBACK }

        turn.announceUsageLimit()

        assertEquals(listOf(SpokenRefusal.USAGE_LIMIT.text), spoken)
        assertEquals("the reply stopped, as Continue stops it", State.IDLE, turn.state)
        assertTrue("unloaded before the sentence", audio.fakeQueue.urls.isEmpty())
        assertEquals("no new turn", 1, backend.log.count { it.startsWith("init") })
    }

    /** A turn whose reply played to its end (`DONE`), then replayed from the player: the turn stays `DONE`. */
    private suspend fun replayingAFinishedReply(threadLength: String? = null) {
        backend.statuses = mutableListOf(
            sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"""),
        )
        val length = threadLength?.let { ""","thread_length":"$it"""" } ?: ""
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"completed","tts_task_status":"processing","content":"The ice moves.","warnings":[]$length}"""),
        )
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}""")
        wait("playing") { turn.state == State.PLAYING }
        backend.push(101, "all_complete", """{"continuation_node_id":null,"preview":"The ice moves."}""")
        wait("generated") { !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        assertEquals(State.DONE, turn.state)
        // Play pressed again on the reply.
        audio.fakeQueue.isPlaying = true
    }

    @Test
    fun aLimitPressDuringAReplayStopsTheReplayFirst() = test {
        // Review of #675: Continue (or the lock screen's Record) while capped,
        // with the finished reply replaying: the sentence never plays over it.
        replayingAFinishedReply()
        val stopsBefore = audio.fakeQueue.stopped

        turn.announceUsageLimit()

        assertEquals("the replay stopped before the sentence", stopsBefore + 1, audio.fakeQueue.stopped)
        assertEquals(listOf(SpokenRefusal.USAGE_LIMIT.text), spoken)
        assertEquals("still loaded: it can be replayed", listOf("/media/a0.mp3"), audio.fakeQueue.urls)
        assertEquals(State.DONE, turn.state)
    }

    @Test
    fun theLengthPressDuringAReplayStopsTheReplayFirst() = test {
        // The same for the thread's length said from the lock screen (#648).
        replayingAFinishedReply(threadLength = "limit")
        assertEquals(true, turn.aiBlock?.isThreadTooLong)
        val stopsBefore = audio.fakeQueue.stopped

        turn.announceBlock()

        assertEquals(stopsBefore + 1, audio.fakeQueue.stopped)
        assertEquals(listOf(ThreadLength.SPOKEN_TEXT), spoken)
    }

    @Test
    fun aPressAfterTheReplyEndedStopsNothing() = test {
        // A control for the two above: nothing plays, nothing is stopped.
        replayingAFinishedReply()
        audio.fakeQueue.isPlaying = false // heard to its end, not replayed
        val stopsBefore = audio.fakeQueue.stopped

        turn.announceUsageLimit()

        assertEquals(stopsBefore, audio.fakeQueue.stopped)
        assertEquals(listOf(SpokenRefusal.USAGE_LIMIT.text), spoken)
    }

    @Test
    fun theLockScreensWaitingChangeIsSaidOnlyWhenNothingPlays() = test {
        backend.approvalLists[60] = listOf(
            ToolApproval(
                id = 40, nodeId = 58, turnNodeId = 58, tool = "update_artifact", kinds = listOf("other_user"),
                title = "Change your Memory", kind = "memory", artifactTitle = "Memory",
            ),
        )
        turn.refreshApprovals(60, openDialog = false)
        assertTrue(turn.approvalWaiting)

        // A reply still plays (a replay after the announcement): it goes on.
        audio.fakeQueue.urls = mutableListOf("/media/r0.mp3")
        audio.fakeQueue.isPlaying = true
        turn.announceApprovalWaiting()
        assertTrue(spoken.isEmpty())
        assertEquals(listOf("/media/r0.mp3"), audio.fakeQueue.urls)

        // Nothing plays: said.
        audio.fakeQueue.isPlaying = false
        turn.announceApprovalWaiting()
        assertEquals(listOf(SpokenRefusal.APPROVAL_WAITING.text), spoken)
    }

    @Test
    fun aNewRecordingStopsTheSentenceBeforeTheMicrophone() = test {
        audio.holdSpeech = true
        backend.startResult = Result.failure(apiError(402, SPEND_CAP))
        turn.start()
        wait("said") { audio.isSpeaking }

        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertFalse(audio.isSpeaking)
        val stop = audio.events.lastIndexOf("speak.stop")
        val record = audio.events.lastIndexOf("activate.record")
        assertTrue(stop in 0 until record)
    }
}
