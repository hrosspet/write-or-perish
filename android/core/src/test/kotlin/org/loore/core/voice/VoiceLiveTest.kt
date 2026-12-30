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
import org.loore.core.audio.VoiceRecorder
import org.loore.core.call.CallAlone
import org.loore.core.call.CallControllerTest
import org.loore.core.call.CallEndReason
import org.loore.core.call.CallOver
import org.loore.core.net.ApiError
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
        turn.stop()
        assertEquals(State.STOPPING, turn.state)
        assertFalse("the sound of thinking is not played over Loore's voice", audio.cueOn)
        turn.stop()
        assertEquals("a second press reaches the conversation", 2, live.calls.count { it == "stop" })
        live.over(CallOver.Ended(CallEndReason.STOPPED), node = 77)
        assertEquals(Phase.READY, turn.phase)
        assertEquals(77, turn.threadParentId)
    }

    /** Loore had promised a change: after that answer the reply that prepares it is waited for. */
    @Test
    fun somethingIsLeftAfterTheLastAnswer() = test {
        aReplyComes()
        live.stopsForLast = true
        record()
        turn.stop()
        assertFalse(audio.cueOn)
        live.isSayingLast = false
        live.onSaidLast!!()
        assertTrue("now Loore thinks", audio.cueOn)
        live.over(CallOver.Answered(replyId = 101, entryId = 100), node = 100)
        assertEquals(State.AWAITING_AUDIO, turn.state)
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
        recorder.missing = 5.0 // its entry has the words
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 50)
        wait("attached") { backend.streams[101] != null }
        assertEquals(0, errorSounds)
        assertTrue(notices.lasting.isEmpty())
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
        along.answered(first)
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

    /** #1089: the conversation hears the person all the same. Held is the recording that has to go on alone. */
    @Test
    fun aRecordingWithoutAnEncoderIsHeldOnlyWhenItIsAlone() = test {
        record()
        recorder.hasNoEncoder = true
        recorder.onEncoderStopped?.invoke()
        assertFalse("live has no Resume", turn.isInterrupted)
        assertFalse(turn.isPaused)
        assertTrue(notices.toasts.isEmpty())
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        assertTrue(turn.isInterrupted)
        assertEquals(VoiceRecorder.ENCODER_STOPPED_MESSAGE, notices.toasts.single())
        recorder.hasNoEncoder = false
        turn.resumeRecording()
        assertFalse(turn.isInterrupted)
        assertEquals("resume", recorder.calls.last())
    }

    /** What Loore has answered is in the thread. The rest is said when the recording goes on alone. */
    @Test
    fun whatTheRecordingLacksIsSaidWhenItGoesOnAlone() = test {
        record()
        recorder.missing = 5.0
        val turn1 = live.along!!.next()
        recorder.missing = 8.0
        live.along!!.answered(turn1)
        assertTrue(notices.lasting.isEmpty())
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        assertEquals(listOf("3.0 s are missing"), notices.lasting)
        assertEquals(1, errorSounds)
    }

    /** Without an encoder both turns' cuts have the same number, and only the first one is answered. */
    @Test
    fun aTurnWithoutAnAnswerIsMissingAlsoWhenNothingWasRecorded() = test {
        record()
        recorder.hasNoEncoder = true
        recorder.missing = 12.0
        val turn1 = live.along!!.next()
        recorder.missing = 22.0
        assertEquals(turn1.next, live.along!!.next().next)
        live.along!!.answered(turn1)
        recorder.hasNoEncoder = false
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        assertEquals(listOf("10.0 s are missing"), notices.lasting)
    }

    /** The recording waits on the phone: what it lacks is said, too. */
    @Test
    fun whatTheRecordingLacksIsSaidWhenItIsNotSent() = test {
        recorder.outcome = UploadOutcome(produced = 2, stored = 1, failed = listOf(1))
        record()
        recorder.missing = 5.0
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 50)
        wait("failed") { turn.hasError }
        assertEquals(listOf("5.0 s are missing"), notices.lasting)
        assertEquals(listOf(VoiceTurnController.MISSING_CHUNKS_MESSAGE), notices.toasts)
    }

    @Test
    fun whatTheRecordingLacksIsSaidAfterStopFellBackToIt() = test {
        aReplyComes()
        backend.statuses = mutableListOf(status("completed", llm = 101))
        record()
        recorder.missing = 5.0
        turn.stop()
        live.over(CallOver.Recording(CallAlone.FINALIZE), parentId = 77)
        wait("finalized") { isFinalized() }
        wait("said") { notices.lasting == listOf("5.0 s are missing") }
    }

    @Test
    fun whatTheRecordingLacksIsNotSaidWhenStopWasAnswered() = test {
        aReplyComes()
        record()
        recorder.missing = 5.0
        turn.stop()
        live.over(CallOver.Answered(replyId = 101, entryId = 100), node = 100)
        wait("attached") { backend.streams[101] != null }
        wait("forgotten") { "forget" in recorder.calls }
        assertTrue(notices.lasting.isEmpty())
        assertEquals(0, errorSounds)
    }

    @Test
    fun aRecordingThatFindsAnEncoderGoesOnAlone() = test {
        record()
        recorder.onEncoderStopped?.invoke()
        live.over(CallOver.Recording(CallAlone.LOST), parentId = 77)
        assertFalse(turn.isInterrupted)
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
