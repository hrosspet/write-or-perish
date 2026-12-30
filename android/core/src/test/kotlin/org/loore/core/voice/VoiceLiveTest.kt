package org.loore.core.voice

import kotlinx.coroutines.delay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.audio.PcmSource
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.UploadOutcome
import org.loore.core.call.CallAlone
import org.loore.core.call.CallControllerTest
import org.loore.core.call.CallEndReason
import org.loore.core.call.CallOver
import org.loore.core.feature.ToolApproval
import org.loore.core.net.ApiError
import org.loore.core.voice.VoiceTurnController.Closing
import org.loore.core.voice.VoiceTurnController.Phase
import org.loore.core.voice.VoiceTurnController.State

/**
 * One way to speak: a recording that is a live conversation too (docs/LIVE-CALL.md),
 * as the turn sees it. How the conversation itself goes is `CallControllerTest`'s
 * and the conformance files' matter.
 */
class VoiceLiveTest : VoiceTurnTestBase() {
    private val live = FakeLive()

    private suspend fun record() {
        turn.live = live
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
    }

    private fun isFinalized() = backend.log.any { it.startsWith("finalize") }

    /** The reply 101 comes as after any recording. */
    private fun aReplyComes() {
        backend.llmStatuses[101] = listOf(llm(101, "completed", content = "Short."))
    }

    // Record

    @Test
    fun recordStartsTheConversationOnTheRecordingsMicrophone() = test {
        record()
        assertEquals(listOf("press 50", "open 50"), live.calls)
        assertTrue(turn.isLive)
        assertTrue("the server writes these pieces down no second time", recorder.storeOnly)
        assertTrue("activate.live" in audio.events)
        assertFalse("one microphone", "activate.record" in audio.events)
        assertEquals("the recording is today's", listOf("start sid-1 from 0"), recorder.calls)
    }

    /** The switch is off: everything is as it was, and nothing of the conversation is asked. */
    @Test
    fun switchedOffNothingIsDifferent() = test {
        live.isOffered = false
        backend.statuses = mutableListOf(status("completed", llm = 101))
        aReplyComes()
        record()
        assertFalse(turn.isLive)
        assertNull(turn.alone)
        assertFalse(recorder.storeOnly)
        assertTrue("activate.record" in audio.events)
        turn.stop()
        wait("attached") { backend.streams[101] != null }
        assertTrue("finalize total=2 parent=50 model=gpt-6-luna" in backend.log)
        turn.tearDown()
        assertTrue(live.calls.isEmpty())
        assertFalse("activate.live" in audio.events)
    }

    @Test
    fun aRecordingThatIsGoneOnWithIsNoConversation() = test {
        turn.live = live
        turn.resumeInterrupted(
            draft("""{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}"""),
        )
        wait("recording") { turn.state == State.RECORDING }
        assertTrue(live.calls.isEmpty())
        assertFalse(recorder.storeOnly)
        assertNull("no word about it", turn.alone)
        // The conversation it may have been was over before Stop: the usual reply comes.
        turn.stop()
        wait("finalized") { isFinalized() }
        assertEquals(listOf(true), backend.gaveWay)
    }

    /** An account without live: the request is the one it always was. */
    @Test
    fun withoutLiveAContinuedRecordingSaysNothingOfIt() = test {
        live.isOffered = false
        turn.live = live
        turn.resumeInterrupted(
            draft("""{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}"""),
        )
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("finalized") { isFinalized() }
        assertEquals(listOf(false), backend.gaveWay)
    }

    /** The phone doesn't give the conversation its sound: a recording as ever, said on the screen. */
    @Test
    fun withoutThePhonesSoundItIsARecording() = test {
        live.givesSound = false
        record()
        assertEquals(CallAlone.REFUSED, turn.alone)
        assertFalse(turn.isLive)
        assertTrue("activate.record" in audio.events)
        assertFalse(recorder.storeOnly)
        assertTrue("no alarm", notices.toasts.isEmpty())
        turn.stop()
        wait("finalized") { isFinalized() }
    }

    // Stop

    @Test
    fun stopIsAnsweredWithTheUsualReply() = test {
        aReplyComes()
        record()
        turn.stop()
        assertEquals("stop", live.calls.last())
        assertEquals(State.STOPPING, turn.state)
        assertTrue("no silence between the microphone and the reply", audio.cueOn)

        live.over(CallOver.Answered(replyId = 101, entryId = 100), node = 100)
        assertEquals(State.AWAITING_AUDIO, turn.state)
        assertTrue(turn.hasRecordedMessage)
        wait("attached") { backend.streams[101] != null }
        assertFalse("the server has ended the recording", isFinalized())
        assertTrue("stop" in recorder.calls)
        wait("the phone keeps nothing of it") { "forget" in recorder.calls }

        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/b0.mp3","duration":2}""")
        backend.push(101, "all_complete", """{"continuation_node_id":null}""")
        wait("not generating") { turn.state == State.PLAYING && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        assertEquals("the next turn replies to this reply", 101, turn.threadParentId)

        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.continueConversation()
        wait("recording again") { turn.state == State.RECORDING }
        assertEquals("live again", "open 101", live.calls.last())
    }

    /** Stop just as Loore begins to speak: this answer is said to its end, and nothing sounds over it. */
    @Test
    fun stopAsLooreBeginsToSpeak() = test {
        live.stopsForLast = true
        record()
        live.onNode!!(77)
        live.hasAnswered = true
        turn.stop()
        assertEquals(State.STOPPING, turn.state)
        assertFalse("the screen is still the conversation's", turn.snapshot.value.closes)
        assertFalse("the sound of thinking is not played over Loore's voice", audio.cueOn)
        turn.stop()
        assertEquals("a second press reaches the conversation", 2, live.calls.count { it == "stop" })
        live.onSaidLast!!()
        assertTrue("now the reflection is done", turn.snapshot.value.closes)
        assertFalse(audio.cueOn)
        live.over(CallOver.Ended(CallEndReason.STOPPED), node = 77)
        assertEquals(Phase.READY, turn.phase)
        assertEquals(77, turn.threadParentId)
    }

    // Loore's last turn

    private suspend fun stopAfterAnAnswer(entryId: Int? = 100, node: Int = 100, aloud: Boolean = false) {
        record()
        live.onNode!!(77)
        live.hasAnswered = true
        turn.stop()
        assertTrue("the ready screen, from the press on Stop on", turn.snapshot.value.closes)
        assertFalse("nothing says that a reply comes", audio.cueOn)
        live.over(CallOver.Closing(replyId = 101, entryId = entryId, aloud = aloud, why = CallEndReason.STOPPED), node = node)
        assertEquals("Record is back", Phase.READY, turn.phase)
        assertFalse(turn.snapshot.value.closes)
        assertEquals(Closing.NOTING, turn.closing)
        assertFalse(audio.cueOn)
    }

    /**
     * Loore says a few closing words, then it notes things down in silence. Until the words
     * come the screen is ready; then they are played as a reply is.
     */
    @Test
    fun theClosingWordsAreSpokenAndTheRestIsSilent() = test {
        fun going(tts: String, content: String? = null) =
            llm(101, "processing", tts = tts, streaming = true, content = content, closing = true, aloud = true)
        val meta = """[{"name":"update_artifact","status":"success"}]"""
        backend.llmStatuses[101] = List(3) { going("processing") } + List(20) { going("completed", "Sleep well.") } +
            llm(101, "completed", tts = "completed", streaming = true, content = "Sleep well.", closing = true, aloud = true, meta = meta)
        stopAfterAnAnswer(aloud = true)
        assertTrue("the phone stays awake for them", "awake" in audio.events)
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        wait("spoken") { turn.state == State.PLAYING }
        assertEquals(Phase.PLAYBACK, turn.phase)
        backend.push(101, "all_complete", """{"tts_url":"/media/e.mp3","continuation_node_id":null,"preview":"Sleep well."}""")
        wait("nothing more is said") { !audio.fakeQueue.generatingTTS }
        wait("shown while its tools still run") { turn.replyContent == "Sleep well." }
        turn.queueFinished()
        assertEquals("not back to thinking", State.DONE, turn.state)
        assertEquals("still noting", Closing.NOTING, turn.closing)
        assertNull("its cards come when all is done", turn.toolCallsMeta)

        wait("done", timeout = 60.0) { turn.closing == Closing.SAID }
        assertEquals("Sleep well.", turn.replyContent)
        assertEquals("update_artifact", turn.toolCallsMeta?.single()?.name)
        assertEquals(101, turn.threadParentId)
        assertEquals(listOf("/media/e0.mp3"), audio.fakeQueue.urls)
        assertTrue(backend.log.none { it.startsWith("tts") })
        assertEquals("no spoken announcement either", State.DONE, turn.state)
        assertEquals(0, errorSounds)
    }

    /** Record pressed before the words begin: they are never spoken. */
    @Test
    fun recordBeforeTheClosingWordsKeepsThemSilent() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true, closing = true, aloud = true))
        stopAfterAnAnswer(aloud = true)
        wait("attached") { backend.streams[101] != null }
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        delay(700)
        turn.start()
        wait("recording again") { turn.state == State.RECORDING }
        assertEquals("press 101", live.calls.last { it.startsWith("press") })
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        delay(20_000)
        assertEquals(State.RECORDING, turn.state)
        assertTrue(audio.fakeQueue.urls.isEmpty())
        assertEquals(Closing.NONE, turn.closing)
    }

    /** Pressed while they are spoken: they stop. */
    @Test
    fun recordWhileTheClosingWordsAreSpokenStopsThem() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true, closing = true, aloud = true))
        stopAfterAnAnswer(aloud = true)
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        wait("spoken") { turn.state == State.PLAYING }
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.continueConversation()
        wait("recording again") { turn.state == State.RECORDING }
        assertEquals("press 101", live.calls.last { it.startsWith("press") })
        assertFalse(audio.fakeQueue.hasAudio)
    }

    /** The phone asked for the microphone after the tap on Record, and the words began meanwhile: the tap counts. */
    @Test
    fun aTapOnRecordCountsWhenTheClosingWordsBeginAfterIt() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true, closing = true, aloud = true))
        stopAfterAnAnswer(aloud = true)
        wait("attached") { backend.streams[101] != null }
        delay(700)
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        wait("spoken") { turn.state == State.PLAYING }
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.start()
        wait("recording again") { turn.state == State.RECORDING }
        assertFalse(audio.fakeQueue.hasAudio)
        assertEquals(Closing.NONE, turn.closing)
    }

    /** No sound for them: the words stand on the ready screen, without an alarm. */
    @Test
    fun closingWordsThatCannotBeSpokenAreShown() = test {
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = null, content = "Sleep well.", closing = true, aloud = true))
        backend.ttsTriggerError[101] = apiError(500, """{"error":"no"}""")
        stopAfterAnAnswer(aloud = true)
        wait("shown") { turn.closing == Closing.SAID && turn.state == State.IDLE }
        assertEquals("Sleep well.", turn.replyContent)
        assertFalse(turn.hasError)
        assertEquals(0, errorSounds)
        assertTrue(notices.toasts.isEmpty())
    }

    /** Nothing to add, and it was to be spoken: the screen is simply ready. */
    @Test
    fun nothingToAddAloudIsSilent() = test {
        backend.llmStatusErrors[101] = apiError(404, """{"error":"Node not found"}""")
        stopAfterAnAnswer(entryId = null, node = 77, aloud = true)
        wait("over") { turn.closing == Closing.NONE }
        assertEquals(State.IDLE, turn.state)
        assertEquals(77, turn.threadParentId)
        assertEquals(0, errorSounds)
    }

    /** The same when its speech was listened for already: what the stream says later rings no alarm. */
    @Test
    fun nothingToAddEndsTheListeningToo() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true, closing = true, aloud = true))
        stopAfterAnAnswer(entryId = null, node = 77, aloud = true)
        wait("attached") { backend.streams[101] != null }
        backend.llmStatusErrors[101] = apiError(404, """{"error":"Node not found"}""")
        wait("over") { turn.closing == Closing.NONE }
        backend.push(101, "error", """{"error":"There is no such node."}""")
        delay(2000)
        assertEquals(State.IDLE, turn.state)
        assertEquals(0, errorSounds)
        assertFalse(turn.hasError)
        assertTrue(notices.toasts.isEmpty() && spoken.isEmpty())
    }

    /** Left out (the usage limit, a change that waits): the person is done all the same. */
    @Test
    fun aClosingTurnThatIsLeftOutIsNoError() = test {
        backend.approvalLists[100] = listOf(ToolApproval(id = 31, turnNodeId = 90, title = "Change your To-do list"))
        record()
        live.hasAnswered = true
        turn.stop()
        live.over(CallOver.Done(CallEndReason.STOPPED, entryId = 100, code = "approval_pending"), node = 100)
        assertEquals(Phase.READY, turn.phase)
        assertEquals(Closing.NONE, turn.closing)
        assertTrue(notices.toasts.isEmpty())
        wait("what waits is shown now") { turn.snapshot.value.approvalDialogDue }
    }

    /** `aloud` is off on the server: the words are only written. */
    @Test
    fun afterAConversationLooreClosesQuietly() = test {
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = null, closing = true),
            llm(101, "completed", tts = null, content = "The question about the garden is still open.", closing = true),
        )
        stopAfterAnAnswer()
        assertNull(turn.replyContent)
        assertEquals("Text Mode: it may still go away, so what it stands under", 100, turn.textModeNodeId)
        assertNull("a glean reads it too, so it waits", turn.gleanAnchor)
        assertFalse(isFinalized())

        wait("its text") { turn.closing == Closing.SAID }
        assertEquals("The question about the garden is still open.", turn.replyContent)
        assertEquals(Phase.READY, turn.phase)
        assertEquals(101, turn.lastReplyNodeId)
        assertEquals("the next conversation goes on under it", 101, turn.threadParentId)
        assertEquals(101, turn.textModeNodeId)
        assertEquals(101, turn.gleanAnchor)
        delay(20_000)
        assertTrue("nothing is read aloud", backend.streams.isEmpty() && backend.log.none { it.startsWith("tts") })
        assertTrue(audio.fakeQueue.urls.isEmpty())
        assertTrue(notices.toasts.isEmpty())
        assertEquals(0, errorSounds)
    }

    /** No words, but it did something: that stands there, and nothing is spoken. */
    @Test
    fun aClosingTurnThatOnlyDidSomething() = test {
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = "pending", closing = true, aloud = true),
            llm(101, "completed", tts = null, content = "(updating your memory…)", closing = true, aloud = false),
        )
        stopAfterAnAnswer(aloud = true)
        wait("done") { turn.closing == Closing.SAID }
        assertEquals("(updating your memory…)", turn.replyContent)
        assertEquals(State.IDLE, turn.state)
        assertTrue(audio.fakeQueue.urls.isEmpty() && backend.log.none { it.startsWith("tts") })
        assertEquals(0, errorSounds)
    }

    /** Three minutes without a word: said as before, and Loore closes as after Stop. */
    @Test
    fun threeQuietMinutesAfterAnAnswerCloseToo() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = null, closing = true))
        record()
        live.onNode!!(77)
        live.hasAnswered = true
        live.over(CallOver.Closing(replyId = 101, entryId = null, aloud = false, why = CallEndReason.QUIET), node = 77)
        assertEquals(listOf(VoiceTurnController.NOBODY_SPOKE_MESSAGE), notices.toasts)
        assertEquals(Phase.READY, turn.phase)
        assertEquals(Closing.NOTING, turn.closing)
    }

    /** No answer about it for minutes: the line goes, and the thread has the rest. */
    @Test
    fun aClosingTurnThatIsLost() = test {
        stopAfterAnAnswer(aloud = true)
        wait("given up", timeout = 3600.0) { turn.closing == Closing.NONE }
        assertEquals(State.IDLE, turn.state)
        assertEquals("what is said next stands under it", 101, turn.threadParentId)
        assertTrue(notices.toasts.isEmpty())
        assertEquals(0, errorSounds)
    }

    /** The connection goes after Stop: Loore doesn't begin to speak when it is back much later. */
    @Test
    fun withoutAnAnswerTheClosingWordsAreGivenUp() = test {
        turn.timings.llmGiveUp = 3600.0
        backend.llmStatusErrors[101] = apiError(503, "{}")
        stopAfterAnAnswer(aloud = true)
        val before = elapsedMs
        wait("given up", timeout = 300.0) { turn.closing == Closing.NONE }
        assertTrue("after two minutes: ${elapsedMs - before}", elapsedMs - before in 119_000..125_000)
        assertEquals(State.IDLE, turn.state)
        backend.llmStatusErrors.clear()
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = null, content = "Sleep well.", closing = true, aloud = true))
        delay(60_000)
        assertEquals(State.IDLE, turn.state)
        assertTrue(audio.fakeQueue.urls.isEmpty() && backend.log.none { it.startsWith("tts") })
        assertTrue(notices.toasts.isEmpty())
        assertEquals(0, errorSounds)
    }

    /** The connection goes in the middle of the words and stays away: the player doesn't wait for the rest for ever. */
    @Test
    fun theConnectionGoesWhileTheClosingWordsAreSpoken() = test {
        turn.timings.llmGiveUp = 3600.0
        audio.fakeQueue.onFinished = { turn.queueFinished() }
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = "processing", streaming = true, content = "Sleep well.", closing = true, aloud = true),
        )
        stopAfterAnAnswer(aloud = true)
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        wait("spoken") { turn.state == State.PLAYING }
        backend.llmStatusErrors[101] = apiError(503, "{}")
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        assertEquals(State.DRAINING, turn.state)
        wait("over", timeout = 300.0) { turn.state == State.DONE }
        assertFalse(audio.fakeQueue.generatingTTS)
        assertEquals("the words stay", "Sleep well.", turn.replyContent)
        assertEquals(Closing.SAID, turn.closing)
        assertEquals(0, errorSounds)
    }

    /** The phone slept: the words stand on the screen then, and nothing speaks into the room. */
    @Test
    fun wordsThatComeLongAfterStopAreOnlyShown() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true, closing = true, aloud = true))
        stopAfterAnAnswer(aloud = true)
        wait("attached") { backend.streams[101] != null }
        backend.llmStatusTakes = 300.0
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = "completed", content = "Sleep well.", closing = true, aloud = true))
        delay(130_000)
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        wait("shown", timeout = 600.0) { turn.closing == Closing.SAID }
        assertEquals("Sleep well.", turn.replyContent)
        assertEquals(State.IDLE, turn.state)
        delay(60_000)
        assertTrue(audio.fakeQueue.urls.isEmpty() && backend.log.none { it.startsWith("tts") })
    }

    /** Loore had the last word and has nothing to add: the thread ends with that word. */
    @Test
    fun aClosingTurnWithNothingToSay() = test {
        backend.llmStatusErrors[101] = apiError(404, """{"error":"Node not found"}""")
        stopAfterAnAnswer(entryId = null, node = 77)
        wait("over") { turn.closing == Closing.NONE }
        assertEquals(77, turn.threadParentId)
        assertEquals(77, turn.textModeNodeId)
        assertEquals(77, turn.gleanAnchor)
        assertFalse(turn.hasError)
        assertTrue(notices.toasts.isEmpty())
    }

    /** What was said is in the thread, and there the failure stands: nothing is thrown at the person here. */
    @Test
    fun aClosingTurnThatFailsIsQuiet() = test {
        backend.llmStatuses[101] = listOf(llm(101, "failed", tts = null, error = "Provider is down", closing = true))
        stopAfterAnAnswer()
        wait("over") { turn.closing == Closing.NONE }
        assertEquals(100, turn.threadParentId)
        assertFalse(turn.hasError)
        assertTrue(notices.toasts.isEmpty())
        assertEquals(0, errorSounds)
    }

    /** Record doesn't wait for it: the text is left to the thread, and the new conversation goes under it. */
    @Test
    fun recordWhileLooreStillNotes() = test {
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = null, closing = true), llm(101, "processing", tts = null, closing = true),
            llm(101, "completed", tts = null, content = "Late.", closing = true),
        )
        stopAfterAnAnswer()
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        delay(700)
        turn.start()
        wait("recording again") { turn.state == State.RECORDING }
        assertEquals("press 101", live.calls.last { it.startsWith("press") })
        assertEquals(Closing.NONE, turn.closing)
        delay(20_000)
        assertEquals(State.RECORDING, turn.state)
        assertNull("not on this conversation's screen", turn.replyContent)
        assertEquals(101, turn.threadParentId)
    }

    /** Its proposals wait for a decision, as any reply's. */
    @Test
    fun whatTheClosingTurnProposesIsAskedAtOnce() = test {
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = null, content = "Here is the change.", closing = true))
        backend.approvalLists[101] = listOf(ToolApproval(id = 31, turnNodeId = 101, title = "Change your To-do list"))
        stopAfterAnAnswer()
        wait("the dialog") { turn.snapshot.value.approvalDialogDue }
        assertTrue("without the spoken announcement", audio.fakeQueue.urls.isEmpty())
    }

    /** Record stands where Stop was: the second tap of a double tap begins nothing. */
    @Test
    fun aDoubleTapOnStopIsNoRecord() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = null, closing = true))
        stopAfterAnAnswer()
        delay(250)
        turn.start()
        delay(1000)
        assertEquals("ready, and nothing records", State.IDLE, turn.state)
        assertEquals("one start", 1, live.calls.count { it.startsWith("press") })
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.start()
        wait("a later tap does") { turn.state == State.RECORDING }
    }

    /** Nor is the second tap on the Stop that silences Loore's last answer. */
    @Test
    fun aDoubleTapOnTheSecondStopIsNoRecord() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = null, closing = true))
        live.stopsForLast = true
        record()
        live.hasAnswered = true
        turn.stop()
        delay(3000)
        turn.stop()
        live.over(CallOver.Closing(replyId = 101, entryId = null, aloud = false, why = CallEndReason.STOPPED), node = 77)
        delay(250)
        turn.start()
        delay(1000)
        assertEquals(State.IDLE, turn.state)
        assertEquals("one start", 1, live.calls.count { it.startsWith("press") })
    }

    /** Stop fell back to the recording: its status names the reply, and that it closes. */
    @Test
    fun aRecordingThatEndsAConversationClosesQuietly() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100, closing = true))
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = null, content = "Short.", closing = true))
        record()
        live.hasAnswered = true
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        assertFalse(audio.cueOn)
        assertTrue("the screen doesn't say that Loore thinks", turn.snapshot.value.closes)
        wait("finalized") { isFinalized() }
        assertEquals("live was still running at Stop", listOf(false), backend.gaveWay)
        wait("its text") { turn.closing == Closing.SAID }
        assertEquals(Phase.READY, turn.phase)
        assertTrue(backend.streams.isEmpty())
    }

    /** A promised change is refused, or a piece of the sound never came: there is no entry, and it is said all the same. */
    @Test
    fun aWarningWithoutAnEntryIsShown() = test {
        backend.statuses = mutableListOf(status("completed", content = "", warning = "The change could not be made."))
        record()
        live.hasAnswered = true
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        wait("ready") { turn.state == State.IDLE }
        assertEquals(listOf("The change could not be made."), notices.toasts)
        assertEquals("what is said next stands where it stood", 77, turn.threadParentId)
        assertFalse(turn.snapshot.value.hasRecordedMessage)
        assertEquals(0, errorSounds)
    }

    /** The usage limit has its spoken sentence, as after any recording. */
    @Test
    fun aRefusalWithoutAnEntryIsSaid() = test {
        backend.statuses = mutableListOf(
            status("completed", content = "", warning = "The limit is reached.", warningCode = "monthly_spend_limit_reached"),
        )
        record()
        live.hasAnswered = true
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf("The limit is reached."), notices.toasts)
    }

    /** Its last answer never began to sound: Stop brings that one, as a usual reply that is waited for. */
    @Test
    fun anAnswerThatWasNeverHeardIsPlayedAfterStop() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100, content = ""))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        record()
        live.hasAnswered = true
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        assertFalse(audio.cueOn)
        wait("the reply is known") { turn.state == State.AWAITING_AUDIO }
        assertEquals(Phase.PROCESSING, turn.phase)
        assertTrue("they hear that it comes", audio.cueOn)
        assertTrue("under the last one they heard", backend.log.any { it.startsWith("finalize") && "parent=77" in it })
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":2}""")
        wait("spoken") { turn.state == State.PLAYING }
        assertEquals(Closing.NONE, turn.closing)
    }

    /** Live gave way before Stop, after an answer: the page promises the usual reply, and it comes. */
    @Test
    fun aRecordingThatWentOnAloneGetsTheUsualReply() = test {
        for (why in listOf(CallAlone.LOST, CallAlone.UNTIL_STOP)) {
            backend.statuses = mutableListOf(status("completed", llm = 101))
            aReplyComes()
            record()
            live.hasAnswered = true
            live.over(CallOver.Recording(why), parentId = 77)
            assertFalse(turn.snapshot.value.closes)
            turn.stop()
            assertTrue("Loore thinks", audio.cueOn)
            wait("spoken") { backend.streams[101] != null }
            assertEquals(Closing.NONE, turn.closing)
            assertTrue("the server is told", backend.gaveWay.last())
            turn.tearDown()
            backend.streams.clear()
        }
    }

    /** The recording's last words needed no reply, or it is left out: ready, without a word. */
    @Test
    fun aRecordingWhoseClosingTurnIsLeftOut() = test {
        backend.statuses = mutableListOf(sessionStatus("""{"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],"closing":true,"user_node_id":100}"""))
        record()
        live.hasAnswered = true
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        wait("ready") { turn.phase == Phase.READY }
        assertEquals(Closing.NONE, turn.closing)
        assertEquals(100, turn.threadParentId)
        assertTrue(notices.toasts.isEmpty())
        assertFalse(turn.hasError)
    }

    /** The status of the recording didn't say it, the reply's own does. */
    @Test
    fun aReplyThatTurnsOutToCloseIsNotSpoken() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100))
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = null, closing = true),
            llm(101, "completed", tts = null, content = "Short.", closing = true),
        )
        record()
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        wait("its text") { turn.closing == Closing.SAID }
        assertEquals(Phase.READY, turn.phase)
        assertTrue(backend.streams.isEmpty() && backend.log.none { it.startsWith("tts") })
    }

    @Test
    fun aNewScreenDoesNotShowTheLastClosing() = test {
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = null, closing = true))
        stopAfterAnAnswer()
        turn.startNewConversation(parentId = null)
        assertEquals(Closing.NONE, turn.closing)
        delay(5_000)
        assertNull(turn.threadParentId)
    }

    /** All was answered in the pauses: nothing thinks, and the screen is ready. */
    @Test
    fun stopWithNothingUnanswered() = test {
        record()
        live.onNode!!(77)
        turn.stop()
        live.over(CallOver.Ended(CallEndReason.STOPPED), node = 77)
        assertEquals(Phase.READY, turn.phase)
        assertFalse(audio.cueOn)
        assertEquals("the next recording goes on there", 77, turn.threadParentId)
        assertTrue(notices.toasts.isEmpty())
        wait("forgotten") { "forget" in recorder.calls }
        assertFalse(isFinalized())
    }

    @Test
    fun threeQuietMinutesEndItWithAWord() = test {
        record()
        live.over(CallOver.Ended(CallEndReason.QUIET))
        assertEquals(Phase.READY, turn.phase)
        assertEquals(listOf(VoiceTurnController.NOBODY_SPOKE_MESSAGE), notices.toasts)
        assertFalse(isFinalized())
    }

    /** Refused as after a recording: said aloud, and in words. */
    @Test
    fun stopIsRefused() = test {
        record()
        turn.stop()
        live.over(CallOver.Refused("You have used what is included this month.", "monthly_spend_limit_reached", entryId = 100), node = 100)
        wait("said") { spoken.isNotEmpty() }
        assertEquals(1, notices.capped)
        assertTrue("what was said is in the thread", turn.hasRecordedMessage)
        assertEquals(Phase.READY, turn.phase)
        assertFalse(isFinalized())
    }

    // Without the conversation

    /** Refused, or its connection is gone for good: a recording as today, without a word lost. */
    @Test
    fun theRecordingGoesOnAlone() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        aReplyComes()
        record()
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        assertEquals(State.RECORDING, turn.state)
        assertFalse(turn.isLive)
        assertEquals(CallAlone.LOST, turn.alone)
        assertFalse("the server writes the rest down", recorder.storeOnly)
        assertTrue("no alarm", notices.toasts.isEmpty())
        assertFalse("the microphone goes on", "reset" in live.calls)

        turn.stop()
        assertFalse("Stop is the recording's", "stop" in live.calls)
        wait("attached") { backend.streams[101] != null }
        assertTrue("under what was answered", "finalize total=2 parent=77 model=gpt-6-luna" in backend.log)
        assertTrue("the microphone goes with the recording", "reset" in live.calls)
        assertNull(turn.alone)
    }

    /** The system shows an open microphone: it is closed at Stop, however long the last pieces take. */
    @Test
    fun theMicrophoneClosesAtStopAndNotWithTheLastUpload() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        aReplyComes()
        recorder.stopDelay = 1.0
        record()
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        assertTrue(live.hasMicrophone)
        turn.stop()
        assertFalse(live.hasMicrophone)
        assertEquals(State.STOPPING, turn.state)
        assertFalse("the last pieces are still being sent", isFinalized())
        wait("attached") { backend.streams[101] != null }
        assertTrue("finalize total=2 parent=77 model=gpt-6-luna" in backend.log)
    }

    /** Without a network the uploads end late or not at all, and the screen may be left meanwhile. */
    @Test
    fun theMicrophoneClosesAtStopWithoutANetwork() = test {
        recorder.outcome = UploadOutcome(produced = 2, stored = 0, failed = listOf(0, 1))
        recorder.stopDelay = 1.0
        record()
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        turn.stop()
        assertFalse("at once", live.hasMicrophone)
        turn.tearDown()
        assertFalse(live.hasMicrophone)

        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        record()
        assertTrue("the next recording has its own", live.hasMicrophone)
        delay(1500) // the old pieces are given up
        assertTrue("and keeps it", live.hasMicrophone)
        assertEquals(State.RECORDING, turn.state)
        assertFalse(isFinalized())
    }

    /** The server takes four seconds to open the recording: what was said until Stop is heard, so Stop counts, too. */
    @Test
    fun stopBeforeTheRecordingIsOpenIsRemembered() = test {
        aReplyComes()
        backend.startDelay = 4.0
        turn.live = live
        turn.start()
        turn.stop()
        turn.stop()
        assertEquals(listOf("press 50", "stop early"), live.calls)
        assertEquals(State.STARTING, turn.state)
        assertTrue("the button says that it was pressed", turn.isStopping)
        wait("open", timeout = 5.0) { turn.state == State.STOPPING }
        assertEquals(listOf("press 50", "stop early", "open 50", "stop"), live.calls)
        assertEquals("start sid-1 from 0", recorder.calls.first())
        live.over(CallOver.Answered(replyId = 101, entryId = 100), node = 100)
        assertEquals(State.AWAITING_AUDIO, turn.state)
    }

    @Test
    fun stopAndTheRecordingNeverOpens() = test {
        backend.startDelay = 0.2
        backend.startResult = Result.failure(apiError(500, """{"error":"x"}"""))
        turn.live = live
        turn.start()
        turn.stop()
        wait("failed") { turn.state == State.IDLE }
        assertFalse(turn.isStopping)
        assertTrue("said as ever", turn.hasError)
        assertEquals(1, notices.toasts.size)
        assertEquals(listOf("press 50", "stop early", "reset"), live.calls)
        assertTrue(recorder.calls.none { it.startsWith("start") })
    }

    /** The server can't be reached while they are still there: what they said waits on the phone, and they are told so. */
    @Test
    fun aStartThatFailsKeepsWhatWasSaid() = test {
        for ((error, message) in listOf(
            apiError(503, "{}") to VoiceTurnController.SAID_IS_KEPT_MESSAGE,
            ApiError.Transport(ApiError.TransportKind.OFFLINE, "timeout") to VoiceTurnController.SAID_IS_KEPT_MESSAGE,
            apiError(401, "{}") to VoiceTurnController.SAID_WHILE_SIGNED_OUT_MESSAGE,
        )) {
            live.calls.clear()
            notices.toasts.clear()
            val kept = CallControllerTest.Microphone()
            live.kept = kept
            val waiting = mutableListOf<Triple<PcmSource, Int?, String>>()
            turn.onLeftUnopened = { sound, parentId, usage -> waiting.add(Triple(sound, parentId, usage)) }
            backend.startDelay = 4.0
            backend.startResult = Result.failure(error)
            turn.live = live
            turn.start()
            wait("failed", timeout = 5.0) { turn.state == State.IDLE }
            assertEquals(listOf(Triple<PcmSource, Int?, String>(kept, 50, "chat")), waiting)
            assertEquals(listOf(message), notices.toasts)
            assertTrue(turn.hasError)
            assertEquals(listOf("press 50", "take kept", "reset"), live.calls)
        }
    }

    /** Too little to keep, or the server's refusal: today's message, and nothing waits. */
    @Test
    fun aStartThatFailsWithNothingToKeepIsAsBefore() = test {
        turn.onLeftUnopened = { _, _, _ -> error("nothing is kept") }
        turn.live = live
        backend.startResult = Result.failure(apiError(503, "{}"))
        turn.start()
        wait("failed") { turn.state == State.IDLE }
        assertEquals(1, notices.toasts.size)
        assertFalse(VoiceTurnController.SAID_IS_KEPT_MESSAGE in notices.toasts)

        live.kept = CallControllerTest.Microphone()
        backend.startResult = Result.failure(apiError(429, """{"error":"Too many recordings.","code":"too_many_recordings"}"""))
        turn.start()
        wait("refused") { turn.state == State.IDLE }
        assertEquals("Too many recordings.", notices.toasts.last())
        assertFalse("take kept" in live.calls)
    }

    /** Without the conversation the microphone is not on yet: there is nothing to stop. */
    @Test
    fun stopBeforeAnOrdinaryRecordingIsOpenIsAsBefore() = test {
        live.isOffered = false
        backend.startDelay = 0.2
        turn.live = live
        turn.start()
        turn.stop()
        assertFalse(turn.isStopping)
        wait("records") { turn.state == State.RECORDING }
        assertTrue(live.calls.isEmpty())
    }

    /** Stop, and the conversation can't answer it: the recording is finalized, and nobody has to press again. */
    @Test
    fun stopFallsBackToTheRecording() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        aReplyComes()
        record()
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        assertEquals(State.STOPPING, turn.state)
        assertFalse(recorder.storeOnly)
        wait("attached") { backend.streams[101] != null }
        assertEquals(1, recorder.calls.count { it == "stop" })
        assertTrue("finalize total=2 parent=77 model=gpt-6-luna" in backend.log)
    }

    /** Stop was answered, and that answer never came here: the server names the reply. */
    @Test
    fun stopWasAnsweredAfterAll() = test {
        aReplyComes()
        backend.finalizeError = apiError(404, """{"error":"Session not found"}""")
        backend.statusError = apiError(404, """{"error":"Session not found","llm_node_id":101,"user_node_id":100}""")
        record()
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 50)
        wait("attached") { backend.streams[101] != null }
        assertEquals(0, errorSounds)
        assertTrue("forget" in recorder.calls)
    }

    /**
     * The answer to Stop and the last piece are both lost on the way. The server has ended the
     * recording, whose row is still there: it refuses the piece when it is sent again.
     */
    @Test
    fun stopWasAnsweredAndTheLastPieceIsRefused() = test {
        aReplyComes()
        recorder.stopDelay = 1.0
        recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1), isOver = true)
        backend.finalizeError = apiError(400, """{"error":"Streaming session is not in recording state"}""")
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100, content = ""))
        record()
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 50)
        wait("the reply is spoken as usual") { backend.streams[101] != null }
        assertTrue("nothing is missing", notices.toasts.isEmpty())
        assertEquals(0, errorSounds)
        assertTrue(turn.hasRecordedMessage)
        assertTrue("the piece doesn't wait on the phone", "forget" in recorder.calls)
    }

    /** Only the last piece was late: the server takes no more, and it doesn't wait on the phone. */
    @Test
    fun aPieceRefusedAfterStopWasAnswered() = test {
        aReplyComes()
        recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1), isOver = true)
        record()
        turn.stop()
        live.over(CallOver.Answered(replyId = 101, entryId = 100), node = 100)
        wait("forgotten") { "forget" in recorder.calls }
        assertTrue(notices.toasts.isEmpty())
    }

    /** A piece that is only late can still arrive: said, and kept. */
    @Test
    fun aPieceThatDidNotArriveIsStillSaid() = test {
        recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1))
        record()
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 50)
        wait("said") { turn.hasError }
        assertEquals(listOf(VoiceTurnController.MISSING_CHUNKS_MESSAGE), notices.toasts)
        assertFalse(isFinalized())
        assertFalse("forget" in recorder.calls)
    }

    @Test
    fun aRecordingThatWasNeverLiveIsMissedAsBefore() = test {
        live.isOffered = false
        backend.statusError = apiError(404, """{"error":"Session not found","llm_node_id":101,"user_node_id":100}""")
        record()
        turn.stop()
        wait("failed") { turn.hasError }
        assertNull(backend.streams[101])
    }

    // The clock, "Mute", another app

    @Test
    fun whatIsAnsweredIsNoLongerOnTheClock() = test {
        record()
        val along = live.along!!
        recorder.elapsed = 40.0
        val first = along.next()
        recorder.elapsed = 60.0
        wait("the clock runs") { turn.elapsed == 60.0 }
        along.answered(before = first)
        wait("only what has no answer") { turn.elapsed == 20.0 }
    }

    @Test
    fun muteIsTheConversationsAlsoWhenItIsAlone() = test {
        record()
        turn.mute(true)
        turn.mute(false)
        assertEquals(listOf("mute true", "mute false"), live.calls.takeLast(2))
        live.over(CallOver.Recording(CallAlone.UNTIL_STOP), parentId = 50)
        turn.mute(true)
        assertEquals("mute true", live.calls.last())
        assertFalse("the samples aren't dropped twice", "pause" in recorder.calls)
    }

    /** Nothing said before "Mute" waits on the phone until the piece would have been full. */
    @Test
    fun muteSendsWhatWasSaidBeforeIt() = test {
        record()
        turn.mute(true)
        assertEquals("live", 1, recorder.cuts)
        turn.mute(false)
        assertEquals("nothing new to send", 1, recorder.cuts)
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 50)
        turn.mute(true)
        assertEquals("alone", 2, recorder.cuts)
    }

    /** Its own recorder's microphone: "Mute" is the pause it always had. */
    @Test
    fun muteWithoutTheConversationsMicrophone() = test {
        live.givesSound = false
        record()
        turn.mute(true)
        assertTrue(turn.isPaused)
        assertTrue("pause" in recorder.calls)
        turn.mute(false)
        assertFalse(turn.isPaused)
    }

    @Test
    fun aPhoneCallWhileTheRecordingIsAlone() = test {
        record()
        live.over(CallOver.Recording(CallAlone.REFUSED), parentId = 50)
        live.onTaken!!(true)
        assertTrue(turn.isInterrupted)
        assertTrue("sound.interruption" in audio.events)
        live.onTaken!!(false)
        assertTrue("the person says when it goes on", turn.isInterrupted)
        turn.resumeRecording()
        assertFalse(turn.isInterrupted)
        live.onHeadsetLost!!()
        assertTrue(turn.isInterrupted)
    }

    // Leaving

    /** What has no answer yet is offered the next time, once the server has all of it and says so. */
    @Test
    fun leavingALiveRecording() = test {
        var looked = 0
        turn.onInterruptedLeft = { looked += 1 }
        record()
        val along = live.along!!
        turn.tearDown()
        assertEquals(State.IDLE, turn.state)
        assertTrue("reset" in live.calls)
        wait("sent") { "all is sent" in live.calls }
        assertTrue("leave" in recorder.calls)
        assertTrue("not before the conversation's end says so", backend.released.isEmpty())
        assertFalse(isFinalized())
        along.left()
        wait("offered") { looked == 1 }
        assertEquals(listOf("sid-1"), backend.released)
        assertTrue(backend.discarded.isEmpty())
    }

    /** A piece is still on the phone: it goes on being sent, and the recording isn't given free before. */
    @Test
    fun leavingWhileAPieceIsStillHere() = test {
        recorder.leaveResult = RecordingLeft.Pending("sid-1")
        var looked = 0
        turn.onInterruptedLeft = { looked += 1 }
        record()
        val along = live.along!!
        turn.tearDown()
        wait("sent") { "all is sent" in live.calls }
        along.left()
        wait("looked for") { looked == 1 }
        assertTrue(backend.released.isEmpty())
        assertTrue(backend.discarded.isEmpty())
    }

    /** Everything was answered: the server says that nothing of it is left. */
    @Test
    fun leavingWithNothingUnanswered() = test {
        record()
        val along = live.along!!
        turn.tearDown()
        along.discard()
        wait("gone") { backend.discarded == listOf("sid-1") }
        assertTrue(backend.released.isEmpty())
    }

    /** What was said waits on the phone until the server opens a recording for it. */
    private suspend fun leaveBeforeTheRecordingIsOpen(stops: Boolean) {
        backend.startDelay = 4.0
        val kept = CallControllerTest.Microphone()
        live.kept = kept
        val left = mutableListOf<Triple<PcmSource, Int?, String>>()
        turn.onLeftUnopened = { sound, parentId, usage -> left.add(Triple(sound, parentId, usage)) }
        turn.live = live
        turn.start()
        delay(1000)
        if (stops) turn.stop()
        turn.tearDown()
        assertEquals(State.IDLE, turn.state)
        assertEquals(listOf(Triple<PcmSource, Int?, String>(kept, 50, "chat")), left)
        assertEquals(listOf("press 50") + (if (stops) listOf("stop early") else emptyList()) + listOf("take kept", "reset"), live.calls)
        wait("the session that comes late is of no use", timeout = 5.0) { backend.discarded == listOf("sid-1") }
        assertTrue(recorder.calls.none { it.startsWith("start") })
    }

    @Test
    fun leavingBeforeTheRecordingIsOpenKeepsWhatWasSaid() = test { leaveBeforeTheRecordingIsOpen(stops = false) }

    @Test
    fun leavingAfterStopAndBeforeTheRecordingIsOpenKeepsItToo() = test { leaveBeforeTheRecordingIsOpen(stops = true) }

    @Test
    fun leavingWhileItStarts() = test {
        backend.startDelay = 0.2
        turn.live = live
        turn.start()
        assertEquals(State.STARTING, turn.state)
        wait("asked for") { backend.log.isNotEmpty() }
        turn.tearDown()
        assertEquals(listOf("press 50", "reset"), live.calls)
        wait("nothing records into it") { backend.discarded == listOf("sid-1") }
    }
}
