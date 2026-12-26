package org.loore.core.voice

import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runCurrent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordingDevice
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.UploadOutcome
import org.loore.core.model.ThreadLength
import org.loore.core.net.ApiError
import org.loore.core.net.ServerErrorBody
import org.loore.core.net.SseMessage
import org.loore.core.text.SpendCap
import org.loore.core.voice.VoiceTurnController.Phase
import org.loore.core.voice.VoiceTurnController.State

/**
 * The voice turn state machine against fakes (port of `VoiceTurnTests`), in
 * virtual time: no network, no microphone, no audio output.
 */
class VoiceTurnTest : VoiceTurnTestBase() {
    // MARK: Happy path

    @Test
    fun fullTurnFromRecordToPlaybackToDone() = test {
        backend.statuses = mutableListOf(status("finalizing"), status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llm(101, "processing"),
            llm(101, "completed", tts = "processing", content = "## Rivers\\nThe ice moves."),
        )
        assertEquals(Phase.READY, turn.phase)

        turn.start()
        assertEquals(Phase.RECORDING, turn.phase)
        wait("recording") { turn.state == State.RECORDING }
        assertEquals("init parent=50 ai=chat", backend.log.first())
        assertEquals(listOf("start sid-1 from 0"), recorder.calls)

        turn.stop()
        assertTrue(turn.isStopping)
        wait("attached") { backend.streams[101] != null }
        // The cue started before the recorder stopped, and the audio switched to playback.
        val cue = audio.events.indexOf("cue.start")
        val stop = audio.events.indexOf("recorder.stop")
        assertTrue(cue >= 0 && stop >= 0 && cue < stop)
        assertTrue(audio.events.contains("category.playback"))
        assertTrue(backend.log.contains("finalize total=2 parent=50 model=gpt-6-luna"))
        assertEquals(Phase.PROCESSING, turn.phase)
        assertEquals(State.AWAITING_AUDIO, turn.state)
        assertTrue(recorder.calls.contains("forget"))

        wait("completed") { turn.lastReplyNodeId == 101 }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}""")
        wait("playing") { turn.state == State.PLAYING }
        assertEquals(Phase.PLAYBACK, turn.phase)
        assertEquals(listOf("/media/a0.mp3"), audio.fakeQueue.urls)
        assertTrue(audio.fakeQueue.generatingTTS)
        assertEquals("Rivers The ice moves.", audio.fakeQueue.chapters.first().second)

        // Replayed chunk (reconnect) is ignored; the next one is appended.
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}""")
        backend.push(101, "chunk_ready", """{"chunk_index":1,"audio_url":"/media/a1.mp3","duration":3}""")
        wait("appended") { audio.fakeQueue.urls.size == 2 }

        // First audio playing: the cue stops and the timing marks go out.
        audio.fakeQueue.onPlaying?.invoke()
        turn.queueStartedPlaying()
        assertFalse(audio.cueOn)
        wait("timing") { backend.timingPosts.isNotEmpty() }
        val marks = backend.timingPosts.first().second
        for (stage in listOf("rec_stop", "finalize_acked", "llm_node_known", "tts_attach", "chunk_ready", "playing")) {
            assertNotNull(stage, marks[stage])
        }
        assertEquals(101, backend.timingPosts[0].first)

        backend.push(101, "all_complete", """{"tts_url":"/media/tts.mp3","continuation_node_id":null,"preview":"The ice"}""")
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        assertEquals(State.PLAYING, turn.state)
        turn.queueFinished()
        assertEquals(State.DONE, turn.state)
        assertEquals(Phase.PLAYBACK, turn.phase)
        assertEquals("the next turn replies to this reply", 101, turn.threadParentId)
        assertEquals("deactivate", audio.events.last())
    }

    @Test
    fun continueStartsANewTurnOnTheSameThread() = test {
        runToDone()
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        assertEquals("init parent=101 ai=chat", backend.log.last { it.startsWith("init") })
        assertTrue(audio.fakeQueue.stopped > 0)
    }

    private suspend fun runToDone() {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "completed", content = "Short."))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/b0.mp3","duration":2}""")
        backend.push(101, "all_complete", """{"continuation_node_id":null}""")
        wait("not generating") { turn.state == State.PLAYING && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
    }

    // MARK: Chains, drains, streaming placeholders

    @Test
    fun chainAppendsTheContinuationToTheSameQueue() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        backend.llmStatuses[102] = listOf(llm(102, "processing", tts = "processing", streaming = true))
        recordAndStop()
        wait("attached 101") { backend.streams[101] != null }

        // Spoken while written: placeholder chapter, renamed at all_complete.
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/i0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        assertEquals("…", audio.fakeQueue.chapters.first().second)
        backend.push(101, "all_complete", """{"continuation_node_id":102,"preview":"On it, looking that up"}""")
        wait("advanced") { backend.streams[102] != null }
        assertEquals("On it, looking that up", audio.fakeQueue.chapters.first().second)
        assertTrue(turn.awaitingNextNode)
        assertTrue(audio.fakeQueue.generatingTTS)

        // The interim audio ran out before the answer's audio: Thinking + cue.
        turn.queueDrained()
        assertEquals(State.DRAINING, turn.state)
        assertEquals(Phase.PROCESSING, turn.phase)
        assertTrue(audio.cueOn)

        backend.push(102, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/c0.mp3","duration":5}""")
        wait("second node") { audio.fakeQueue.urls.size == 2 }
        assertEquals(Phase.PLAYBACK, turn.phase)
        assertEquals(listOf(0, 1), audio.fakeQueue.chapters.map { it.first })
        turn.queueStartedPlaying()
        assertFalse(audio.cueOn)
        backend.push(102, "all_complete", """{"continuation_node_id":null,"preview":"The answer"}""")
        wait("done generating") { !audio.fakeQueue.generatingTTS }
        assertEquals(listOf("On it, looking that up", "The answer"), audio.fakeQueue.chapters.map { it.second })
    }

    @Test
    fun drainMidReplyKeepsThePlayerAndPlaysTheCue() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/d0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        turn.queueStartedPlaying()
        turn.queueDrained()
        assertEquals("a drain inside one node keeps the player", Phase.PLAYBACK, turn.phase)
        assertTrue(audio.cueOn)
        backend.push(101, "chunk_ready", """{"chunk_index":1,"audio_url":"/media/d1.mp3","duration":2}""")
        wait("resumed") { turn.state == State.PLAYING }
        turn.queueStartedPlaying()
        assertFalse(audio.cueOn)
    }

    // MARK: Stream answers JSON; REST delivery

    @Test
    fun streamJSONAnswerDeliversTheWholeFile() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.streams[101]?.trySend(SseMessage.Response(200, """{"status":"completed","tts_url":"/media/full.mp3"}"""))
        wait("delivered") { audio.fakeQueue.urls == listOf("/media/full.mp3") }
        assertEquals(State.PLAYING, turn.state)
        // Nothing more comes once the approval announcement's answer is in
        // (`finishReply` waits for it in its own job).
        wait("done generating") { !audio.fakeQueue.generatingTTS }
        assertEquals(State.PLAYING, turn.state)
        assertEquals(listOf("/media/full.mp3"), audio.fakeQueue.urls)
    }

    @Test
    fun postTTSReadyDeliversWhenTheStreamIsNotAttached() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = null, content = "Done."))
        backend.ttsTrigger[101] = TTSTriggerOutcome.Ready("/media/ready.mp3")
        recordAndStop()
        wait("delivered") { audio.fakeQueue.urls == listOf("/media/ready.mp3") }
        assertTrue(backend.log.contains("tts 101"))
        assertFalse(backend.log.contains("attach 101"))
    }

    // M9: POST /tts at completion must not duplicate or cut a reply whose stream is attached.

    @Test
    fun streamedReplySkipsPostTTS() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = "processing", streaming = true),
            llm(101, "completed", tts = "processing", streaming = true, content = "Done."),
        )
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        wait("completed") { turn.lastReplyNodeId == 101 }
        delay(50)
        assertFalse("the web skips POST /tts for a streamed node", backend.log.contains("tts 101"))
    }

    @Test
    fun postTTSAnsweringReadyAfterStreamedChunksDoesNotDuplicateTheReply() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "pending"))
        backend.ttsTrigger[101] = TTSTriggerOutcome.Ready("/media/full.mp3")
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        // The TTS finished before the stream's all_complete reached the app.
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = "completed", content = "Done."))
        wait("triggered") { backend.log.contains("tts 101") }
        wait("reattached") { backend.streamRequests.size == 2 }
        assertEquals("resumes after the last chunk it has", 0, backend.streamRequests.last().second)
        assertEquals("the whole file is not appended after the chunks", listOf("/media/e0.mp3"), audio.fakeQueue.urls)
        assertTrue(audio.fakeQueue.generatingTTS)
        backend.push(101, "chunk_ready", """{"chunk_index":1,"audio_url":"/media/e1.mp3","duration":2}""")
        backend.push(101, "all_complete", """{"tts_url":"/media/full.mp3","continuation_node_id":null}""")
        wait("done generating") { !audio.fakeQueue.generatingTTS }
        assertEquals(listOf("/media/e0.mp3", "/media/e1.mp3"), audio.fakeQueue.urls)
    }

    @Test
    fun postTTSErrorWhileTheStreamIsAttachedKeepsTheReply() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "pending"))
        backend.ttsTriggerError[101] = ApiError.SpendCapReached("capped")
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/f0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = "processing", content = "Done."))
        wait("triggered") { backend.log.contains("tts 101") }
        delay(30)
        assertEquals("a 402 on POST /tts does not cut a reply that is streaming", State.PLAYING, turn.state)
        assertFalse(turn.hasError)
        backend.push(101, "chunk_ready", """{"chunk_index":1,"audio_url":"/media/f1.mp3","duration":2}""")
        wait("second chunk") { audio.fakeQueue.urls.size == 2 }
    }

    // M13: a first chunk that arrives long after completion (slow TTS) still plays.
    @Test
    fun lateFirstChunkAfterCompletionStillPlays() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "pending"), llm(101, "completed", tts = "processing", content = "Slow."))
        backend.ttsTrigger[101] = TTSTriggerOutcome.Started
        recordAndStop()
        wait("completed") { turn.lastReplyNodeId == 101 }
        // Longer than the old 60 s net at test scale (1 s); reconcile keeps running.
        delay(1300)
        assertEquals(State.AWAITING_AUDIO, turn.state)
        assertTrue("still thinking, still audible", audio.cueOn)
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/late0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        assertEquals(listOf("/media/late0.mp3"), audio.fakeQueue.urls)
    }

    // M12: the thinking cue cannot loop forever.

    @Test
    fun replyDeadlineEndsTheTurn() = test {
        turn.timings.llmGiveUp = 0.15
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertFalse(audio.cueOn)
        assertEquals(listOf("The reply is taking too long. It will be in the thread once it's ready."), notices.toasts)
        assertEquals(1, errorSounds)
    }

    @Test
    fun unreachableReplyStatusEndsTheTurn() = test {
        turn.timings.llmErrorGiveUp = 0.15
        backend.statuses = mutableListOf(status("completed", llm = 101))
        // No llm-status answers for 101: every poll fails.
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertFalse(audio.cueOn)
        assertEquals(listOf("Can't reach Loore to get the reply. It will be in the thread once it's ready."), notices.toasts)
        assertEquals(1, errorSounds)
    }

    @Test
    fun cueTimeIsCappedPerWait() = test {
        turn.timings.cueCap = 0.2
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("thinking") { turn.state == State.AWAITING_AUDIO }
        assertTrue(audio.cueOn)
        wait("cue capped") { !audio.cueOn }
        assertEquals("the turn still waits, silently", State.AWAITING_AUDIO, turn.state)
        turn.systemInterruptionEnded()
        assertFalse("the budget is spent for this wait", audio.cueOn)
    }

    @Test
    fun aWaitAfterPlaybackGetsAFreshCueBudget() = test {
        turn.timings.cueCap = 0.2
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        recordAndStop()
        wait("cue capped") { !audio.cueOn && turn.state == State.AWAITING_AUDIO }
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        turn.queueStartedPlaying()
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        assertTrue("a new wait after audio played gets its own cue budget", audio.cueOn)
    }

    @Test
    fun pausingDuringADrainSilencesTheCue() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        turn.queueStartedPlaying()
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        assertTrue(audio.cueOn)
        // Headphones out / lock-screen pause.
        audio.fakeQueue.isPlaying = false
        turn.playbackPaused()
        assertFalse(audio.cueOn)
        turn.systemInterruptionEnded()
        assertFalse("an interruption ending does not restart the cue under a paused reply", audio.cueOn)
        audio.fakeQueue.isPlaying = true
        turn.playbackResumed()
        assertTrue("play while still waiting: the cue again", audio.cueOn)
    }

    // M11: a "next" (cancel) while Stop uploads the last chunks must not drop the recording.
    @Test
    fun cancelDuringStopIsIgnoredAndTheTurnFinalizes() = test {
        recorder.stopDelay = 0.1
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        assertEquals(State.STOPPING, turn.state)
        turn.cancelProcessing()
        assertEquals(State.STOPPING, turn.state)
        wait("finalized") { backend.log.any { it.startsWith("finalize") } }
        wait("thinking") { turn.state == State.AWAITING_AUDIO }
    }

    /**
     * Review of #682: a pause longer than the server's 45 s liveness window
     * (nothing is sent while paused). After Resume and Stop the turn is
     * finalized with every chunk, so what was recorded before and after the
     * pause is transcribed.
     */
    @Test
    fun aLongPauseThenStopFinalizesTheWholeRecording() = test {
        recorder.outcome = UploadOutcome(produced = 4, stored = 4, failed = emptyList())
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.pauseRecording()
        assertTrue(turn.isPaused)
        delay(50)
        turn.resumeRecording()
        assertFalse(turn.isPaused)
        turn.stop()
        wait("finalized") { backend.log.any { it.startsWith("finalize total=4") } }
        wait("thinking") { turn.state == State.AWAITING_AUDIO }
        assertFalse(turn.hasError)
        assertEquals(1, recorder.calls.count { it == "pause" })
    }

    // Stop sends the recording, also when the screen is left right after it (A.247); the audio is not taken back (M11).
    @Test
    fun leavingAfterStopStillSendsTheRecording() = test {
        recorder.stopDelay = 0.1
        recordAndStop()
        turn.tearDown()
        assertEquals(listOf("deactivate", "conversation.ended"), audio.events.takeLast(2))
        wait("finalized") { backend.log.contains("finalize total=2 parent=50 model=gpt-6-luna") }
        delay(200)
        assertFalse(audio.events.contains("category.playback"))
        assertEquals("nobody waits for a reply", State.IDLE, turn.state)
        assertFalse(backend.log.contains("status"))
        assertEquals(listOf("sid-1"), recorder.forgotten)
        assertTrue(notices.toasts.isEmpty())
    }

    // What went wrong with it is still said, without the error sound: another recording may run.
    @Test
    fun aRecordingLeftAfterStopSaysWhatWentWrong() = test {
        recorder.stopDelay = 0.1
        recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1))
        recordAndStop()
        turn.tearDown()
        wait("said") { notices.toasts.isNotEmpty() }
        assertEquals(listOf(VoiceTurnController.MISSING_CHUNKS_MESSAGE), notices.toasts)
        assertEquals(listOf("sid-1"), recorder.letGone)
        assertFalse(backend.log.any { it.startsWith("finalize") })
        assertEquals(0, errorSounds)
        assertFalse(turn.hasError)
    }

    // The account signed out meanwhile: nothing of it can be sent now, and there is nobody to tell.
    @Test
    fun aRecordingStoppedAtASignOutSaysNothing() = test {
        recorder.stopDelay = 0.1
        recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1), gone = true)
        recordAndStop()
        turn.tearDown()
        delay(200)
        assertTrue(notices.toasts.isEmpty() && notices.lasting.isEmpty())
        assertFalse(backend.log.contains("discard") || backend.log.any { it.startsWith("finalize") })
    }

    // M10: returning to the Voice screen must not apply its route parameters again.

    /** The route applied, and its reply played, as the screen does once its checks are done. */
    private fun open(route: VoiceRouteParameters) {
        route.applyOnce(turn)
        route.playReplyOnce(turn)
    }

    // Device test: a new Voice screen continued the last thread, which had been deleted.
    @Test
    fun aNewVoiceScreenWithoutParentStartsANewConversation() = test {
        VoiceRouteParameters(7, null).applyOnce(turn)
        runToDone()
        assertEquals(101, turn.threadParentId)
        VoiceRouteParameters(null, null).applyOnce(turn)
        assertNull("the next recording must not reply to the old thread", turn.threadParentId)
    }

    // Device test: "Voice Mode" on an earlier node showed the old session instead of branching.
    @Test
    fun voiceModeOnAnEarlierNodeBranchesFromIt() = test {
        runToDone()
        assertEquals(State.DONE, turn.state)
        backend.llmStatuses[201] = listOf(llm(201, "completed", content = "Branch."))
        open(VoiceRouteParameters(50, 201))
        assertEquals("the new reply is awaited, not the old session shown", State.AWAITING_AUDIO, turn.state)
        assertEquals(50, turn.threadParentId)
        assertTrue("the old reply is not part of the new conversation", audio.fakeQueue.urls.isEmpty())
        wait("the new reply's audio is requested") { backend.log.contains("tts 201") }
    }

    /**
     * A person without an invitation's first question (Peter, 2026-12-22: "It
     * should be read out loud as Loore's first message"): a completed reply
     * whose speech the server answers at once, played as any reply; then the
     * record button.
     */
    @Test
    fun theFirstQuestionIsPlayedAsAReplyThenVoiceWaitsForTheAnswer() = test {
        val clip = "/api/free-period/question.mp3?v=abc"
        backend.llmStatuses[12] = listOf(llm(12, "completed", tts = null, content = "What brought you here?"))
        backend.ttsTrigger[12] = TTSTriggerOutcome.Ready(clip)
        var saved = 0
        turn.onEntrySaved = { saved += 1 }
        open(VoiceRouteParameters(12, 12))
        wait("the question is queued") { audio.fakeQueue.urls == listOf(clip) }
        assertEquals(Phase.PLAYBACK, turn.phase)
        turn.queueFinished()
        assertEquals(State.DONE, turn.state)
        assertFalse(turn.hasError)
        assertEquals("the answer goes under the question", 12, turn.threadParentId)
        assertEquals(0, saved)
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        assertEquals(12, turn.threadParentId)
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        turn.stop()
        wait("the reply") { backend.streams[101] != null }
        assertEquals("the person has written something", 1, saved)
    }

    @Test
    fun aNewVoiceScreenKeepsARecordingInProgress() = test {
        VoiceRouteParameters(7, null).applyOnce(turn)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        VoiceRouteParameters(9, null).applyOnce(turn)
        assertEquals(State.RECORDING, turn.state)
        assertEquals(7, turn.threadParentId)
    }

    @Test
    fun leavingVoiceForgetsTheThread() = test {
        runToDone()
        assertNotNull(turn.lastReplyNodeId)
        turn.tearDown()
        assertNull(turn.threadParentId)
        assertNull(turn.lastReplyNodeId)
        assertNull("the next Voice screen's Text Mode starts afresh", turn.textModeNodeId)
    }

    // MARK: Text Mode (2026-12-15)

    // The owner's report (on the iPhone, same code here): a Voice turn, the reply
    // heard, Text Mode at once, and a fresh Text mode screen instead of the reply.
    // A reply spoken while it is written (#367) plays before its text is done, and
    // Text Mode waited for the finished text (lastReplyNodeId).

    /** A new conversation's first reply, spoken while it is written: named, its text still coming. */
    private suspend fun streamFirstReply() {
        turn.startNewConversation(null)
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
    }

    @Test
    fun textModeWhileTheReplyIsWrittenOpensIt() = test {
        streamFirstReply()
        assertEquals(Phase.PROCESSING, turn.phase)
        assertNull("its text is still being written", turn.lastReplyNodeId)
        assertEquals("the reply's page, not a fresh Text mode", 101, turn.textModeNodeId)
    }

    @Test
    fun textModeWhileTheReplyIsSpokenOpensIt() = test {
        streamFirstReply()
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/s0.mp3","duration":3}""")
        wait("playing") { turn.state == State.PLAYING }
        assertEquals(Phase.PLAYBACK, turn.phase)
        assertNull("heard before its text is done", turn.lastReplyNodeId)
        assertEquals(101, turn.textModeNodeId)
    }

    @Test
    fun textModeOnceTheReplyIsWrittenAndHeardOpensIt() = test {
        streamFirstReply()
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/s0.mp3","duration":3}""")
        wait("playing") { turn.state == State.PLAYING }
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = "processing", streaming = true, content = "Short."))
        wait("written") { turn.lastReplyNodeId == 101 }
        assertEquals("written, still spoken", 101, turn.textModeNodeId)
        backend.push(101, "all_complete", """{"continuation_node_id":null}""")
        wait("all audio in") { !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        assertEquals(State.DONE, turn.state)
        assertEquals("heard to its end", 101, turn.textModeNodeId)
    }

    @Test
    fun textModeInAThreadOpensItBeforeTheFirstReply() = test {
        // Voice from a thread's page (`?parent=50`).
        VoiceRouteParameters(50, null).applyOnce(turn)
        assertEquals("nothing recorded yet: the thread the screen opened on", 50, turn.textModeNodeId)
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertEquals("while recording", 50, turn.textModeNodeId)
        turn.stop()
        wait("attached") { backend.streams[101] != null }
        assertEquals("the reply being written", 101, turn.textModeNodeId)
    }

    @Test
    fun textModeInALaterTurnOpensThatTurnsReply() = test {
        turn.startNewConversation(null)
        runToDone()
        assertEquals(101, turn.textModeNodeId)
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        backend.statuses = mutableListOf(status("completed", llm = 103, user = 102))
        backend.llmStatuses[103] = listOf(llm(103, "processing", tts = "processing", streaming = true))
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        assertEquals("the new message is not saved yet: the last reply", 101, turn.textModeNodeId)
        turn.stop()
        wait("attached 103") { backend.streams[103] != null }
        assertEquals("this turn's reply, not the last one", 103, turn.textModeNodeId)
    }

    @Test
    fun textModeOnAResumedReplyOpensIt() = test {
        // `/voice?resume=300&parent=9`: a reply still being written when Voice opened.
        backend.llmStatuses[300] = listOf(llm(300, "processing", tts = "processing", streaming = true))
        open(VoiceRouteParameters(9, 300))
        wait("attached") { backend.streams[300] != null }
        assertEquals(300, turn.textModeNodeId)
    }

    @Test
    fun textModeWithNothingSavedYetIsAFreshTextMode() = test {
        turn.startNewConversation(null)
        assertNull(turn.textModeNodeId)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertNull("the recording is not a message yet", turn.textModeNodeId)
    }

    // Review of PR 931: a failed reply stayed named, and Record did not clear it,
    // so Text Mode opened the failed reply during the next turn.
    @Test
    fun aFailedReplyIsNeverWhatTextModeOpensAlsoAfterRecord() = test {
        turn.startNewConversation(null)
        runToDone()
        assertEquals(101, turn.textModeNodeId)
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        backend.statuses = mutableListOf(status("completed", llm = 103, user = 102))
        backend.llmStatuses[103] = listOf(llm(103, "failed", tts = null, error = "boom"))
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("failed") { turn.state == State.IDLE }
        assertEquals(listOf("boom"), notices.toasts)
        assertEquals("the last finished reply, not the failed one", 101, turn.textModeNodeId)

        // Record again, then Text Mode while recording and once the next reply is named.
        backend.startResult = Result.success(StreamingInitResponse("sid-3", 9, null))
        backend.statuses = mutableListOf(status("completed", llm = 105, user = 104))
        backend.llmStatuses[105] = listOf(llm(105, "processing", tts = "processing", streaming = true))
        turn.start()
        wait("recording again") { turn.state == State.RECORDING }
        assertEquals("while recording after the failure", 101, turn.textModeNodeId)
        turn.stop()
        wait("attached 105") { backend.streams[105] != null }
        assertEquals("the next reply once it is named", 105, turn.textModeNodeId)
    }

    @Test
    fun aFailedFirstReplyLeavesAFreshTextModeAlsoAfterRecord() = test {
        turn.startNewConversation(null)
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100))
        backend.llmStatuses[101] = listOf(llm(101, "failed", tts = null, error = "boom"))
        recordAndStop()
        wait("failed") { turn.state == State.IDLE }
        assertNull("no finished reply and no thread: a fresh Text mode", turn.textModeNodeId)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertNull(turn.textModeNodeId)
    }

    // Device test: after a cancel, the lock screen offered the previous reply and played it.
    @Test
    fun cancelUnloadsThePreviousReply() = test {
        runToDone()
        assertFalse(audio.fakeQueue.urls.isEmpty())
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("thinking") { turn.state == State.AWAITING_AUDIO }
        turn.cancelProcessing()
        assertTrue("nothing left to replay", audio.fakeQueue.urls.isEmpty())
    }

    @Test
    fun routeParentIsAppliedOncePerScreen() = test {
        val route = VoiceRouteParameters(7, null)
        route.applyOnce(turn)
        assertEquals(7, turn.threadParentId)
        runToDone()
        assertEquals(101, turn.threadParentId)
        // Turn 2 is cancelled, then the screen appears again (tab switch).
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("thinking") { turn.state == State.AWAITING_AUDIO }
        turn.cancelProcessing()
        assertEquals(State.IDLE, turn.state)
        route.applyOnce(turn)
        assertEquals("turn 3 still replies under turn 1's reply", 101, turn.threadParentId)
    }

    @Test
    fun routeResumeIsNotReplayedOnReturn() = test {
        backend.llmStatuses[300] = listOf(llm(300, "processing", tts = "processing"))
        val route = VoiceRouteParameters(9, 300)
        open(route)
        wait("attached") { backend.streams[300] != null }
        assertEquals(9, turn.threadParentId)
        turn.cancelProcessing()
        val requests = backend.streamRequests.size
        open(route)
        delay(50)
        assertEquals("no cue, no replay of reply 300", State.IDLE, turn.state)
        assertEquals(requests, backend.streamRequests.size)
        assertFalse(audio.cueOn)
    }

    // MARK: Endings

    @Test
    fun emptyTranscriptReturnsToReady() = test {
        backend.statuses = mutableListOf(status("completed", content = " "))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertFalse(audio.cueOn)
        assertTrue(notices.toasts.isEmpty())
    }

    @Test
    fun serverWarningIsToasted() = test {
        backend.statuses = mutableListOf(status("completed", warning = "Monthly limit reached"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf("Monthly limit reached"), notices.toasts)
    }

    @Test
    fun spendCapOnInitNeverOpensTheMic() = test {
        backend.startResult = Result.failure(ApiError.SpendCapReached("capped"))
        turn.start()
        wait("idle") { turn.state == State.IDLE }
        assertTrue(recorder.calls.isEmpty())
        assertEquals(1, notices.capped)
        assertTrue(notices.toasts.first().startsWith("You've reached your monthly limit on AI use"))
    }

    // AI usage `none` (server code ai_usage_none): the screen explains, nothing records.

    private fun aiUsageNone(scope: String?): ApiError {
        var body = """{"error":"Voice mode needs AI to listen and reply.","code":"ai_usage_none""""
        if (scope != null) body += ""","scope":"$scope""""
        return apiError(403, "$body}")
    }

    @Test
    fun aiUsageNoneOnInitNeverOpensTheMic() = test {
        backend.startResult = Result.failure(aiUsageNone("thread"))
        turn.start()
        wait("idle") { turn.state == State.IDLE }
        assertTrue("the mic never opens", recorder.calls.isEmpty())
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), turn.aiBlock)
        assertTrue("the screen explains instead of a toast", notices.toasts.isEmpty())
        assertFalse(turn.hasError)
        assertEquals(Phase.READY, turn.phase)
        assertFalse("no draft was created", backend.log.contains("discard"))
    }

    @Test
    fun aiUsageNoneWithoutScopeFallsBackByThread() = test {
        val fresh = controller(null)
        fresh.aiUsage = { "none" }
        backend.startResult = Result.failure(aiUsageNone(null))
        fresh.start()
        wait("idle") { fresh.state == State.IDLE && fresh.aiBlock != null }
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT), fresh.aiBlock)
        assertEquals("init parent=nil ai=none", backend.log.first())

        backend.startResult = Result.failure(aiUsageNone(null))
        turn.start()
        wait("idle") { turn.state == State.IDLE && turn.aiBlock != null }
        assertEquals("a turn under a parent is a thread", VoiceAIBlock(VoiceAIBlock.Scope.THREAD), turn.aiBlock)
    }

    @Test
    fun aiBlockClearsForAFreshCheckAndOnTearDown() = test {
        backend.startResult = Result.failure(aiUsageNone("account"))
        turn.start()
        wait("blocked") { turn.aiBlock != null }
        turn.clearAIBlock()
        assertNull(turn.aiBlock)

        turn.start()
        wait("blocked again") { turn.aiBlock != null }
        turn.tearDown()
        assertNull(turn.aiBlock)

        // Allowed again (the setting changed): the next start records.
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertNull(turn.aiBlock)
    }

    @Test
    fun legacyReplyRefusedForAIUsageNoneBlocksQuietly() = test {
        backend.statuses = mutableListOf(status("completed"))
        backend.legacyError = aiUsageNone("thread")
        recordAndStop()
        wait("idle") { turn.state == State.IDLE && turn.aiBlock != null }
        assertTrue(backend.log.contains("legacy"))
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), turn.aiBlock)
        assertTrue(notices.toasts.isEmpty())
        assertFalse(audio.cueOn)
        assertEquals("a blocked state with its own screen, not a failure", 0, errorSounds)
    }

    @Test
    fun recordingSavedWithoutAReplyIsToasted() = test {
        // Finalize of a Voice draft whose reply is not allowed (the setting changed
        // mid-recording): the entry is saved, no reply node, the server's warning.
        val warning = "Your recording is saved. Loore didn't reply because AI usage is set to None."
        backend.statuses = mutableListOf(status("completed", warning = warning))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf(warning), notices.toasts)
        assertFalse(backend.log.contains("legacy"))
        assertNull(turn.aiBlock)
    }

    // MARK: A thread too long for another reply (#648)

    private fun threadTooLong(status: Int = 409, extra: String = ""): ApiError =
        apiError(status, """{"error":"This thread is too long for another AI reply.","code":"thread_too_long"$extra}""")

    @Test
    fun threadTooLongOnInitIsSaidAloudAndBlocks() = test {
        backend.startResult = Result.failure(threadTooLong())
        turn.start()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(ThreadLength.SPOKEN_TEXT), spoken)
        assertTrue("the mic never opens", recorder.calls.isEmpty())
        assertEquals(State.IDLE, turn.state)
        assertEquals(VoiceAIBlock.threadTooLong("This thread is too long for another AI reply."), turn.aiBlock)
        assertEquals(true, turn.aiBlock?.isThreadTooLong)
        assertEquals(Phase.READY, turn.phase)
        assertTrue("the screen explains", notices.toasts.isEmpty())
        assertFalse("not a failure: no red dot", turn.hasError)
        assertEquals(0, errorSounds)
        assertFalse("no draft was created", backend.log.contains("discard"))
        // Said first, then the audio is released.
        wait("deactivated") { audio.events.last() == "deactivate" }
        val said = audio.events.indexOf("speak: ${ThreadLength.SPOKEN_TEXT}")
        assertTrue(audio.events.lastIndexOf("deactivate") > said)
    }

    @Test
    fun aRecordingThatReachedTheLimitIsKeptToastedAndSaidAloud() = test {
        val warning = "Your recording is saved. Loore didn't reply because this thread is too long for another AI reply. " +
            "Start a new thread to keep talking."
        backend.statuses = mutableListOf(status("completed", warning = warning, warningCode = "thread_too_long"))
        recordAndStop()
        wait("said") { spoken.isNotEmpty() }
        assertEquals("the server's warning, as today", listOf(warning), notices.toasts)
        assertEquals(listOf(ThreadLength.SPOKEN_TEXT), spoken)
        assertEquals(true, turn.aiBlock?.isThreadTooLong)
        assertEquals(State.IDLE, turn.state)
        assertFalse(audio.cueOn)
        assertEquals("no error sound", 0, errorSounds)
        assertFalse(backend.log.contains("legacy"))
    }

    @Test
    fun aSkipThatNamesNoRefusalStaysQuiet() = test {
        // A warning without a refusal's code (nothing heard, #513) stays a toast.
        val warning = "Loore didn't hear any words in this recording. It's saved with its audio, without a reply."
        backend.statuses = mutableListOf(status("completed", warning = warning))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        delay(50)
        assertEquals(listOf(warning), notices.toasts)
        assertTrue(spoken.isEmpty())
        assertNull(turn.aiBlock)
    }

    @Test
    fun aReplyTheServerRefusedIsSaidAloudInsteadOfTheErrorSound() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llm(101, "failed", tts = null, error = "This thread is too long for another AI reply.", errorCode = "thread_too_long"),
        )
        recordAndStop()
        wait("said") { spoken.isNotEmpty() }
        assertEquals(listOf(ThreadLength.SPOKEN_TEXT), spoken)
        assertEquals(0, errorSounds)
        assertEquals(true, turn.aiBlock?.isThreadTooLong)
        assertEquals("This thread is too long for another AI reply.", turn.aiBlock?.body)
        assertEquals(State.IDLE, turn.state)
        assertFalse(turn.hasError)
        assertFalse(audio.cueOn)

        // Any other failure keeps the error sound.
        val other = controller(50)
        other.timings = turn.timings
        backend.statuses = mutableListOf(status("completed", llm = 102))
        backend.llmStatuses[102] = listOf(llm(102, "failed", tts = null, error = "Response generation failed"))
        other.start()
        wait("recording") { other.state == State.RECORDING }
        other.stop()
        wait("sounded") { errorSounds == 1 }
        assertEquals(1, spoken.size)
        assertNull(other.aiBlock)
    }

    @Test
    fun legacyReplyRefusedForLengthSavesTheEntryAndIsSaidAloud() = test {
        backend.statuses = mutableListOf(status("completed"))
        backend.legacyError = threadTooLong(extra = ""","user_node_id":88""")
        recordAndStop()
        wait("said") { spoken.isNotEmpty() }
        assertTrue(backend.log.contains("legacy"))
        assertEquals(true, turn.aiBlock?.isThreadTooLong)
        assertTrue(turn.hasRecordedMessage)
        assertEquals(0, errorSounds)
    }

    @Test
    fun theBlockClearsForANewThreadAndTheLockScreenSaysItAgain() = test {
        backend.startResult = Result.failure(threadTooLong())
        turn.start()
        wait("blocked") { turn.aiBlock != null && spoken.size == 1 }
        turn.announceBlock()
        assertEquals(2, spoken.size)

        turn.clearAIBlock()
        turn.startNewConversation(null)
        assertNull(turn.aiBlock)
        assertNull(turn.threadParentId)
        turn.announceBlock() // nothing to say any more
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertEquals("init parent=nil ai=chat", backend.log.last())
        assertEquals(2, spoken.size)
    }

    // Review of #650: sentences, recordings and the audio.

    @Test
    fun aSecondRefusalsSentenceKeepsTheSessionUntilItIsSaid() = test {
        // Review 7: the first sentence's end (cut short by the second) must not
        // release the audio while the second is being said.
        audio.holdSpeech = true
        backend.startResult = Result.failure(threadTooLong())
        turn.start()
        wait("first said") { spoken.size == 1 && audio.isSpeaking }
        val lockScreen = launch { turn.announceBlock() }
        wait("second said") { spoken.size == 2 && audio.isSpeaking }
        delay(100)
        assertFalse("the audio stays while the second sentence is said", events("speak: ${ThreadLength.SPOKEN_TEXT}").contains("deactivate"))

        audio.finishSpeech()
        lockScreen.join()
        assertEquals("then it ends, once", listOf("deactivate"), events("speak: ${ThreadLength.SPOKEN_TEXT}"))
    }

    @Test
    fun aNewRecordingStopsTheSentenceFirst() = test {
        // Review 8: the sentence is never recorded into the new entry.
        audio.holdSpeech = true
        backend.startResult = Result.failure(threadTooLong())
        turn.start()
        wait("said") { audio.isSpeaking }

        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.clearAIBlock()
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertFalse(audio.isSpeaking)
        val stop = audio.events.lastIndexOf("speak.stop")
        val record = audio.events.lastIndexOf("activate.record")
        assertTrue("stopped before the audio turns to recording", stop in 0 until record)
        delay(100)
        assertFalse("the stopped sentence leaves the recording's audio alone", events("activate.record").contains("deactivate"))
        assertEquals(State.RECORDING, turn.state)
    }

    @Test
    fun theLockScreenWaitsUntilTheSentenceIsSaid() = test {
        // Review 10: the action returns only after the sentence, so the app is not
        // stopped mid-sentence; a refused start is waited for the same way.
        audio.holdSpeech = true
        backend.startResult = Result.failure(threadTooLong())
        turn.start()
        wait("said") { audio.isSpeaking }
        var refusedDone = false
        val refused = launch {
            turn.untilSpoken()
            refusedDone = true
        }
        delay(100)
        assertFalse("still being said", refusedDone)
        audio.finishSpeech()
        refused.join()
        assertTrue(refusedDone)

        var announced = false
        val press = launch {
            turn.announceBlock()
            announced = true
        }
        wait("said again") { spoken.size == 2 && audio.isSpeaking }
        delay(100)
        assertFalse("the press waits for the sentence", announced)
        audio.finishSpeech()
        press.join()
        assertTrue(announced)
        turn.untilSpoken() // nothing being said: returns at once
    }

    @Test
    fun aPressDuringTheReplyAtTheLimitStopsItAndSaysWhy() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"completed","tts_task_status":"processing","content":"The ice moves.","warnings":[],"thread_length":"limit"}"""),
        )
        recordAndStop()
        wait("limit known") { turn.aiBlock?.isThreadTooLong == true }
        assertTrue("known, not refused: nothing said yet", spoken.isEmpty())
        assertEquals(Phase.PROCESSING, turn.phase)
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}""")
        wait("playing") { turn.phase == Phase.PLAYBACK }

        turn.announceBlock()
        assertEquals(listOf(ThreadLength.SPOKEN_TEXT), spoken)
        assertEquals("the reply stopped, as Continue stops it", State.IDLE, turn.state)
        assertTrue(audio.fakeQueue.urls.isEmpty())
    }

    // MARK: The thread's length after a reply (#648, review 11)

    @Test
    fun aReplyIntoTheNoticeRangeShowsTheLine() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"completed","tts_task_status":"processing","content":"Hello.","warnings":[],"thread_length":"notice"}"""),
        )
        assertFalse(turn.lengthNotice)
        recordAndStop()
        wait("notice") { turn.lengthNotice }
        assertNull("not the limit", turn.aiBlock)
        assertTrue(spoken.isEmpty())

        // A new conversation starts without it.
        turn.tearDown()
        assertFalse(turn.lengthNotice)
    }

    @Test
    fun aReplyAtTheLimitShowsTheBlockNotAnEmptyLine() = test {
        turn.noteThreadLength(ThreadLength.NOTICE)
        assertTrue(turn.lengthNotice)
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llmStatus("""{"node_id":101,"status":"completed","tts_task_status":"processing","content":"Hello.","warnings":[],"thread_length":"limit"}"""),
        )
        recordAndStop()
        wait("limit") { turn.aiBlock != null }
        assertEquals(VoiceAIBlock.threadTooLong(), turn.aiBlock)
        assertEquals(ThreadLength.LIMIT_TEXT, turn.aiBlock?.body)
        assertFalse("the block replaces the line", turn.lengthNotice)
        assertTrue("shown, not said: nothing was refused yet", spoken.isEmpty())
    }

    @Test
    fun aReplyUnderTheNoticeClearsTheLineAndRecordingIgnoresIt() = test {
        turn.noteThreadLength(ThreadLength.NOTICE)
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = "processing", content = "Hello."))
        recordAndStop()
        wait("completed") { turn.lastReplyNodeId == 101 }
        assertFalse("an answer without thread_length (an older server too): no line", turn.lengthNotice)

        val other = controller(50)
        other.start()
        wait("recording") { other.state == State.RECORDING }
        other.noteThreadLength(ThreadLength.LIMIT)
        assertNull("not while a recording runs", other.aiBlock)
    }

    // MARK: Leaving the screen (a session left before its first chunk stayed in
    // 'recording' and came back in Text mode)

    // #753: even after the leave's flush no audio reached a chunk.
    @Test
    fun leavingBeforeAnyAudioDiscardsTheSession() = test {
        recorder.hasProducedChunks = false
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.tearDown()
        wait("discard") { backend.log.contains("discard") }
        assertEquals(listOf("sid-1"), backend.discarded)
        assertEquals(listOf("sid-1"), recorder.forgotten)
        assertEquals(emptyList<String>(), recorder.letGone)
    }

    // #753: leaving mid-recording queues the unfinished piece (the recorder's
    // leave, not cancel) and, once the server has every chunk, releases the
    // session so the next Voice screen offers it at once.
    @Test
    fun leavingMidRecordingKeepsEverythingAndReleasesTheSession() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.tearDown()
        assertEquals("leave", recorder.calls.first { it == "leave" || it == "cancel" })
        assertEquals(State.IDLE, turn.state)
        wait("let go") { recorder.letGone == listOf("sid-1") }
        assertFalse(backend.log.contains("discard"))
        assertFalse("left, not finished", backend.log.any { it.startsWith("finalize") })
    }

    @Test
    fun leavingWhilePausedKeepsEverythingToo() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.pauseRecording()
        turn.tearDown()
        wait("let go") { recorder.letGone == listOf("sid-1") }
        assertTrue(recorder.calls.contains("leave"))
    }

    // #753: pieces still on the phone (offline) stay queued; the session is released once they are sent.
    @Test
    fun leavingWithPiecesStillOnThePhoneKeepsThem() = test {
        recorder.leaveResult = RecordingLeft.Pending("sid-1")
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.tearDown()
        wait("let go") { recorder.letGone == listOf("sid-1") }
        assertEquals(emptyList<String>(), backend.discarded)
        assertEquals("its queued pieces stay", emptyList<String>(), recorder.forgotten)
    }

    // #753 with #388: a continue still waiting for its claim sends nothing,
    // releases nothing and discards nothing (the session has audio).
    @Test
    fun leavingAContinueWaitingForItsClaimSendsNothing() = test {
        backend.claimDelay = 0.3
        val draft = draft("""{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}""")
        turn.resumeInterrupted(draft)
        wait("claiming") { backend.claimed == listOf("old") }
        assertEquals(State.STARTING, turn.state)
        turn.tearDown()
        delay(400)
        assertTrue(recorder.calls.contains("leave"))
        assertFalse("the held chunks never go", recorder.calls.any { it.startsWith("release from") })
        assertEquals(emptyList<String>(), backend.discarded)
        assertEquals(emptyList<String>(), recorder.forgotten)
    }

    @Test
    fun leavingWhileTheSessionIsCreatedDiscardsIt() = test {
        backend.startDelay = 0.2
        turn.start()
        wait("starting") { turn.state == State.STARTING }
        // Android: a job cancelled before it ran never runs, so the leave must
        // come once the request is on its way (the iPhone's task runs anyway).
        wait("init sent") { backend.log.any { it.startsWith("init") } }
        turn.tearDown()
        wait("discard") { backend.log.contains("discard") }
        assertFalse(recorder.calls.any { it.startsWith("start ") })
    }

    // Android: left before the start's job ran, nothing was asked of the server.
    @Test
    fun leavingRightAfterTheTapAsksForNoSession() = test {
        turn.start()
        assertEquals(State.STARTING, turn.state)
        turn.tearDown()
        delay(500)
        assertFalse(backend.log.any { it.startsWith("init") })
        assertTrue(recorder.calls.none { it.startsWith("start ") })
        assertEquals(State.IDLE, turn.state)
    }

    // Review of #428: in `STARTING`, the last turn's session id is still set.
    @Test
    fun leavingWhileTheNextRecordingStartsKeepsTheLastTurnsSession() = test {
        recorder.outcome = UploadOutcome(produced = 4, stored = 3, failed = listOf(2))
        recordAndStop()
        wait("turn 1 ended") { turn.state == State.IDLE || turn.state == State.DONE }
        recorder.hasProducedChunks = false // the real recorder after stop
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        backend.startDelay = 0.2
        turn.start()
        wait("starting") { turn.state == State.STARTING }
        wait("init sent") { backend.log.count { it.startsWith("init") } == 2 }
        turn.tearDown()
        wait("sid-2 discarded") { backend.discarded == listOf("sid-2") }
        delay(100)
        assertEquals("the kept session sid-1 must survive", listOf("sid-2"), backend.discarded)
        assertFalse(recorder.calls.contains("forget"))
    }

    @Test
    fun microphoneFailureDiscardsTheDraft() = test {
        recorder.startError = IllegalStateException("mic")
        turn.start()
        wait("idle") { turn.state == State.IDLE }
        assertTrue(backend.log.contains("discard"))
        assertTrue(turn.hasError)
    }

    @Test
    fun replyFailureToastsTheServerMessage() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "failed", error = "Please break the request into smaller steps"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf("Please break the request into smaller steps"), notices.toasts)
        assertFalse(audio.cueOn)
        assertEquals(1, errorSounds)
    }

    @Test
    fun fatalUploadEndsTheTurn() = test {
        recorder.outcome = UploadOutcome(produced = 1, stored = 0, failed = listOf(0), fatalMessage = "Your audio recording could not be processed.")
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf("Your audio recording could not be processed."), notices.toasts)
        assertTrue(audio.events.contains("sound.error"))
        assertFalse(backend.log.any { it.startsWith("finalize") })
    }

    // B1: a chunk the server does not have is never left out of a finalize.
    @Test
    fun missingChunksKeepTheRecordingInsteadOfFinalizing() = test {
        recorder.outcome = UploadOutcome(produced = 4, stored = 3, failed = listOf(2))
        backend.statuses = mutableListOf(status("completed", content = ""))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertFalse(backend.log.any { it.startsWith("finalize") })
        assertFalse(backend.log.contains("discard"))
        assertFalse("the queued chunks stay on the phone", recorder.calls.contains("forget"))
        assertEquals("sent when that works again, then offered", listOf("sid-1"), recorder.letGone)
        assertEquals(listOf(VoiceTurnController.MISSING_CHUNKS_MESSAGE), notices.toasts)
        assertFalse(audio.cueOn)
    }

    // #755: the server refused the recording's audio (the usage limit, too many
    // open recordings). The turn stops at once and says why in the server's
    // words, on the screen until dismissed and as a notification; never as a
    // missing connection. Nothing is finalized: the audio stays on the phone.
    @Test
    fun aRefusedRecordingStopsAtOnceInTheServersWords() = test {
        val words = "You have several recordings that are not finished. Save, finish or discard one of them, then start a new one."
        recorder.outcome = UploadOutcome(produced = 2, stored = 0, failed = listOf(0, 1), refusal = words)
        turn.start()
        wait("recording") { turn.state == State.RECORDING }

        recorder.onRefused?.invoke()

        assertEquals(State.STOPPING, turn.state)
        wait("ended") { turn.state == State.IDLE }
        assertTrue(recorder.calls.contains("stop"))
        assertFalse(backend.log.toString(), backend.log.any { it.startsWith("finalize") })
        assertEquals(listOf(words), notices.lasting)
        assertEquals("nothing about the connection", emptyList<String>(), notices.toasts)
        assertEquals(listOf(LocalNotice.RECORDING_STOPPED), notices.notified)
        assertEquals(listOf<String?>(words), notices.notifiedBodies)
        assertEquals(1, errorSounds)
        assertTrue(turn.hasError)
        assertEquals(listOf("sid-1"), recorder.letGone)
    }

    // A.247: another device went on with the recording, or it was ended there. Recording stops here at once and says
    // so, also to whoever has the phone in a pocket; what is not sent yet is sent, and nothing is finalized.
    @Test
    fun aRecordingContinuedElsewhereStopsAndSaysSo() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }

        recorder.onElsewhere?.invoke(RecordingDevice.TAKEN_OVER_MESSAGE)

        assertEquals(State.IDLE, turn.state)
        assertTrue("left with its last piece, not cancelled", recorder.calls.contains("leave") && !recorder.calls.contains("cancel"))
        wait("let go") { recorder.letGone == listOf("sid-1") }
        assertEquals(listOf(RecordingDevice.TAKEN_OVER_MESSAGE), notices.lasting)
        assertEquals(listOf(LocalNotice.RECORDING_STOPPED), notices.notified)
        assertEquals(listOf<String?>(RecordingDevice.TAKEN_OVER_MESSAGE), notices.notifiedBodies)
        assertEquals(1, errorSounds)
        assertFalse(backend.log.contains("discard") || backend.log.any { it.startsWith("finalize") })
        // The next recording is a new one.
        turn.start()
        wait("recording again") { turn.state == State.RECORDING }
    }

    // The same, learned only while Stop sent the last pieces.
    @Test
    fun aRecordingThatTurnsOutToBeElsewhereAtStopIsNotFinalized() = test {
        recorder.outcome = UploadOutcome(produced = 2, stored = 2, failed = emptyList(), elsewhere = RecordingDevice.ENDED_MESSAGE)
        recordAndStop()
        wait("ended") { turn.state == State.IDLE }
        assertEquals(listOf(RecordingDevice.ENDED_MESSAGE), notices.lasting)
        assertFalse(backend.log.any { it.startsWith("finalize") })
        assertEquals(listOf("sid-1"), recorder.letGone)
    }

    // The server took no more of the recording (past what one recording may
    // hold, four hours): the turn stops at once, says it in the server's words,
    // and is finalized with the chunks the server holds, never with the ones it
    // refused, and without the "no connection?" text.
    @Test
    fun reachingTheRecordingsLimitStopsAndFinalizesWhatTheServerHolds() = test {
        val words = "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved."
        recorder.outcome = UploadOutcome(produced = 962, stored = 960, failed = emptyList(), beyond = 2)
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        turn.start()
        wait("recording") { turn.state == State.RECORDING }

        recorder.onLimit?.invoke(words)

        assertEquals(State.STOPPING, turn.state)
        wait("finalized") { backend.log.any { it.startsWith("finalize") } }
        assertTrue(recorder.calls.contains("stop"))
        assertTrue(backend.log.toString(), backend.log.any { it.startsWith("finalize total=960") })
        wait("thinking") { turn.state == State.AWAITING_AUDIO }
        // #736: the words stay until dismissed (no ten-second toast), with the
        // error sound and a notification in the same words.
        assertEquals(listOf(words), notices.lasting)
        assertEquals("no toast that goes by itself", emptyList<String>(), notices.toasts)
        assertEquals(1, errorSounds)
        assertEquals(listOf(LocalNotice.RECORDING_STOPPED), notices.notified)
        assertEquals(listOf<String?>(words), notices.notifiedBodies)
        assertFalse(turn.hasError)
    }

    // #736: the message does not stop the turn. The reply after the stop plays
    // to its end, through the app's time in the background, and nothing in the
    // turn takes the message away.
    @Test
    fun theStopMessageStaysThroughTheReplyAndTheBackground() = test {
        val words = ChunkUploader.LONGEST_RECORDING_MESSAGE
        recorder.outcome = UploadOutcome(produced = 961, stored = 960, failed = emptyList(), beyond = 1)
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(
            llm(101, "processing", tts = "processing", streaming = true),
            llm(101, "completed", tts = "processing", streaming = true, content = "A reply"),
        )
        turn.start()
        wait("recording") { turn.state == State.RECORDING }

        recorder.onLimit?.invoke(words)
        turn.appDidEnterBackground()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/r0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        turn.appDidBecomeActive()
        backend.push(101, "all_complete", """{"tts_url":"/media/tts.mp3","continuation_node_id":null,"preview":"A reply"}""")
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        turn.queueFinished()

        assertEquals(State.DONE, turn.state)
        assertEquals(listOf("/media/r0.mp3"), audio.fakeQueue.urls)
        assertEquals("said once, and nothing took it away", listOf(words), notices.lasting)
        assertEquals("the sound for the stop only: the reply did not fail", 1, errorSounds)
        assertEquals(listOf(LocalNotice.RECORDING_STOPPED), notices.notified)
        assertFalse(turn.hasError)
    }

    // Found at Stop (the last chunk was the one refused): said the same way, and
    // the turn stops once.
    @Test
    fun theLimitFoundAtStopIsSaidTheSameWay() = test {
        val words = ChunkUploader.LONGEST_RECORDING_MESSAGE
        recorder.outcome = UploadOutcome(produced = 961, stored = 960, failed = emptyList(), beyond = 1)
        recorder.stopDelay = 0.2
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        assertEquals(State.STOPPING, turn.state)

        recorder.onLimit?.invoke(words)

        wait("finalized") { backend.log.any { it.startsWith("finalize total=960") } }
        assertEquals(1, recorder.calls.count { it == "stop" })
        assertEquals(listOf(words), notices.lasting)
        assertEquals(1, errorSounds)
        assertEquals(listOf(LocalNotice.RECORDING_STOPPED), notices.notified)
        assertEquals(listOf<String?>(words), notices.notifiedBodies)
    }

    // #736: Voice does not read the transcription stream, so it says the
    // two-hour message itself once its recording holds two hours of audio. Once
    // per recording, with the chime and a notification (A.249); the recording
    // goes on; not a failure, so no error sound.
    @Test
    fun pastTwoHoursOfAudioVoiceSaysTheRestIsNotTurnedIntoText() = test {
        assertEquals(2.0 * 60 * 60, VoiceTurnController.Timings().untranscribed, 0.0)
        assertEquals(2.0 * 60 * 60, RecordingLimits.TRANSCRIBED_SECONDS, 0.0)
        turn.timings.untranscribed = 10.0
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        delay(50)
        assertEquals("3 s of audio: not yet", emptyList<String>(), notices.lasting)

        recorder.elapsed = 10.0
        wait("said") { notices.lasting.isNotEmpty() }
        delay(50)

        assertEquals("once", listOf(RecordingLimits.TOO_LONG_MESSAGE), notices.lasting)
        assertEquals("the words dictation and the web say", RecordingLimits.TOO_LONG_MESSAGE, RecordingLimits.untranscribedMessage(RecordingLimits.TOO_LONG_CODE))
        assertEquals(State.RECORDING, turn.state)
        assertEquals(0, errorSounds)
        assertEquals("one chime", 1, audio.events.count { it == "sound.59" })
        assertEquals(listOf(LocalNotice.TEXT_ENDED), notices.notified)
        assertEquals(RecordingLimits.TOO_LONG_MESSAGE, "${LocalNotice.TEXT_ENDED.title}. ${LocalNotice.TEXT_ENDED.body}")
        assertEquals(emptyList<String>(), notices.toasts)
    }

    // A recording continued past two hours (its earlier chunks count) says it
    // at once, and only it: not the 59-minute warning too (A.249).
    @Test
    fun aContinuedRecordingPastTwoHoursSaysItAtOnce() = test {
        turn.timings.untranscribed = 60.0
        turn.timings.longRecording = 30.0
        val draft = draft("""{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":9,"recorded_seconds":60,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}""")
        turn.resumeInterrupted(draft) // a minute in nine short chunks, then 3 s here
        wait("said") { notices.lasting == listOf(RecordingLimits.TOO_LONG_MESSAGE) }
        delay(50)
        assertEquals("the length the server measured, not 15 s a chunk", 63.0, turn.elapsed, 0.0)
        assertEquals(1, audio.events.count { it == "sound.59" })
        assertEquals(emptyList<String>(), notices.toasts)
        assertEquals(listOf(LocalNotice.TEXT_ENDED), notices.notified)
    }

    // Each recording of the conversation says it when it gets there.
    @Test
    fun theTwoHourMessageIsSaidPerRecording() = test {
        turn.timings.untranscribed = 3.0
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "completed", content = "Short."))
        turn.start()
        wait("said") { notices.lasting.size == 1 }
        turn.stop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/b0.mp3","duration":2}""")
        backend.push(101, "all_complete", """{"continuation_node_id":null}""")
        wait("not generating") { turn.state == State.PLAYING && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()

        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        turn.continueConversation()
        wait("said again") { notices.lasting.size == 2 }
        assertEquals(listOf(RecordingLimits.TOO_LONG_MESSAGE, RecordingLimits.TOO_LONG_MESSAGE), notices.lasting)
    }

    @Test
    fun retriedFinalizeAnsweringNotRecordingCountsAsSuccess() = test {
        backend.finalizeError = ApiError.Server(400, ServerErrorBody(error = "Streaming session is not in recording state"))
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("awaiting audio") { turn.state == State.AWAITING_AUDIO }
    }

    @Test
    fun cancelWhileThinkingIgnoresLateEvents() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        turn.cancelProcessing()
        assertEquals(State.IDLE, turn.state)
        assertFalse(audio.cueOn)
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/late.mp3","duration":2}""")
        delay(50)
        assertTrue(audio.fakeQueue.urls.isEmpty())
        assertEquals(State.IDLE, turn.state)
    }

    // MARK: A reply's audio fails (Peter, 2026-10-13): the error sound says so
    // to someone who is not looking at the screen.

    private fun ttsStatus(s: String) =
        TTSStatus.from(org.loore.core.json.LooreJson.parseObject("""{"node_id":101,"status":"$s","progress":0}"""))

    private fun failTTS(nodeId: Int = 101) {
        backend.push(nodeId, "error", """{"message":"TTS generation failed"}""")
    }

    /** Reply 101 is speaking (one chunk queued and playing) while it is written. */
    private suspend fun playFirstChunk() {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing", streaming = true))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/h0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        turn.queueStartedPlaying()
    }

    private fun deactivatedAfterTheSound(): Boolean {
        val sound = audio.events.indexOf("sound.error")
        val off = audio.events.lastIndexOf("deactivate")
        return sound >= 0 && off > sound
    }

    @Test
    fun ttsFailureBeforeAnyAudioSoundsAtOnce() = test {
        turn.timings.errorDot = 5.0
        turn.timings.errorSound = 0.3
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing"))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        failTTS()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(1, errorSounds)
        assertTrue("the red dot as before", turn.hasError)
        assertFalse(audio.cueOn)
        assertEquals("the audio stays while the sound plays", "sound.error", audio.events.last())
        wait("deactivated after the sound") { deactivatedAfterTheSound() }
    }

    @Test
    fun refusedTTSRequestSoundsAtOnce() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "completed", tts = null, content = "Done."))
        backend.ttsTriggerError[101] = ApiError.Server(500, null)
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertTrue(backend.log.contains("tts 101"))
        delay(100)
        assertEquals(1, errorSounds)
    }

    @Test
    fun ttsFailureAfterSomeAudioSoundsOnceThatAudioHasPlayed() = test {
        turn.timings.errorDot = 5.0
        playFirstChunk()
        failTTS()
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        assertEquals("not over the reply's voice", 0, errorSounds)
        assertTrue("the red dot as before", turn.hasError)
        assertEquals(State.PLAYING, turn.state)
        turn.queueFinished()
        assertEquals(1, errorSounds)
        assertEquals(State.DONE, turn.state)
        wait("deactivated after the sound") { deactivatedAfterTheSound() }
    }

    @Test
    fun ttsFailureAfterTheQueueRanOutSoundsAtOnce() = test {
        val controller = turn
        audio.fakeQueue.onFinished = { controller.queueFinished() }
        playFirstChunk()
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        failTTS()
        wait("sounded") { errorSounds == 1 }
        assertEquals(State.DONE, turn.state)
        assertFalse(audio.cueOn)
    }

    @Test
    fun ttsFailureSeenTwiceSoundsOnce() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing", tts = "processing"))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        // A REST check (the app came back to the foreground) is still waiting for
        // its answer when the stream reports the failure.
        backend.ttsStatuses[101] = ttsStatus("failed")
        backend.ttsStatusDelay = 0.1
        backend.ttsStatusCalls = 0
        turn.appDidBecomeActive()
        wait("a REST check in flight") { backend.ttsStatusCalls > 0 }
        failTTS()
        wait("idle") { turn.state == State.IDLE }
        wait("the REST check answered: failed") { backend.ttsStatusAnswers > 0 }
        delay(50)
        assertEquals(1, errorSounds)
    }

    @Test
    fun cancellingDropsAPendingErrorSound() = test {
        playFirstChunk()
        failTTS()
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        turn.cancelProcessing()
        turn.queueFinished()
        delay(50)
        assertEquals(0, errorSounds)
    }

    @Test
    fun leavingVoiceDropsAPendingErrorSound() = test {
        playFirstChunk()
        failTTS()
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        turn.tearDown()
        turn.queueFinished()
        delay(50)
        assertEquals(0, errorSounds)
    }

    @Test
    fun aNewTurnDropsTheLastTurnsPendingErrorSound() = test {
        playFirstChunk()
        failTTS()
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        // Record again while the failed reply is still playing.
        backend.startResult = Result.success(StreamingInitResponse("sid-2", 8, null))
        backend.statuses = mutableListOf(status("completed", llm = 102))
        backend.llmStatuses[102] = listOf(llm(102, "processing", tts = "processing", streaming = true))
        turn.continueConversation()
        wait("recording") { turn.state == State.RECORDING }
        turn.stop()
        wait("attached 102") { backend.streams[102] != null }
        backend.push(102, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/j0.mp3","duration":2}""")
        backend.push(102, "all_complete", """{"continuation_node_id":null}""")
        wait("not generating") { turn.state == State.PLAYING && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        assertEquals(State.DONE, turn.state)
        delay(50)
        assertEquals("the new reply played whole", 0, errorSounds)
        assertEquals("deactivate", audio.events.last())
    }

    // Every voice turn that ends in a failure sounds (2026-10-13), except a
    // blocked AI usage and a cancelled reply.

    @Test
    fun transcriptionTakingTooLongSounds() = test {
        turn.timings.statusGiveUp = 0.15
        backend.statuses = mutableListOf(status("finalizing"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf("Transcription is taking too long. Your recording is saved; try again in a moment."), notices.toasts)
        assertEquals(1, errorSounds)
        wait("deactivated after the sound") { deactivatedAfterTheSound() }
    }

    /** A.249: Loore has the recording, but its text is not there a minute later. */
    @Test
    fun aTextThatIsLateIsSaidOnce() = test {
        turn.timings.statusPoll = 1.0
        turn.timings.statusGiveUp = 15.0 * 60
        backend.statuses = mutableListOf(status("finalizing"))
        recordAndStop()
        wait("transcribing") { turn.state == State.TRANSCRIBING }
        delay(58_000)
        assertEquals(emptyList<String>(), notices.toasts)
        delay(4_000)
        val late = "The text of your recording is taking longer than usual. What you said is saved, and Loore keeps trying. You don't have to wait here."
        assertEquals(listOf(late), notices.toasts)
        delay(300_000)
        assertEquals("once", listOf(late), notices.toasts)
        assertEquals("one chime", 1, audio.events.count { it == "sound.59" })
        assertEquals("nothing failed", 0, errorSounds)
        assertEquals(listOf(LocalNotice.TEXT_LATE), notices.notified)
        assertEquals(late, "${LocalNotice.TEXT_LATE.title}. ${LocalNotice.TEXT_LATE.body}")
        assertEquals(State.TRANSCRIBING, turn.state)
        assertEquals(emptyList<Int>(), notices.dismissed)
        assertFalse(notices.withdrawn.contains(LocalNotice.TEXT_LATE))

        backend.statuses = mutableListOf(status("completed", llm = 101))
        wait("the text is there") { turn.state != State.TRANSCRIBING }
        assertEquals("it goes with the wait", listOf(1), notices.dismissed)
        assertEquals(LocalNotice.TEXT_LATE, notices.withdrawn.last())
    }

    /** The server could not finish it and offers it as an unfinished one (A.249). */
    @Test
    fun aRecordingTheServerGaveBackSounds() = test {
        backend.statuses = mutableListOf(status("finalizing"), status("recording"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf("Loore couldn't finish your recording. What you said is kept: open Voice to continue or discard it."), notices.toasts)
        assertEquals(1, errorSounds)
    }

    @Test
    fun replyThatCannotStartWithAMessageSounds() = test {
        backend.statuses = mutableListOf(status("completed"))
        backend.legacyError = ApiError.Server(400, ServerErrorBody(error = "The reply template is broken."))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(listOf("The reply template is broken."), notices.toasts)
        assertEquals(1, errorSounds)
    }

    @Test
    fun replyThatCannotStartSounds() = test {
        backend.statuses = mutableListOf(status("completed"))
        backend.legacyError = ApiError.Server(500, null)
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals(1, errorSounds)
    }

    @Test
    fun replyTextFailureAfterSomeAudioSoundsOnceThatAudioHasPlayed() = test {
        playFirstChunk()
        backend.llmStatuses[101] = listOf(llm(101, "failed", error = "The provider failed."))
        wait("toasted") { notices.toasts == listOf("The provider failed.") }
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        assertEquals("not over the reply's voice", 0, errorSounds)
        assertEquals("what came still plays", State.PLAYING, turn.state)
        turn.queueFinished()
        assertEquals(1, errorSounds)
    }

    @Test
    fun givingUpAfterSomeAudioSoundsOnceThatAudioHasPlayed() = test {
        turn.timings.llmGiveUp = 0.3
        playFirstChunk()
        wait("gave up") { notices.toasts == listOf("The reply is taking too long. It will be in the thread once it's ready.") }
        assertEquals("not over the reply's voice", 0, errorSounds)
        assertEquals(State.PLAYING, turn.state)
        turn.queueFinished()
        assertEquals(1, errorSounds)
    }

    @Test
    fun audioAndTextFailingForOneReplySoundOnce() = test {
        playFirstChunk()
        failTTS()
        wait("generation over") { !audio.fakeQueue.generatingTTS }
        // The reply's text then fails too (it was still being written).
        backend.llmStatuses[101] = listOf(llm(101, "failed", error = "The provider failed."))
        wait("toasted") { notices.toasts == listOf("The provider failed.") }
        assertEquals("the second failure does not end the turn under the audio", State.PLAYING, turn.state)
        turn.queueFinished()
        delay(50)
        assertEquals(1, errorSounds)
    }

    @Test
    fun cancelledReplyStaysSilent() = test {
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "cancelled"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        delay(50)
        assertEquals(0, errorSounds)
    }

    // MARK: Recording controls

    @Test
    fun interruptionPausesAlertsAndNotifies() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.systemInterruptionBegan()
        assertTrue(turn.isPaused)
        assertTrue(turn.isInterrupted)
        assertEquals("interrupt", recorder.calls.last())
        assertEquals(listOf(LocalNotice.RECORDING_PAUSED), notices.notified)
        assertTrue(audio.events.contains("sound.interruption"))
        assertTrue(notices.toasts.last().startsWith("Recording paused"))
        turn.resumeRecording()
        assertFalse(turn.isPaused)
        assertFalse(turn.isInterrupted)
        assertTrue(audio.events.contains("reactivate"))
    }

    // M15: a microphone that cannot restart after a route change is reported, not silent.
    @Test
    fun failedMicrophoneRestartIsReportedAsAnInterruption() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        recorder.onSourceFailed?.invoke()
        assertTrue(turn.isInterrupted)
        assertTrue("the screen shows Resume, not Recording", turn.isPaused)
        assertEquals("interrupt", recorder.calls.last())
        assertTrue(audio.events.contains("sound.interruption"))
        assertEquals(listOf(LocalNotice.RECORDING_PAUSED), notices.notified)
        assertTrue(notices.toasts.last().startsWith("Recording paused — the microphone stopped"))
        turn.resumeRecording()
        assertFalse(turn.isInterrupted)
        assertEquals("resume", recorder.calls.last())
    }

    // #423: the headphones' mic went away; the phone's mic must not take over unnoticed.
    @Test
    fun lostHeadsetMicPausesWithTheMicrophoneOnAndWaitsForResume() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.headsetMicLost()
        assertTrue(turn.isInterrupted)
        assertTrue(turn.isPaused)
        assertEquals("samples dropped, microphone kept for a lock-screen Resume", "pause", recorder.calls.last())
        assertFalse(recorder.calls.contains("interrupt"))
        assertTrue(audio.events.contains("sound.interruption"))
        assertEquals(listOf(LocalNotice.RECORDING_PAUSED), notices.notified)
        assertTrue(notices.toasts.last().startsWith("Recording paused — the headphones’ microphone disconnected"))
        turn.headsetMicLost()
        assertEquals("one alert per episode", 1, audio.events.count { it == "sound.interruption" })
        turn.resumeRecording()
        assertFalse(turn.isInterrupted)
        assertFalse(turn.isPaused)
        assertEquals("resume", recorder.calls.last())
    }

    // A call during a lost-headset hold stops capture, without a second alert.
    @Test
    fun callDuringALostHeadsetHoldStopsCapture() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertTrue(turn.headsetMicLost())
        assertFalse("already held", turn.headsetMicLost())
        turn.systemInterruptionBegan()
        assertEquals(listOf("pause", "interrupt"), recorder.calls.takeLast(2))
        assertEquals(1, audio.events.count { it == "sound.interruption" })
        turn.systemInterruptionBegan()
        assertEquals(1, recorder.calls.count { it == "interrupt" })
        turn.resumeRecording()
        assertFalse(turn.isInterrupted)
        assertEquals("resume", recorder.calls.last())
    }

    // The headphones go off (hold, mic on), the phone's mic then cannot be
    // restarted (reported after the retries), and Resume pressed on the lock
    // screen starts it again. One alert.
    @Test
    fun microphoneFailureDuringAHeadsetHoldWaitsForResume() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        assertTrue(turn.headsetMicLost())
        recorder.onSourceFailed?.invoke()
        assertEquals(listOf("pause", "interrupt"), recorder.calls.takeLast(2))
        assertEquals(1, audio.events.count { it == "sound.interruption" })
        assertEquals(listOf(LocalNotice.RECORDING_PAUSED), notices.notified)
        assertTrue(turn.isInterrupted)
        turn.resumeRecording()
        assertFalse(turn.isInterrupted)
        assertFalse(turn.isPaused)
        assertTrue(audio.events.contains("reactivate"))
        assertEquals("resume", recorder.calls.last())
    }

    @Test
    fun lostHeadsetMicOutsideRecordingDoesNothing() = test {
        turn.headsetMicLost()
        assertFalse(turn.isInterrupted)
        backend.statuses = mutableListOf(status("finalizing"))
        recordAndStop()
        turn.headsetMicLost()
        assertFalse("Stop switches the audio to playback: not a lost mic", turn.isInterrupted)
        assertFalse(audio.events.contains("sound.interruption"))
        wait("transcribing") { turn.state == State.TRANSCRIBING }
        turn.cancelProcessing()
    }

    // #397: a resume pressed on the lock screen that fails is not only a toast
    // (nobody sees it there): a notification says so, and goes once it works.
    @Test
    fun failedResumeNotifiesAndAWorkingOneWithdrawsIt() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.pauseRecording()
        recorder.resumeError = IllegalStateException("the microphone is held by another app")
        turn.resumeRecording()
        assertTrue("still paused: the microphone did not restart", turn.isPaused)
        assertEquals(listOf(LocalNotice.RESUME_FAILED), notices.notified)
        assertTrue(notices.toasts.last().startsWith("The microphone could not restart"))
        recorder.resumeError = null
        turn.resumeRecording()
        assertFalse(turn.isPaused)
        assertTrue(notices.withdrawn.contains(LocalNotice.RESUME_FAILED))
    }

    @Test
    fun leavingVoiceEndsTheLockScreenControls() = test {
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        turn.tearDown()
        assertTrue(audio.events.contains("conversation.ended"))
    }

    @Test
    fun longRecordingWarningAt59Minutes() = test {
        turn.timings.longRecording = 2.0
        turn.start()
        wait("recording") { turn.state == State.RECORDING }
        wait("warned") { notices.notified.contains(LocalNotice.LONG_RECORDING) }
        assertTrue(audio.events.contains("sound.59"))
        assertEquals(1, audio.events.count { it == "sound.59" })
        // Nothing ends at an hour: the words name the two-hour transcription
        // limit (Peter, 2026-11-21), not a stop.
        assertTrue(notices.toasts.toString(), notices.toasts.contains(RecordingLimits.LONG_RECORDING_WARNING))
        assertTrue(RecordingLimits.LONG_RECORDING_WARNING.contains("up to two hours"))
        assertFalse(RecordingLimits.LONG_RECORDING_WARNING.contains("stopping soon"))
        assertEquals(RecordingLimits.LONG_RECORDING_ADVICE, LocalNotice.LONG_RECORDING.body)
    }

    @Test
    fun resumingAnInterruptedDraftContinuesItsNumbering() = test {
        val draft = draft("""{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}""")
        turn.resumeInterrupted(draft)
        wait("recording") { turn.state == State.RECORDING }
        // #388: the recorder starts holding its chunks, then the claim releases them.
        assertEquals(listOf("start old holding from 4", "release from 4"), recorder.calls)
        assertFalse(backend.log.any { it.startsWith("init") })
        assertEquals(9, turn.threadParentId)
        assertEquals(listOf("old"), backend.claimed)
        assertEquals("its release, if one is on its way, is waited for", listOf("old"), recorder.claiming)
        assertEquals("nobody has it", emptyList<String>(), backend.takenOver)
    }

    // A.247: "Continue here" at a recording that another device still holds.
    @Test
    fun continuingHereTakesTheRecordingOverFromTheOtherDevice() = test {
        turn.resumeInterrupted(draft("""{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4","live_elsewhere":true}"""))
        wait("recording") { turn.state == State.RECORDING }
        assertEquals(listOf("old"), backend.takenOver)
    }

    // #388: the claim names where the continuation starts (a chunk stored since
    // the listing, or a hole left by a failed upload).
    @Test
    fun resumingContinuesFromTheIndexTheClaimNames() = test {
        backend.claimResult = Result.success(StreamingClaimResponse(6))
        val draft = draft("""{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}""")
        turn.resumeInterrupted(draft)
        wait("recording") { turn.state == State.RECORDING }
        assertEquals(listOf("start old holding from 4", "release from 6"), recorder.calls)
    }

    // #388: a continue whose microphone cannot start never claims the session,
    // so the device that has it keeps it.
    @Test
    fun aMicrophoneThatCannotStartNeverClaims() = test {
        recorder.startError = IllegalStateException("mic")
        turn.resumeInterrupted(draft("""{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"""))
        wait("back to idle") { turn.state == State.IDLE }
        assertEquals(emptyList<String>(), backend.claimed)
    }

    // #388: another device is still recording it: the held chunks are dropped.
    @Test
    fun aRefusedClaimSendsNothing() = test {
        val body = ServerErrorBody(error = "This recording is still in progress in another tab or on another device.", code = "session_live")
        backend.claimResult = Result.failure(ApiError.Server(409, body))
        turn.resumeInterrupted(draft("""{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"""))
        wait("back to idle") { turn.state == State.IDLE }
        assertEquals(listOf("start old holding from 4", "cancel"), recorder.calls)
        assertEquals(listOf("This recording is still in progress in another tab or on another device."), notices.toasts)
    }

    // #388: the session was continued elsewhere while this phone held it.
    @Test
    fun aTakenOverFinalizeSaysTheRecordingContinuedElsewhere() = test {
        backend.finalizeError = ApiError.Server(409, ServerErrorBody(error = "x", code = RecordingDevice.TAKEN_OVER_CODE))
        recordAndStop()
        wait("ended") { turn.state == State.IDLE }
        assertEquals(listOf(RecordingDevice.TAKEN_OVER_MESSAGE), notices.lasting)
        assertEquals(listOf("sid-1"), recorder.letGone)
    }

    // A.247: it was ended elsewhere, and the server says what became of it.
    @Test
    fun aFinalizeOfARecordingThatEndedElsewhereSaysTheServersWords() = test {
        val words = "This recording was ended in another tab or on another device. What you said is kept on Loore."
        backend.finalizeError = ApiError.Server(409, ServerErrorBody(error = words, code = RecordingDevice.ENDED_CODE))
        recordAndStop()
        wait("ended") { turn.state == State.IDLE }
        assertEquals(listOf(words), notices.lasting)
        assertEquals(listOf(LocalNotice.RECORDING_STOPPED), notices.notified)
        assertEquals(listOf("sid-1"), recorder.letGone)
    }

    @Test
    fun webMDraftCannotBeResumedNatively() {
        turn.resumeInterrupted(draft("""{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/webm"}"""))
        assertEquals(State.IDLE, turn.state)
        assertEquals(1, notices.toasts.size)
    }

    // MARK: Glean (#435, #475)

    private fun gleanSession(parentId: Int? = null, glean: Boolean = true, gleanEnabled: Boolean = true) {
        VoiceRouteParameters(parentId, null, glean).applyOnce(turn, gleanEnabled)
        turn.timings.gleanPoll = 0.01
    }

    @Test
    fun gleanCardSessionMarksTheNewThread() = test {
        gleanSession()
        runToDone()
        assertTrue(backend.log.toString(), backend.log.contains("finalize total=2 parent=nil model=gpt-6-luna entry=glean"))
    }

    @Test
    fun aContinuedThreadIsNotMarkedAgain() = test {
        gleanSession(7)
        runToDone()
        assertTrue(backend.log.toString(), backend.log.contains("finalize total=2 parent=7 model=gpt-6-luna"))
    }

    @Test
    fun theLegacyPathMarksTheNewThreadToo() = test {
        gleanSession()
        backend.statuses = mutableListOf(status("completed"))
        backend.legacyResult = VoiceSessionResponse.from(org.loore.core.json.LooreJson.parseObject("""{"llm_node_id": 101, "user_node_id": 100}"""))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("legacy") { backend.log.any { it.startsWith("legacy") } }
        assertTrue(backend.log.toString(), backend.log.contains("legacy entry=glean"))
    }

    @Test
    fun reflectSessionHasNoGleanButtonAndNoMark() = test {
        gleanSession(glean = false)
        runToDone()
        assertFalse(turn.showsGleanButton)
        assertNull(turn.lockScreenGlean)
        assertFalse(backend.log.any { it.contains("entry=") })
    }

    @Test
    fun aPersonWithoutGleanGetsNone() = test {
        gleanSession(gleanEnabled = false)
        runToDone()
        assertFalse(turn.showsGleanButton)
        assertFalse(backend.log.any { it.contains("entry=") })
    }

    // Glean's switch on the Account screen (Peter, 2026-12-04): a Glean
    // conversation follows it without a new conversation or a restart.

    @Test
    fun gleanTurnedOffTakesTheButtonAwayAtOnceAndOnBringsItBack() = test {
        var gleans = true
        turn.userGleans = { gleans }
        gleanSession(7)
        assertTrue(turn.showsGleanButton)
        assertEquals(LockScreenGlean.READY, turn.lockScreenGlean)

        gleans = false
        val refreshes = audio.nowPlayingRefreshes
        turn.gleanSettingChanged()
        assertEquals("the lock screen is told at once", refreshes + 1, audio.nowPlayingRefreshes)
        assertFalse(turn.showsGleanButton)
        assertFalse(turn.canGlean)
        assertNull("no Glean button on the lock screen", turn.lockScreenGlean)
        val started = turn.glean()
        assertFalse("a stale lock-screen tap gleans nothing", started)
        assertFalse(backend.log.any { it.startsWith("glean") })

        gleans = true
        turn.gleanSettingChanged()
        assertTrue(turn.canGlean)
        assertEquals(LockScreenGlean.READY, turn.lockScreenGlean)
    }

    @Test
    fun aReflectConversationIgnoresTheSwitch() {
        gleanSession(7, glean = false)
        val refreshes = audio.nowPlayingRefreshes
        turn.gleanSettingChanged()
        assertEquals("nothing Glean on its lock screen to change", refreshes, audio.nowPlayingRefreshes)
        assertFalse(turn.showsGleanButton)
    }

    @Test
    fun aGleanAlreadyRunningKeepsItsGleaningWhenGleanIsTurnedOff() = test {
        var gleans = true
        turn.userGleans = { gleans }
        gleanSession(7)
        backend.llmStatuses[900] = listOf(llm(900, "processing", tts = null))
        val started = turn.glean()
        assertTrue(started)
        gleans = false
        assertTrue(turn.isGleaning)
        assertTrue("its \"Gleaning\" stays until the gleaning is in", turn.showsGleanButton)
        assertFalse(turn.canGlean)
    }

    @Test
    fun withGleanTurnedOffANewThreadIsNotMarked() = test {
        turn.userGleans = { false }
        gleanSession()
        runToDone()
        assertFalse(turn.showsGleanButton)
        assertFalse(backend.log.toString(), backend.log.any { it.contains("entry=") })
    }

    @Test
    fun gleanShowsAfterTheFirstRecordingAndWaitsForTheReply() = test {
        gleanSession()
        assertFalse("no Glean before the first recording", turn.showsGleanButton)
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("entry saved") { turn.showsGleanButton }
        assertFalse("disabled while the reply is still coming", turn.canGlean)
        assertEquals(LockScreenGlean.WAITING, turn.lockScreenGlean)
        backend.llmStatuses[101] = listOf(llm(101, "completed", content = "Short."))
        wait("reply in") { turn.gleanAnchor == 101 }
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}""")
        wait("playing") { turn.phase == Phase.PLAYBACK }
        assertTrue("pressable while the reply plays: it stops it", turn.canGlean)
        assertEquals(LockScreenGlean.READY, turn.lockScreenGlean)
    }

    @Test
    fun aFailedReplyStopsGleanWaiting() = test {
        gleanSession()
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "failed", error = "Provider error"))
        recordAndStop()
        wait("idle") { turn.state == State.IDLE }
        assertEquals("the server starts it from the failed reply's parent", 101, turn.gleanAnchor)
        assertTrue(turn.canGlean)
        assertEquals(LockScreenGlean.READY, turn.lockScreenGlean)
    }

    @Test
    fun cancellingTheReplyStartsGleanUnderThePersonsMessage() = test {
        gleanSession()
        backend.statuses = mutableListOf(status("completed", llm = 101, user = 100))
        backend.llmStatuses[101] = listOf(llm(101, "processing"))
        recordAndStop()
        wait("entry saved") { turn.showsGleanButton }
        assertFalse("disabled while the reply is still coming", turn.canGlean)
        turn.cancelProcessing()
        assertEquals("the reply will not be used: Glean reads the message", 100, turn.gleanAnchor)
        assertTrue(turn.canGlean)
    }

    @Test
    fun aContinuedGleanThreadOffersGleanAtOnce() {
        gleanSession(7)
        assertTrue(turn.showsGleanButton)
        assertTrue(turn.canGlean)
        assertEquals(7, turn.gleanAnchor)
    }

    @Test
    fun gleanStopsTheReplyAndOpensTheGleaningWithoutReadingItAloud() = test {
        gleanSession()
        backend.statuses = mutableListOf(status("completed", llm = 101))
        backend.llmStatuses[101] = listOf(llm(101, "completed", content = "Short."))
        recordAndStop()
        wait("attached") { backend.streams[101] != null }
        backend.push(101, "chunk_ready", """{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}""")
        wait("playing") { turn.state == State.PLAYING }
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        backend.llmStatuses[900] = listOf(llm(900, "processing", tts = null), llm(900, "completed", tts = null, content = "Picks."))

        val started = turn.glean()
        assertTrue(started)
        assertTrue("the glean starts under the last finished reply", backend.log.contains("glean 101"))
        assertTrue("the voice reply stops with its queue", audio.fakeQueue.urls.isEmpty())
        assertEquals(Phase.READY, turn.phase)
        assertTrue(turn.isGleaning)
        assertFalse(turn.canGlean)
        turn.start()
        assertEquals("no recording while the glean runs", State.IDLE, turn.state)

        wait("opened") { opened == listOf(900) }
        assertFalse(turn.isGleaning)
        assertFalse("a gleaning is never read aloud", backend.log.contains("tts 900"))
        assertFalse(backend.streamRequests.any { it.first == 900 })
        assertEquals("the conversation continues under the gleaning", 900, turn.threadParentId)
        assertEquals(900, turn.gleanAnchor)
        assertTrue(turn.gleaningDone)
    }

    @Test
    fun aFailedGleaningStillOpensAndTheConversationMovesToIt() = test {
        gleanSession(7)
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        backend.llmStatuses[900] = listOf(llm(900, "failed", tts = null, error = "Provider error"))
        turn.glean()
        wait("opened") { opened == listOf(900) }
        assertEquals("whichever way the gleaning opens, the conversation is there", 900, turn.threadParentId)
        assertEquals("Glean again starts under it", 900, turn.gleanAnchor)
        assertFalse("the lock screen does not call a failed one ready", turn.gleaningDone)
    }

    // #717: the thread has gleaned all of today's tweets. The server refuses
    // the Glean before any model call; the Voice screen says so, as the other
    // refusals, and stays: no gleaning opens, the conversation stays put.
    @Test
    fun aGleanWithNothingOfTheDayLeftIsSaidAndTheScreenStays() = test {
        gleanSession(7)
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        val text = SpokenRefusal.GLEANED_THROUGH.text
        backend.llmStatuses[900] = listOf(llm(900, "failed", tts = null, error = text, errorCode = "glean_day_done"))
        turn.glean()
        wait("said") { audio.events.contains("speak: $text") }
        assertTrue("no gleaning to open", opened.isEmpty())
        assertEquals(listOf(text), notices.toasts)
        assertFalse(turn.isGleaning)
        assertEquals("Glean stays under the same message", 7, turn.gleanAnchor)
        assertTrue(turn.canGlean)
        assertFalse(turn.gleaningDone)
        assertFalse("a refusal, not a failure", audio.events.contains("sound.error"))
    }

    // Glean's sources (NEWS_GLEAN_V1): the Voice screen gleans the person's
    // chosen source, as the web's Voice page; without one it is the tweets' route.
    @Test
    fun aGleanReadsThePersonsChosenSource() = test {
        gleanSession(7)
        turn.gleanSource = { "world_risks" }
        backend.llmStatuses[900] = listOf(llm(900, "completed", tts = null, content = "Picks."))
        turn.glean()
        assertTrue(backend.log.toString(), backend.log.contains("glean 7 world_risks"))
    }

    @Test
    fun withoutASourceTheGleanIsTheTweets() = test {
        gleanSession(7)
        backend.llmStatuses[900] = listOf(llm(900, "completed", tts = null, content = "Picks."))
        turn.glean()
        assertTrue(backend.log.toString(), backend.log.contains("glean 7"))
    }

    // A news or World risks glean with nothing (more) to read: refused before any
    // model call. Shown and the Voice screen stays, as on the web; not said aloud.
    @Test
    fun aNewsGleanWithNothingNewIsShownAndTheScreenStays() = test {
        for (code in listOf("news_glean_empty", "news_glean_done", "world_risks_empty", "world_risks_done")) {
            gleanSession(7)
            turn.gleanSource = { "news" }
            val opened = mutableListOf<Int>()
            turn.onGleaningReady = { opened += it }
            val text = "You've gleaned through all of today's news. New articles come in every 30 minutes."
            backend.llmStatuses[900] = listOf(llm(900, "failed", tts = null, error = text, errorCode = code))
            turn.glean()
            wait("shown") { notices.toasts.isNotEmpty() }
            assertEquals(code, listOf(text), notices.toasts)
            assertTrue("no gleaning to open ($code)", opened.isEmpty())
            assertFalse(turn.isGleaning)
            assertEquals("Glean stays under the same message", 7, turn.gleanAnchor)
            assertTrue(turn.canGlean)
            assertFalse("nothing said aloud", audio.events.any { it.startsWith("speak: ") })
            assertFalse("a refusal, not a failure", audio.events.contains("sound.error"))
            assertTrue("the app is open: the toast is seen", notices.notified.isEmpty())
            notices.toasts = mutableListOf()
        }
    }

    // Review of #823: from the lock screen the toast is not seen, so the refusal
    // also comes as a notification with the server's sentence.
    @Test
    fun aNewsGleanWithNothingNewFromTheLockScreenNotifies() = test {
        turn.appIsActive = { false }
        gleanSession(7)
        turn.gleanSource = { "news" }
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        val text = "There are no news articles from the last day yet. The collector fetches the feeds every 30 minutes."
        backend.llmStatuses[900] = listOf(llm(900, "failed", tts = null, error = text, errorCode = "news_glean_empty"))
        turn.glean()
        wait("notified") { notices.notified.isNotEmpty() }
        assertEquals(listOf(LocalNotice.GLEAN_NOTHING_NEW), notices.notified)
        assertEquals(listOf<String?>(text), notices.notifiedBodies)
        assertEquals("Nothing new to glean", LocalNotice.GLEAN_NOTHING_NEW.title)
        assertEquals("the toast too, for when the app is opened", listOf(text), notices.toasts)
        assertTrue(opened.isEmpty())
        assertFalse(turn.isGleaning)
        assertTrue(turn.canGlean)
        assertFalse(audio.events.any { it.startsWith("speak: ") })
    }

    @Test
    fun aNewsRefusalWithoutWordsSaysThereIsNothingNew() = test {
        gleanSession(7)
        turn.gleanSource = { "news" }
        backend.llmStatuses[900] = listOf(llm(900, "failed", tts = null, errorCode = "news_glean_empty"))
        turn.glean()
        wait("shown") { notices.toasts.isNotEmpty() }
        assertEquals(listOf(org.loore.core.model.GleanSources.NOTHING_NEW_TEXT), notices.toasts)
    }

    // Review of #493: a Glean from the lock screen, Loore opened much later. The
    // time in the background must not end the wait without asking the server again.
    @Test
    fun aLongSuspensionDoesNotEndTheGleanWait() = test {
        var active = false
        turn.appIsActive = { active }
        gleanSession(7)
        turn.timings.llmGiveUp = 0.2
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        backend.llmStatuses[900] = listOf(llm(900, "processing", tts = null))
        turn.glean()
        assertTrue(turn.gleanAccepted)
        delay(500) // locked, past the 30-minute limit
        assertTrue("the time away does not count", opened.isEmpty())
        backend.llmStatuses[900] = listOf(llm(900, "completed", tts = null, content = "Picks."))
        active = true
        turn.appDidBecomeActive()
        wait("opened") { opened == listOf(900) }
        assertEquals(900, turn.threadParentId)
        assertEquals(900, turn.gleanAnchor)
        assertTrue(turn.gleaningDone)
    }

    @Test
    fun aFailedFirstPollAfterWakingDoesNotEndTheGleanWait() = test {
        var active = false
        turn.appIsActive = { active }
        gleanSession(7)
        turn.timings.llmErrorGiveUp = 0.2
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        backend.llmStatuses[900] = listOf(llm(900, "processing", tts = null))
        turn.glean()
        backend.llmStatusFailures[900] = 1_000_000 // no network while locked
        delay(500) // past the no-answer limit
        assertTrue(opened.isEmpty())
        backend.llmStatusFailures[900] = 1 // the first poll after waking fails
        backend.llmStatuses[900] = listOf(llm(900, "completed", tts = null, content = "Picks."))
        active = true
        turn.appDidBecomeActive()
        wait("opened") { opened == listOf(900) }
        assertEquals(900, turn.threadParentId)
        assertTrue(turn.gleaningDone)
    }

    @Test
    fun theGleanWaitStillEndsWhileTheAppIsActive() = test {
        gleanSession(7)
        turn.timings.llmGiveUp = 0.1
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        backend.llmStatuses[900] = listOf(llm(900, "processing", tts = null))
        turn.glean()
        wait("gave up") { opened == listOf(900) }
        assertEquals("the thread page keeps watching; the conversation is there", 900, turn.threadParentId)
        assertFalse(turn.gleaningDone)
        assertFalse(turn.isGleaning)
    }

    @Test
    fun aGleanThatCannotStartSaysWhy() = test {
        gleanSession(7)
        backend.gleanResult = Result.failure(ApiError.Server(403, ServerErrorBody(error = "Glean is off for your account.")))
        val started = turn.glean()
        assertFalse(started)
        assertFalse(turn.isGleaning)
        assertTrue(turn.canGlean)
        assertEquals(listOf("Glean is off for your account."), notices.toasts)
    }

    @Test
    fun aNewVoiceScreenDropsTheGleanWait() = test {
        gleanSession(7)
        val opened = mutableListOf<Int>()
        turn.onGleaningReady = { opened += it }
        backend.llmStatuses[900] = listOf(llm(900, "processing", tts = null))
        turn.glean()
        assertTrue(turn.isGleaning)
        turn.tearDown()
        assertFalse(turn.isGleaning)
        assertFalse(turn.showsGleanButton)
        backend.llmStatuses[900] = listOf(llm(900, "completed", tts = null, content = "Picks."))
        delay(100)
        assertTrue("nothing opens after the Voice screen closed", opened.isEmpty())
    }

    // Android: the screen observes one value per change.
    @Test
    fun theSnapshotFollowsTheTurn() = test {
        val phases = mutableListOf<Phase>()
        val watcher = launch { turn.snapshot.collect { if (phases.lastOrNull() != it.phase) phases += it.phase } }
        runCurrent()
        runToDone()
        delay(10)
        watcher.cancel()
        assertEquals(listOf(Phase.READY, Phase.RECORDING, Phase.PROCESSING, Phase.PLAYBACK), phases)
        assertEquals(turn.state, turn.snapshot.value.state)
        assertEquals(101, turn.snapshot.value.lastReplyNodeId)
    }
}
