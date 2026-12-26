package org.loore.core.audio

import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.TranscriptionStreamEvent
import org.loore.core.net.SseClient
import org.loore.core.net.SseEvent
import org.loore.core.net.SseMessage
import org.loore.core.text.SpendCap
import org.loore.core.voice.FakeRecorder
import org.loore.core.voice.LastChunkTracker
import org.loore.core.voice.LocalNotice
import org.loore.core.voice.RecordingLimits
import org.loore.core.voice.VoiceRecording
import org.loore.core.voice.VoiceTurnController
import java.io.File
import java.nio.file.Files

// Dictation into a writing form (ports of the iPhone's dictation cases in
// `RecordingLimitsTests`, `RecordingLeaveTests` (`DictationLeaveTests`) and
// `SSETests`, plus the controller's own flows against a stubbed server).

/** The device side, recorded: no microphone, no audio, no notifications. */
class FakeDictationPlatform(private val recorder: () -> VoiceRecording) : DictationPlatform {
    override val deviceKey = "KEY"
    override var usesDebugAudioFile = false
    override var voiceActive = false
    override val savedAudioDir: File = java.nio.file.Files.createTempDirectory("dictation-copies").toFile()
    val events = mutableListOf<String>()
    var observer: ((RecordedChunk) -> Unit)? = null
    var recording: DictationController? = null
    val inProgress = mutableListOf<Boolean>()

    override fun makeRecorder(observer: (RecordedChunk) -> Unit): VoiceRecording {
        this.observer = observer
        return recorder()
    }

    override fun activateRecording() {
        events += "activate"
    }

    override fun reactivateRecording() {
        events += "reactivate"
    }

    override fun deactivateRecording() {
        events += "deactivate"
    }

    override fun playErrorSound() {
        events += "sound.error"
    }

    override fun playInterruptionAlert() {
        events += "sound.interruption"
    }

    override fun playLongRecordingWarning() {
        events += "sound.59"
    }

    override fun postNotice(notice: LocalNotice, body: String?) {
        events += "post ${notice.name}" + (body?.let { ": $it" } ?: "")
    }

    override fun withdrawNotice(notice: LocalNotice) {
        events += "withdraw ${notice.name}"
    }

    override fun dictationRecording(dictation: DictationController) {
        recording = dictation
    }

    override fun dictationStopped(dictation: DictationController) {
        if (recording === dictation) recording = null
    }

    override fun dictationInProgress(dictation: DictationController, inProgress: Boolean) {
        // Its changes, from not in progress.
        if ((this.inProgress.lastOrNull() ?: false) != inProgress) this.inProgress += inProgress
    }
}

class FakePermissions(var microphoneGranted: Boolean = true) : DictationPermissions {
    var microphoneAsked = 0
    var notificationsAsked = 0

    /** Set: the microphone question stays open until the test answers it. */
    var answer: kotlinx.coroutines.CompletableDeferred<Boolean>? = null

    override suspend fun microphone(): Boolean {
        microphoneAsked += 1
        return answer?.await() ?: microphoneGranted
    }

    override suspend fun notifications() {
        notificationsAsked += 1
    }
}

/** The transcription streams the controller opened; the test pushes their events. */
class FakeStreams {
    val opened = mutableListOf<Pair<String, List<Pair<String, String>>>>()
    private var channel: Channel<SseMessage>? = null

    val opener = DictationController.StreamOpener { path, query, _, _ ->
        opened += path to query
        Channel<SseMessage>(Channel.UNLIMITED).also { channel = it }.receiveAsFlow()
    }

    fun push(event: String, json: String) {
        channel?.trySend(SseMessage.Event(SseEvent(event, json)))
    }
}

/** What the form heard. */
class Heard {
    val events = mutableListOf<String>()
    val transcripts = mutableListOf<String>()
    val finished = mutableListOf<Pair<String, String>>()
    val failures = mutableListOf<Pair<String?, Boolean>>()

    fun wire(d: DictationController) {
        d.callbacks = DictationController.Callbacks(
            started = { events += "started" },
            transcript = { transcripts += it },
            finished = { sid, text -> finished += sid to text },
            failed = { message, refused -> failures += message to refused },
        )
    }
}

/** The controller's flows against a stubbed server, with a fake recorder and a fake stream. */
class DictationControllerTest : StubbedAppTest() {
    private val recorder = FakeRecorder(scope)
    private val platform = FakeDictationPlatform { recorder }
    private val permissions = FakePermissions()
    private val streams = FakeStreams()
    private val heard = Heard()
    private val timings = DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0)

    init {
        SpendCap.liftsWithPayment = false
    }

    /** How often the form heard that the recording went on or ended on another device. */
    private var elsewhere = 0

    private fun dictation(t: DictationController.Timings = timings) =
        DictationController(app, platform, scope, streams.opener, t).also(heard::wire).also { it.callbacks.elsewhere = { elsewhere += 1 } }

    private val finalizing = """{"session_id":"d1","streaming_status":"finalizing","content":"","chunks":[]}"""
    private val completed = """{"session_id":"d1","streaming_status":"completed","content":"hello","chunks":[]}"""

    private fun stubServer(
        init: () -> MockResponse = { json(201, """{"session_id":"d1","draft_id":5}""") },
        finalize: () -> MockResponse = { json(200, "{}") },
        status: () -> MockResponse = { json(200, completed) },
    ) = backend.stub { r ->
        when (r.call) {
            "POST /api/drafts/streaming/init" -> init()
            "POST /api/drafts/streaming/d1/finalize" -> finalize()
            "GET /api/drafts/streaming/d1/status" -> status()
            else -> json(200, "{}")
        }
    }

    private suspend fun recording(d: DictationController, parentId: Int? = null) {
        d.start(parentId, "private", "chat", permissions)
        assertTrue("recording", eventually { d.state == DictationController.State.RECORDING })
    }

    private val toasts: List<String> get() = app.toasts.toasts.value.map { it.message }

    @Test
    fun theStartSendsTheFormsSettingsAndNoLabel() = test {
        stubServer()
        val d = dictation()
        d.start(7, "public", "train", permissions)
        assertEquals("the form hears it at once", listOf("started"), heard.events)
        assertEquals(DictationController.State.INITIALIZING, d.state)
        assertTrue(eventually { d.state == DictationController.State.RECORDING })

        val init = body("POST /api/drafts/streaming/init")!!
        assertEquals(7, init["parent_id"]?.jsonPrimitive?.int)
        assertEquals("public", init["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("train", init["ai_usage"]?.jsonPrimitive?.content)
        assertEquals("KEY", init["device_key"]?.jsonPrimitive?.content)
        assertNull("no Voice label: the server only transcribes", init["label"])
        assertEquals(listOf("start d1 from 0"), recorder.calls)
        assertEquals("/api/sse/drafts/d1/transcription-stream", streams.opened.single().first)
        assertEquals(listOf("device_key" to "KEY", "keeps_audio" to "1"), streams.opened.single().second)
        assertSame(d, platform.recording)
        assertEquals(listOf("activate"), platform.events)
        assertEquals(1, permissions.microphoneAsked)
        assertEquals(1, permissions.notificationsAsked)
        assertFalse("nothing before finalize (#320)", calls.any { it.endsWith("/status") || it.endsWith("/finalize") })
    }

    @Test
    fun aNewEntryStartsWithANullParent() = test {
        stubServer()
        recording(dictation())
        assertEquals(JsonNull, body("POST /api/drafts/streaming/init")!!["parent_id"])
    }

    @Test
    fun theLiveTextReachesTheFormAndTheStreamsEndFinishesIt() = test {
        stubServer(status = { json(200, finalizing) })
        val d = dictation()
        recording(d)
        streams.push("content_update", """{"content":"first words","completed_chunks":1}""")
        assertTrue(eventually { heard.transcripts == listOf("first words") })

        d.stop()
        assertEquals(DictationController.State.FINALIZING, d.state)
        assertTrue(eventually { calls.contains("POST /api/drafts/streaming/d1/finalize") })
        assertEquals(listOf("device_key" to "KEY", "keeps_audio" to "1"), streams.opened.single().second)
        val finalize = body("POST /api/drafts/streaming/d1/finalize")!!
        assertEquals(2, finalize["total_chunks"]?.jsonPrimitive?.int)
        assertEquals("KEY", finalize["device_key"]?.jsonPrimitive?.content)
        assertNull(finalize["label"])

        streams.push("all_complete", """{"content":"first words and more"}""")
        assertTrue(eventually { heard.finished.isNotEmpty() })
        assertEquals(listOf("d1" to "first words and more"), heard.finished)
        assertEquals(DictationController.State.IDLE, d.state)
        // The chunks go once finalize is answered, which may come after the stream's end (seen on CI).
        assertTrue(eventually { recorder.forgotten == listOf("d1") })
        assertEquals(listOf("activate", "deactivate"), platform.events.filterNot { it.startsWith("withdraw") })
        assertNull(platform.recording)
    }

    @Test
    fun withoutTheStreamTheStatusPollFinishesIt() = test {
        stubServer()
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { heard.finished.isNotEmpty() })
        assertEquals(listOf("d1" to "hello"), heard.finished)
        assertTrue(calls.indexOf("POST /api/drafts/streaming/d1/finalize") < calls.indexOf("GET /api/drafts/streaming/d1/status"))
    }

    @Test
    fun aFailedTranscriptIsAnError() = test {
        stubServer(status = { json(200, """{"session_id":"d1","streaming_status":"failed","content":"","chunks":[]}""") })
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(DictationController.TRANSCRIPTION_FAILED_MESSAGE to false), heard.failures)
        assertTrue(platform.events.contains("sound.error"))
    }

    // A.249: no wait after Stop ends without a word, or never.

    @Test
    fun aRecordingTheServerGaveBackIsSaidWithTheSound() = test {
        stubServer(status = { json(200, """{"session_id":"d1","streaming_status":"recording","content":"","chunks":[]}""") })
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(VoiceTurnController.GIVEN_BACK_MESSAGE to false), heard.failures)
        assertTrue(platform.events.contains("sound.error"))
    }

    @Test
    fun aTextThatTakesTooLongIsSaidWithTheSound() = test {
        stubServer(status = { json(200, finalizing) })
        val d = dictation(timings.copy(statusGiveUp = 0.15))
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(VoiceTurnController.TRANSCRIPTION_SLOW_MESSAGE to false), heard.failures)
        assertTrue(platform.events.contains("sound.error"))
    }

    @Test
    fun aTextThatIsLateIsShownUntilItIsThere() = test {
        var answer = finalizing
        stubServer(status = { json(200, answer) })
        val d = dictation(timings.copy(textLate = 0.1))
        recording(d)
        d.stop()
        assertTrue(eventually { app.toasts.toasts.value.isNotEmpty() })
        delay(100)
        assertEquals("once", listOf(RecordingLimits.TEXT_LATE_MESSAGE), app.toasts.toasts.value.map { it.message })
        assertEquals(1, platform.events.count { it == "post TEXT_LATE" })
        assertEquals("the chime: nothing failed", 1, platform.events.count { it == "sound.59" })
        assertFalse(platform.events.contains("sound.error"))
        assertEquals(DictationController.State.FINALIZING, d.state)

        answer = completed
        assertTrue(eventually { d.state == DictationController.State.IDLE })
        assertTrue(eventually { app.toasts.toasts.value.isEmpty() })
        assertTrue(platform.events.contains("withdraw TEXT_LATE"))
    }

    @Test
    fun missingChunksKeepTheRecordingInsteadOfFinalizing() = test {
        stubServer()
        recorder.outcome = UploadOutcome(produced = 3, stored = 2, failed = listOf(2))
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(VoiceTurnController.MISSING_CHUNKS_MESSAGE to false), heard.failures)
        assertTrue(platform.events.contains("sound.error"))
        assertFalse(calls.any { it.endsWith("/finalize") })
        assertEquals("sent when that works again, then offered", listOf("d1"), recorder.letGone)
    }

    @Test
    fun aRetriedFinalizeAnsweringNotRecordingCountsAsSuccess() = test {
        stubServer(finalize = { json(400, """{"error":"Session not in recording state"}""") })
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { heard.finished.isNotEmpty() })
        assertEquals(listOf("d1" to "hello"), heard.finished)
        assertFalse(platform.events.contains("sound.error"))
        assertTrue(recorder.letGone.isEmpty())
    }

    @Test
    fun aTakenOverFinalizeSaysTheRecordingContinuedElsewhere() = test {
        stubServer(finalize = { json(409, """{"error":"Taken over","code":"session_taken_over"}""") })
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(RecordingDevice.TAKEN_OVER_MESSAGE to false), heard.failures)
        assertTrue(platform.events.contains("sound.error"))
        assertFalse(calls.any { it.endsWith("/status") })
        assertEquals(listOf("d1"), recorder.letGone)
        assertEquals("its settings are not this form's any more", 1, elsewhere)
    }

    // A.247: Stop learned it from its last pieces already.
    @Test
    fun aDictationEndedElsewhereIsNotFinalized() = test {
        stubServer()
        recorder.outcome = UploadOutcome(produced = 1, stored = 1, failed = emptyList(), elsewhere = RecordingDevice.ENDED_MESSAGE)
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(RecordingDevice.ENDED_MESSAGE to false), heard.failures)
        assertTrue(platform.events.contains("post RECORDING_STOPPED: ${RecordingDevice.ENDED_MESSAGE}"))
        assertFalse(calls.any { it.endsWith("/finalize") || it.endsWith("/discard") })
        assertEquals(1, elsewhere)
        assertTrue(eventually { recorder.letGone == listOf("d1") })
    }

    // The account signed out while Stop sent the last pieces: they wait for it, and nobody is told.
    @Test
    fun aDictationStoppedAtASignOutSaysNothing() = test {
        stubServer()
        recorder.outcome = UploadOutcome(produced = 1, stored = 0, failed = listOf(0), gone = true)
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { heard.failures.isNotEmpty() })
        assertEquals(listOf<Pair<String?, Boolean>>(null to false), heard.failures)
        assertEquals(DictationController.State.IDLE, d.state)
        assertFalse(calls.any { it.endsWith("/finalize") || it.endsWith("/discard") })
    }

    @Test
    fun anotherFinalizeFailureSaysTranscriptionFailed() = test {
        stubServer(finalize = { json(500, """{"error":"boom"}""") })
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(DictationController.TRANSCRIPTION_FAILED_MESSAGE to false), heard.failures)
    }

    @Test
    fun aRecordingWithoutAudioIsDiscardedQuietly() = test {
        stubServer()
        recorder.outcome = UploadOutcome(produced = 0, stored = 0, failed = emptyList())
        val d = dictation()
        recording(d)
        d.stop()
        assertTrue(eventually { calls.contains("DELETE /api/drafts/streaming/d1/discard") })
        assertTrue(eventually { heard.failures.isNotEmpty() })
        assertEquals(listOf<Pair<String?, Boolean>>(null to false), heard.failures)
        assertEquals(DictationController.State.IDLE, d.state)
        assertFalse(calls.any { it.endsWith("/finalize") })
    }

    @Test
    fun theUsageLimitRefusesBeforeAnythingIsSent() = test {
        stubServer()
        app.notifySpendBlocked()
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        delay(50)
        assertEquals(DictationController.State.IDLE, d.state)
        assertEquals(listOf(SpendCap.toastMessage(SpendCap.Action.RECORD)), toasts)
        assertTrue(heard.events.isEmpty())
        assertTrue(calls.isEmpty())
        assertEquals(0, permissions.microphoneAsked)
    }

    @Test
    fun theUsageLimitAtInitIsAToastNotAnError() = test {
        stubServer(init = { json(402, """{"error":"monthly_spend_limit_reached","message":"You've reached your monthly usage limit."}""") })
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertTrue(eventually { heard.failures.isNotEmpty() })
        assertEquals(listOf<Pair<String?, Boolean>>(null to true), heard.failures)
        assertEquals(DictationController.State.IDLE, d.state)
        assertTrue(toasts.contains(SpendCap.toastMessage(SpendCap.Action.RECORD)))
        assertTrue("the microphone never opened", recorder.calls.isEmpty())
    }

    @Test
    fun noSubscriptionAtInitLeavesItToTheBanner() = test {
        stubServer(init = { json(402, """{"error":"subscription_required","message":"Loore needs a subscription."}""") })
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertTrue(eventually { heard.failures.isNotEmpty() })
        assertEquals(listOf<Pair<String?, Boolean>>(null to true), heard.failures)
        assertEquals(DictationController.State.IDLE, d.state)
        assertTrue(recorder.calls.isEmpty())
    }

    @Test
    fun anotherRefusalAtInitIsShownInTheServersWords() = test {
        stubServer(init = { json(429, """{"error":"You have several recordings that are not finished.","code":"too_many_recordings"}""") })
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>("You have several recordings that are not finished." to false), heard.failures)
        d.clearError()
        assertEquals(DictationController.State.IDLE, d.state)
    }

    @Test
    fun aVoiceConversationUnderWayRefusesDictation() = test {
        stubServer()
        platform.voiceActive = true
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertEquals(listOf(DictationController.VOICE_ACTIVE_MESSAGE), toasts)
        assertEquals("Finish the voice conversation first.", DictationController.VOICE_ACTIVE_MESSAGE)
        assertEquals(DictationController.State.IDLE, d.state)
        assertTrue(heard.events.isEmpty())
        delay(30)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun aRefusedMicrophoneSaysHowToTurnItOnAndSendsNothing() = test {
        stubServer()
        permissions.microphoneGranted = false
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(MicrophoneAccess.OFF_MESSAGE to false), heard.failures)
        assertEquals(0, permissions.notificationsAsked)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun theDebugAudioFileNeedsNoPermission() = test {
        stubServer()
        platform.usesDebugAudioFile = true
        permissions.microphoneGranted = false
        recording(dictation())
        assertEquals(0, permissions.microphoneAsked)
        assertEquals(0, permissions.notificationsAsked)
    }

    @Test
    fun aMicrophoneThatCannotStartDiscardsTheSession() = test {
        stubServer()
        recorder.startError = IllegalStateException("busy")
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertTrue(calls.contains("DELETE /api/drafts/streaming/d1/discard"))
        assertEquals(listOf<Pair<String?, Boolean>>(VoiceTurnController.MICROPHONE_FAILED_MESSAGE to false), heard.failures)
        assertEquals(listOf("activate", "deactivate"), platform.events)
        assertTrue(streams.opened.isEmpty())
    }

    // RecordingLimitsTests

    @Test
    fun pastTheLengthLimitTheDictationSaysItOnce() = test {
        val d = dictation()
        repeat(20) { d.noticeUntranscribed(RecordingLimits.TOO_LONG_CODE) }
        assertEquals(listOf(RecordingLimits.untranscribedMessage(RecordingLimits.TOO_LONG_CODE)), toasts)
        assertFalse(app.spendCapped.value)
    }

    @Test
    fun aFailedChunkSaysNothingHere() = test {
        dictation().noticeUntranscribed(null)
        assertTrue(toasts.isEmpty())
    }

    @Test
    fun theMessages() {
        // Two hours (backend MAX_TRANSCRIBED_SECONDS).
        assertTrue(RecordingLimits.untranscribedMessage("recording_too_long")!!.contains("longer than two hours"))
        assertNull(RecordingLimits.untranscribedMessage(null))
        assertNull(RecordingLimits.untranscribedMessage("init_parse_failed"))
        // The usage limit does not stop a recording's transcription (#341).
        assertNull(RecordingLimits.untranscribedMessage("monthly_spend_limit_reached"))
    }

    @Test
    fun theStreamsTwoHourChunkErrorIsSaidOnceAndTheRecordingGoesOn() = test {
        stubServer()
        val d = dictation()
        recording(d)
        streams.push("chunk_error", """{"chunk_index":480,"error":"Saved as audio","status":"failed","code":"recording_too_long"}""")
        streams.push("chunk_error", """{"chunk_index":481,"error":"Saved as audio","status":"failed","code":"recording_too_long"}""")
        streams.push("chunk_error", """{"chunk_index":3,"error":"Transcription failed","status":"failed"}""")
        assertTrue(eventually { toasts.isNotEmpty() })
        delay(50)
        assertEquals(listOf(RecordingLimits.TOO_LONG_MESSAGE), toasts)
        assertEquals(DictationController.State.RECORDING, d.state)
        assertFalse("not a failure: no error sound", platform.events.contains("sound.error"))
        assertEquals("the chime", 1, platform.events.count { it == "sound.59" })
        assertEquals(1, platform.events.count { it == "post TEXT_ENDED" })
    }

    // A.249: said at the moment, not when the server's next batch is refused;
    // that one adds nothing.
    @Test
    fun atTwoHoursTheDictationSaysThatItsTextEnds() = test {
        stubServer()
        val d = dictation(timings.copy(longRecording = 59.0 * 60, untranscribed = 2.0 * 60 * 60))
        assertEquals(2.0 * 60 * 60, DictationController.Timings().untranscribed, 0.0)
        recording(d)
        recorder.elapsed = 59.0 * 60
        assertTrue(eventually { toasts == listOf(RecordingLimits.LONG_RECORDING_WARNING) })
        recorder.elapsed = 2.0 * 60 * 60
        assertTrue(eventually { toasts.size == 2 })
        streams.push("chunk_error", """{"chunk_index":480,"error":"Saved as audio","status":"failed","code":"recording_too_long"}""")
        delay(50)
        assertEquals(listOf(RecordingLimits.LONG_RECORDING_WARNING, RecordingLimits.TOO_LONG_MESSAGE), toasts)
        assertEquals("one chime each", 2, platform.events.count { it == "sound.59" })
        assertEquals(listOf("post LONG_RECORDING", "post TEXT_ENDED"), platform.events.filter { it.startsWith("post") })
        assertEquals("the recording goes on", DictationController.State.RECORDING, d.state)
    }

    @Test
    fun theLongRecordingWarningComesOnceAt59Minutes() = test {
        stubServer()
        val d = dictation(timings.copy(longRecording = 59.0 * 60))
        recording(d)
        recorder.elapsed = 59.0 * 60 + 1
        assertTrue(eventually { platform.events.contains("sound.59") })
        delay(50)
        assertEquals(1, platform.events.count { it == "sound.59" })
        assertEquals(listOf(RecordingLimits.LONG_RECORDING_WARNING), toasts)
        assertEquals(1, platform.events.count { it == "post LONG_RECORDING" })
        assertEquals("nothing stops", DictationController.State.RECORDING, d.state)
        assertEquals(59.0 * 60 + 1, d.elapsed, 0.001)
    }

    // Interruptions

    @Test
    fun anInterruptionHoldsUntilResume() = test {
        stubServer()
        val d = dictation()
        recording(d)
        d.systemInterruptionBegan()
        assertTrue(d.isInterrupted)
        assertEquals("interrupt", recorder.calls.last())
        assertTrue(platform.events.containsAll(listOf("sound.interruption", "post RECORDING_PAUSED")))
        assertEquals(listOf(DictationController.CALL_MESSAGE), toasts)

        d.systemInterruptionEnded()
        assertEquals(2, platform.events.count { it == "sound.interruption" })

        d.resume()
        assertFalse(d.isInterrupted)
        assertEquals("resume", recorder.calls.last())
        assertTrue(platform.events.containsAll(listOf("reactivate", "withdraw RECORDING_PAUSED")))
        assertTrue("the notice goes", toasts.isEmpty())
    }

    @Test
    fun aResumeThatFailsKeepsTheHold() = test {
        stubServer()
        val d = dictation()
        recording(d)
        d.systemInterruptionBegan()
        recorder.resumeError = IllegalStateException("busy")
        d.resume()
        assertTrue(d.isInterrupted)
        assertTrue(toasts.contains(DictationController.RESTART_FAILED_MESSAGE))
    }

    @Test
    fun aLostHeadsetKeepsTheMicrophoneOnAndACallThenStopsIt() = test {
        stubServer()
        val d = dictation()
        recording(d)
        assertTrue(d.headsetMicLost())
        assertEquals("pause", recorder.calls.last())
        assertEquals(listOf(DictationController.HEADSET_MESSAGE), toasts)
        d.systemInterruptionBegan()
        assertEquals("a call during the hold stops capture", "interrupt", recorder.calls.last())
        assertEquals("no second alert", 1, platform.events.count { it == "sound.interruption" })
        assertFalse(d.headsetMicLost())
    }

    @Test
    fun aLostHeadsetOutsideRecordingDoesNothing() = test {
        val d = dictation()
        assertFalse(d.headsetMicLost())
        assertTrue(platform.events.isEmpty())
    }

    @Test
    fun aMicrophoneLostAfterADeviceChangeIsHeldAsAnInterruption() = test {
        stubServer()
        val d = dictation()
        recording(d)
        recorder.onSourceFailed?.invoke()
        assertTrue(d.isInterrupted)
        assertEquals(listOf(DictationController.DEVICE_CHANGE_MESSAGE), toasts)
    }

    @Test
    fun stopAndSaveDuringAHoldFinalizes() = test {
        stubServer()
        val d = dictation()
        recording(d)
        d.systemInterruptionBegan()
        d.stop()
        assertFalse(d.isInterrupted)
        assertTrue(platform.events.contains("withdraw RECORDING_PAUSED"))
        assertTrue(eventually { heard.finished.isNotEmpty() })
    }

    // Limits, fatal answers, the file's end, sign-out

    @Test
    fun reachingTheRecordingsLimitStopsAndFinalizesWhatTheServerHolds() = test {
        stubServer()
        val d = dictation()
        recording(d)
        recorder.onLimit?.invoke(ChunkUploader.LONGEST_RECORDING_MESSAGE)
        assertEquals(DictationController.State.FINALIZING, d.state)
        assertTrue(toasts.contains(ChunkUploader.LONGEST_RECORDING_MESSAGE))
        assertTrue(platform.events.contains("sound.error"))
        assertTrue(eventually { heard.finished.isNotEmpty() })
        assertTrue(calls.contains("POST /api/drafts/streaming/d1/finalize"))
    }

    // #755: the server refused the dictation's audio.
    @Test
    fun aRefusedDictationStopsAtOnceInTheServersWords() = test {
        val words = "You have several recordings that are not finished. Save, finish or discard one of them, then start a new one."
        stubServer()
        val d = dictation()
        recording(d)
        recorder.outcome = UploadOutcome(produced = 1, stored = 0, failed = listOf(0), refusal = words)
        recorder.onRefused?.invoke()
        assertEquals(DictationController.State.FINALIZING, d.state)
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(words to false), heard.failures)
        assertTrue(platform.events.toString(), platform.events.contains("post RECORDING_STOPPED: $words"))
        assertFalse(calls.any { it.endsWith("/finalize") || it.endsWith("/discard") })
    }

    @Test
    fun aRecordingTakenOverElsewhereEndsFromTheStream() = test {
        stubServer()
        val d = dictation()
        recording(d)
        streams.push(RecordingDevice.TAKEN_OVER_CODE, """{"message":"taken over"}""")
        assertTrue(eventually { d.state == DictationController.State.ERROR })
        assertEquals(listOf<Pair<String?, Boolean>>(RecordingDevice.TAKEN_OVER_MESSAGE to false), heard.failures)
        assertTrue("its last piece is sent, too", recorder.calls.contains("leave") && !recorder.calls.contains("cancel"))
        assertTrue(eventually { recorder.letGone == listOf("d1") })
        assertTrue(platform.events.containsAll(listOf("deactivate", "sound.error", "post RECORDING_STOPPED: ${RecordingDevice.TAKEN_OVER_MESSAGE}")))
        assertNull(platform.recording)
        assertEquals(1, elsewhere)
        assertFalse(calls.any { it.endsWith("/finalize") || it.endsWith("/discard") })
    }

    @Test
    fun aFatalUploadEndsTheRecording() = test {
        stubServer()
        val d = dictation()
        recording(d)
        recorder.onFatal?.invoke("The recording could not be read.")
        assertEquals(DictationController.State.ERROR, d.state)
        assertEquals(listOf<Pair<String?, Boolean>>("The recording could not be read." to false), heard.failures)
        assertTrue(recorder.forgotten.isEmpty())
        assertEquals("it is still this form's", 0, elsewhere)
        delay(30)
        assertFalse(calls.any { it.endsWith("/finalize") })
    }

    @Test
    fun theDebugFilesEndStopsAndFinalizes() = test {
        stubServer()
        val d = dictation()
        recording(d)
        recorder.onSourceEnded?.invoke()
        assertTrue(eventually { heard.finished.isNotEmpty() })
    }

    @Test
    fun signOutStopsEverythingAtOnce() = test {
        stubServer()
        val d = dictation()
        recording(d)
        d.cancel()
        assertEquals(DictationController.State.IDLE, d.state)
        assertTrue(recorder.calls.contains("cancel"))
        assertEquals(listOf("activate", "deactivate", "withdraw RECORDING_PAUSED"), platform.events)
        assertNull(platform.recording)
        delay(50)
        assertFalse(calls.any { it.endsWith("/finalize") || it.endsWith("/discard") || it.endsWith("/release") })
        assertTrue("the form is gone: it hears nothing", heard.failures.isEmpty())
    }

    @Test
    fun itIsARecordingInProgressFromItsFirstChunkToItsTranscript() = test {
        stubServer(status = { json(200, finalizing) })
        val d = dictation()
        d.start(null, "private", "chat", permissions)
        assertTrue("not while starting", platform.inProgress.isEmpty())
        assertTrue(eventually { d.state == DictationController.State.RECORDING })
        assertEquals(listOf(true), platform.inProgress)
        d.stop()
        assertTrue(eventually { calls.contains("POST /api/drafts/streaming/d1/finalize") })
        assertEquals("still while finalizing", listOf(true), platform.inProgress)
        streams.push("all_complete", """{"content":"done"}""")
        assertTrue(eventually { platform.inProgress == listOf(true, false) })
    }

    @Test
    fun saveAudioWritesTheChunksAsOneFile() = test {
        stubServer()
        val dir = Files.createTempDirectory("share").toFile()
        try {
            val d = dictation()
            recording(d)
            assertNull("nothing recorded yet", d.writeRecordingFile(dir))
            platform.observer!!(RecordedChunk(0, byteArrayOf(1, 2, 3), 15.0))
            platform.observer!!(RecordedChunk(1, byteArrayOf(4, 5), 3.0))
            assertTrue(d.hasRecording)
            val file = d.writeRecordingFile(dir)!!
            assertEquals(File(dir, "loore-dictation.m4a"), file)
            assertEquals(listOf<Byte>(1, 2, 3, 4, 5), file.readBytes().toList())
            // Review 4, finding 3: the copy is a private file that grows as it is recorded, not memory.
            val copies = platform.savedAudioDir.listFiles()!!.toList()
            assertEquals(1, copies.size)
            assertEquals(5L, copies[0].length())
            // A new recording starts without the old one's audio, and the old copy is gone.
            d.cancel()
            assertTrue(platform.savedAudioDir.listFiles().isNullOrEmpty())
            recording(d)
            assertFalse(d.hasRecording)
            platform.observer!!(RecordedChunk(0, byteArrayOf(9), 15.0))
            // The form goes away: its copy goes with it.
            d.leave()
            assertTrue(platform.savedAudioDir.listFiles().isNullOrEmpty())
            assertFalse(d.hasRecording)
        } finally {
            dir.deleteRecursively()
        }
    }
}

/**
 * `DictationController.leave()`: the writing form went away for good (port
 * of `DictationLeaveTests`). The real controller and recorder, a source the
 * test feeds as the microphone, a stubbed server and a test upload queue.
 */
class DictationLeaveTest : StubbedAppTest() {
    private val root: File = Files.createTempDirectory("dictation").toFile()
    /** Chunks the server stored (written on the server's thread). */
    private val stored = java.util.concurrent.CopyOnWriteArrayList<String>()

    /** The recordings the queue released, once all of them was sent. */
    private val released = mutableListOf<String>()

    @Volatile
    private var initDelayMs = 0L
    private val sources = mutableListOf<FeedSource>()
    private val streams = mutableListOf<String>()

    private val uploader = ChunkUploader(root, "KEY", scope).apply {
        retryDelay = { 1L }
        transport = { r ->
            val (status, body) = app.api.uploadBytes(r.url, r.contentType, r.body)
            ChunkUploader.UploadAnswer(status, body)
        }
        release = { released += it; true }
    }

    private val platform = FakeDictationPlatform {
        VoiceRecorder(uploader, scope, { FeedSource().also { sources += it } }, { FrameEncoder() })
    }

    init {
        backend.stub { r ->
            when (r.call) {
                "POST /api/drafts/streaming/init" -> {
                    if (initDelayMs > 0) Thread.sleep(initDelayMs)
                    json(200, """{"session_id":"d1","draft_id":5}""")
                }
                "GET /api/drafts/streaming/d1/status" ->
                    json(200, """{"session_id":"d1","streaming_status":"completed","content":"hello","chunks":[]}""")
                "POST /api/drafts/streaming/d1/audio-chunk" -> {
                    stored += "d1"
                    json(202, "{}")
                }
                else -> json(200, "{}")
            }
        }
    }

    @After
    fun removeRoot() {
        root.deleteRecursively()
    }

    private class FeedSource : PcmSource {
        override var onBuffer: ((ShortArray, Int) -> Unit)? = null
        override var onEnd: (() -> Unit)? = null
        override var onFailure: ((String) -> Unit)? = null
        override fun start() = Unit
        override fun pause() = Unit
        override fun resume() = Unit
        override fun stop() = Unit

        /** [seconds] of samples, in 20 ms buffers. */
        fun feed(seconds: Double) {
            val buffer = ShortArray(960) { 1000 }
            repeat((seconds * 50).toInt()) { onBuffer?.invoke(buffer, buffer.size) }
        }
    }

    /** One stand-in frame per 1024 samples (the real encoder needs a device). */
    private class FrameEncoder : AacEncoder {
        private var held = 0
        override val failed = false
        override fun encode(pcm: ShortArray, count: Int): List<ByteArray> {
            held += count
            val out = mutableListOf<ByteArray>()
            while (held >= 1024) {
                held -= 1024
                out += ByteArray(100) { 7 }
            }
            return out
        }

        override fun drain(): List<ByteArray> = if (held > 0) listOf(ByteArray(50)).also { held = 0 } else emptyList()
        override fun release() = Unit
    }

    private val silentStream = DictationController.StreamOpener { path, _, _, _ ->
        streams += path
        flow<SseMessage> { awaitCancellation() }
    }

    private var ended = 0

    private fun start(): DictationController {
        val d = DictationController(
            app, platform, scope, silentStream,
            DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0),
        )
        d.callbacks = DictationController.Callbacks(failed = { message, _ -> if (message == null) ended += 1 })
        d.start(null, "private", "chat", FakePermissions())
        return d
    }

    private suspend fun recorded(d: DictationController, seconds: Double) {
        assertTrue("recording", eventually { d.state == DictationController.State.RECORDING })
        sources.last().feed(seconds)
        assertTrue(eventually { d.snapshot.value.elapsed >= seconds - 0.05 })
    }

    @Test
    fun leavingWhileRecordingKeepsTheRecordingAndReleasesIt() = test {
        val d = start()
        recorded(d, 2.5)

        val left = d.leave()
        assertEquals("capture stops at once", DictationController.State.IDLE, d.state)
        assertEquals("the form hears it ended", 1, ended)
        assertNull(platform.recording)
        assertEquals(RecordingLeft.Stored("d1"), left!!.await())

        assertEquals(listOf("d1"), stored.toList())
        assertEquals(listOf("d1"), released)
        assertFalse(calls.any { it.endsWith("/finalize") || it.endsWith("/discard") })
    }

    /** Review 4, finding 4: a 401 mid-dictation keeps the segment not yet cut for the same account, as Voice does. */
    @Test
    fun aSignOutThePersonDidNotAskForKeepsTheLastSegmentQueued() = test {
        uploader.resumePending(5)
        val d = start()
        recorded(d, 2.5)
        assertTrue("nothing cut yet: the 15 s segment is still in the writer", stored.isEmpty())
        // The order of a 401: the queue is held first, then the audio center signs the dictation out.
        uploader.hold()
        d.signedOut()
        assertEquals(DictationController.State.IDLE, d.state)
        assertTrue(eventually { File(root, "d1").listFiles()?.any { it.name.endsWith(".body") } == true })
        assertTrue("kept for the account it was recorded under", uploader.holdsUnsentAudio(5))
        assertTrue("nothing uploads while signed out", stored.isEmpty())
        uploader.resumePending(5)
        assertTrue("it uploads when the same account signs in again", eventually { stored.isNotEmpty() })
    }

    @Test
    fun aSignOutWhileFinalizingStopsAtOnce() = test {
        val d = start()
        recorded(d, 2.5)
        d.stop()
        assertTrue(eventually { d.state != DictationController.State.RECORDING })
        d.signedOut()
        assertEquals(DictationController.State.IDLE, d.state)
    }

    @Test
    fun leavingAShortAccidentalRecordingDiscardsIt() = test {
        val d = start()
        recorded(d, 0.5)

        assertEquals(RecordingLeft.Empty("d1"), d.leave()!!.await())
        assertTrue(eventually { calls.contains("DELETE /api/drafts/streaming/d1/discard") })
        assertTrue(stored.isEmpty() && released.isEmpty())
    }

    /** The form closed while the session was being made: no recording starts, and the session made for it is discarded. */
    @Test
    fun leavingWhileStartingDiscardsTheNewSession() = test {
        initDelayMs = 500
        val d = start()
        assertTrue(eventually { calls.contains("POST /api/drafts/streaming/init") || d.state != DictationController.State.INITIALIZING })
        assertEquals(DictationController.State.INITIALIZING, d.state)

        assertNull(d.leave())
        assertEquals(DictationController.State.IDLE, d.state)
        assertEquals(1, ended)

        assertTrue(eventually { calls.contains("DELETE /api/drafts/streaming/d1/discard") })
        delay(300)
        assertEquals("no recording started", DictationController.State.IDLE, d.state)
        assertTrue(stored.isEmpty())
        assertTrue(sources.isEmpty())
        assertTrue(streams.isEmpty())
    }

    /** A Stop already on its way finishes: finalize, then the transcript. */
    @Test
    fun leavingWhileFinalizingLetsTheStopFinish() = test {
        val d = start()
        var transcript: String? = null
        d.callbacks.finished = { _, content -> transcript = content }
        recorded(d, 0.5)
        d.stop()
        assertEquals(DictationController.State.FINALIZING, d.state)

        assertNull(d.leave())
        assertEquals(DictationController.State.FINALIZING, d.state)

        assertTrue(eventually { transcript == "hello" })
        assertTrue(calls.contains("POST /api/drafts/streaming/d1/finalize"))
        assertFalse(calls.any { it.endsWith("/discard") })
        assertTrue(released.isEmpty())
    }

    @Test
    fun leavingAnIdleFormDoesNothing() = test {
        val d = DictationController(app, platform, scope, silentStream)
        assertNull(d.leave())
        assertEquals(DictationController.State.IDLE, d.state)
        assertTrue(calls.isEmpty())
    }
}

/** The transcription stream's events and reconnects (`RecordingLimitsTests`, `SSETests`). */
class TranscriptionStreamTest : StubbedAppTest() {
    @Test
    fun aChunkErrorCarriesTheCode() {
        val kept = TranscriptionStreamEvent.from(
            SseEvent("chunk_error", """{"chunk_index":480,"error":"Saved as audio","status":"failed","code":"recording_too_long"}"""),
        )
        assertEquals(TranscriptionStreamEvent.ChunkError(480, "Saved as audio", "recording_too_long"), kept)
        // A failure carries no code (and an older server sends none).
        val failed = TranscriptionStreamEvent.from(
            SseEvent("chunk_error", """{"chunk_index":3,"error":"Transcription failed","status":"failed"}"""),
        )
        assertEquals(TranscriptionStreamEvent.ChunkError(3, "Transcription failed", null), failed)
        assertEquals(
            TranscriptionStreamEvent.ContentUpdate("so far", 2),
            TranscriptionStreamEvent.from(SseEvent("content_update", """{"content":"so far","completed_chunks":2}""")),
        )
        assertEquals(
            TranscriptionStreamEvent.AllComplete(content = "all of it", draftId = 5),
            TranscriptionStreamEvent.from(SseEvent("all_complete", """{"content":"all of it","draft_id":5}""")),
        )
    }

    /**
     * The server ends one transcription-stream connection after two hours
     * with `close`, recording or not. The dictation reconnects from its last
     * chunk, so a recording past two hours still gets its live text and the
     * two-hour `chunk_error`.
     */
    @Test
    fun theDictationStreamContinuesAfterTheServersTwoHourClose() = test {
        val connection = java.util.concurrent.atomic.AtomicInteger()
        backend.stub {
            val body = if (connection.incrementAndGet() == 1) {
                "event: chunk_complete\ndata: {\"chunk_index\": 479, \"text\": \"hi\", \"status\": \"completed\"}\n\n" +
                    "event: close\ndata: {\"message\": \"Connection timeout\"}\n\n"
            } else {
                "event: chunk_error\ndata: {\"chunk_index\": 480, \"error\": \"Saved as audio\", \"status\": \"failed\", \"code\": \"recording_too_long\"}\n\n" +
                    "event: all_complete\ndata: {\"content\": \"hi\"}\n\n"
            }
            MockResponse().setResponseCode(200).setHeader("Content-Type", "text/event-stream").setBody(body)
        }
        val options = DictationController.STREAM_OPTIONS
        assertFalse(options.terminalEvents.contains("close"))
        assertTrue(options.terminalEvents.contains("all_complete"))
        assertTrue(options.terminalEvents.contains(RecordingDevice.TAKEN_OVER_CODE))
        assertEquals(45_000, options.stallTimeoutMs)
        assertEquals(3_000, options.reconnectDelayMs)
        assertEquals(20, options.maxReconnects)

        val tracker = LastChunkTracker()
        val events = mutableListOf<String>()
        SseClient(app.api).subscribe(
            "/api/sse/drafts/s/transcription-stream", emptyList(), options.copy(reconnectDelayMs = 50), tracker::resumeQuery,
        ).collect { message ->
            if (message is SseMessage.Event) {
                tracker.observe(message.event)
                events += message.event.event
            }
        }
        assertEquals(listOf("chunk_complete", "close", "chunk_error", "all_complete"), events)
        assertEquals(2, backend.seen.size)
        assertEquals("last_chunk=479", backend.seen[1].query)
    }
}
