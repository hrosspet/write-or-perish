package org.loore.app

import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.emptyFlow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.voice.VoiceScreen
import org.loore.app.feature.voice.VoiceScreenContent
import org.loore.app.feature.voice.VoiceScreenState
import org.loore.core.call.CallAlone
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.QueueChapter
import org.loore.core.audio.QueueEngine
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.audio.UploadOutcome
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodePrefetch
import org.loore.core.feature.ToolApproval
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.LLMStatus
import org.loore.core.model.Plan
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.SseMessage
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.text.LooreDateFormat
import org.loore.core.voice.ApprovalAnnouncement
import org.loore.core.voice.GleanStartResponse
import org.loore.core.voice.InterruptedDraft
import org.loore.core.voice.LocalNotice
import org.loore.core.voice.SpokenRefusal
import org.loore.core.voice.StreamingClaimResponse
import org.loore.core.voice.StreamingInitResponse
import org.loore.core.voice.StreamingSessionStatus
import org.loore.core.voice.TTSStatus
import org.loore.core.voice.TTSTriggerOutcome
import org.loore.core.voice.VoiceAIBlock
import org.loore.core.voice.VoiceApprovals
import org.loore.core.voice.VoiceAudio
import org.loore.core.voice.VoiceAvailability
import org.loore.core.voice.VoiceBackend
import org.loore.core.voice.VoiceNotices
import org.loore.core.voice.VoiceQueue
import org.loore.core.voice.VoiceRecording
import org.loore.core.voice.VoiceScreenChecks
import org.loore.core.voice.VoiceScreenHost
import org.loore.core.voice.VoiceScreenModel
import org.loore.core.voice.VoiceSessionResponse
import org.loore.core.voice.VoiceTurnController
import org.loore.core.voice.VoiceTurnController.State
import org.robolectric.annotation.GraphicsMode
import java.time.Instant

/**
 * The Voice screen under Robolectric (no emulator, no audio, no network):
 * each phase's texts and controls, drawn from a given state, and the screen
 * wired to its model. These check structure and texts, not how it looks.
 */
@RunWith(AndroidJUnit4::class)
@Config(qualifiers = "w411dp-h891dp")
class VoiceScreenTest {
    @get:Rule
    val compose = createComposeRule()

    // Inert stand-ins: nothing here records, plays or reaches a server.

    private class Backend : VoiceBackend {
        private fun offline(): Nothing = throw ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline")
        val inits = mutableListOf<Int?>()
        override suspend fun startSession(parentId: Int?, aiUsage: String): StreamingInitResponse {
            inits += parentId
            offline()
        }
        override suspend fun claimSession(sessionId: String): StreamingClaimResponse = offline()
        override fun uploadUrl(sessionId: String) = "/api/drafts/streaming/$sessionId/audio-chunk"
        override suspend fun finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?, gaveWay: Boolean) = offline()
        override suspend fun sessionStatus(sessionId: String): StreamingSessionStatus = offline()
        override suspend fun legacyVoice(content: String, model: String?, aiUsage: String?, parentId: Int?, sessionId: String?, entry: String?): VoiceSessionResponse = offline()
        override suspend fun llmStatus(nodeId: Int): LLMStatus = offline()
        override suspend fun startGlean(nodeId: Int, source: String?): GleanStartResponse = offline()
        override suspend fun requestTTS(nodeId: Int): TTSTriggerOutcome = offline()
        override suspend fun ttsStatus(nodeId: Int): TTSStatus = offline()
        override fun ttsStream(nodeId: Int, lastChunk: Int?): Flow<SseMessage> = emptyFlow()
        override suspend fun discard(sessionId: String) = Unit
        override suspend fun release(sessionId: String) = Unit
        override suspend fun pendingApprovals(nodeId: Int): List<ToolApproval> = emptyList()
        override suspend fun approvalAnnouncement(nodeId: Int) = ApprovalAnnouncement(0)
        override suspend fun timingClock(): Double = offline()
        override suspend fun postTiming(nodeId: Int, marks: Map<String, Double>, offsetMs: Double, rttMs: Double) = Unit
    }

    private class Recorder : VoiceRecording {
        override val elapsed = 0.0
        override var onSourceEnded: (() -> Unit)? = null
        override var onFatal: ((String) -> Unit)? = null
        override var onLimit: ((String) -> Unit)? = null
        override var onSourceFailed: (() -> Unit)? = null
        override fun start(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) = Unit
        override fun startHoldingChunks(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) = Unit
        override fun releaseHeldChunks(firstChunkIndex: Int) = Unit
        override var storeOnly = false
        override fun cut() = 0
        override fun pause() = Unit
        override fun resume() = Unit
        override fun interrupt() = Unit
        override suspend fun stop() = UploadOutcome(produced = 0, stored = 0, failed = emptyList())
        override fun cancel() = Unit
        override fun leave(release: suspend (String) -> Unit, discard: suspend (String) -> Unit): Deferred<RecordingLeft> =
            CompletableDeferred(RecordingLeft.Nothing)
        override fun forget(sessionId: String) = Unit
    }

    private class Queue : VoiceQueue {
        override val hasAudio = false
        override val entryCount = 0
        override val isPlaying = false
        override val waitingForChunks = false
        override var generatingTTS = false
        override fun loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: () -> Unit) = Unit
        override fun append(url: String, duration: Double?, chapterTitle: String?) = true
        override fun renameChapter(chunkIndex: Int, title: String) = Unit
        override fun stop() = Unit
        override fun close() = Unit
    }

    private class Audio : VoiceAudio {
        override val queue: VoiceQueue = Queue()
        override fun activateForRecording() = Unit
        override fun activateForLive() = Unit
        override fun activateForReply() = Unit
        override fun reactivate() = Unit
        override fun switchToPlayback() = Unit
        override fun deactivate() = Unit
        override fun startCue() = Unit
        override fun stopCue() = Unit
        override fun keepAwake() = Unit
        override fun playErrorSound() = Unit
        override suspend fun speak(refusal: SpokenRefusal) = Unit
        override fun stopSpeaking() = Unit
        override fun playInterruptionAlert() = Unit
        override fun playLongRecordingWarning() = Unit
        override fun refreshNowPlaying() = Unit
        override fun voiceConversationEnded() = Unit
        override fun announcementQueued(nodeId: Int, url: String) = Unit
    }

    private class Notices : VoiceNotices {
        override fun toast(text: String, duration: Double) = 0
        override fun lastingToast(text: String) = Unit
        override fun dismissToast(id: Int) = Unit
        override fun notify(notice: LocalNotice, body: String?) = Unit
        override fun withdraw(notice: LocalNotice) = Unit
        override fun spendCapped() = Unit
    }

    private class Engine : QueueEngine {
        override var listener: QueueEngine.Listener? = null
        override fun load(urls: List<String>, index: Int, offset: Double) = Unit
        override fun add(url: String) = Unit
        override fun removeAt(index: Int) = Unit
        override fun seek(index: Int, offset: Double) = Unit
        override fun play(rate: Float) = Unit
        override fun pause() = Unit
        override fun setRate(rate: Float) = Unit
        override fun clear() = Unit
        override fun position(): Pair<Int, Double>? = null
    }

    private class Checks(var drafts: List<InterruptedDraft> = emptyList()) : VoiceScreenChecks {
        override suspend fun availability(threadId: Int): VoiceAvailability? = null
        override suspend fun interruptedDrafts() = drafts
        override suspend fun discard(sessionId: String) = Unit
    }

    private class Host : VoiceScreenHost {
        val visible = mutableListOf<Boolean>()
        override suspend fun ensureMicrophone() = true
        override suspend fun requestNotificationPermission() = Unit
        override fun voiceScreenVisible(visible: Boolean) {
            this.visible += visible
        }
        override fun forgetLocalChunks(sessionId: String) = Unit
        override suspend fun awaitAbandonedReleased() = Unit
        override val waiting = MutableStateFlow(emptyList<UnopenedRecordings.Waiting>())
        override fun discardWaiting(name: String) {
            waiting.value = waiting.value.filter { it.name != name }
        }
    }

    private val backend = Backend()
    private val player = ChunkQueue(Engine())

    private fun model(checks: Checks = Checks(), user: CurrentUser = USER, host: Host = Host()): VoiceScreenModel {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(user)
        val voice = VoiceTurnController(backend, Recorder(), Audio(), Notices(), scope).apply { aiUsage = { "chat" } }
        return VoiceScreenModel(
            app, voice, VoiceApprovals(api, voice, scope), checks, player, host,
            NodePrefetch(scope, fetch = { error("not fetched in this test") }), scope, parentId = null, resumeLLMId = null,
        )
    }

    private fun state(
        turn: VoiceTurnController.Snapshot = VoiceTurnController.Snapshot(),
        screen: VoiceScreenModel.ScreenState = VoiceScreenModel.ScreenState(recoveryChecked = true, availabilityChecked = true),
        aiBlock: VoiceAIBlock? = null,
        online: Boolean = true,
        glean: Boolean = false,
        player: ChunkQueue.Snapshot = ChunkQueue.Snapshot(),
        chapterStarts: List<Double> = emptyList(),
    ) = VoiceScreenState(
        turn = turn, screen = screen, aiBlock = aiBlock, online = online, showsGleanButton = glean, canGlean = glean,
        gleanLabel = "Glean", gleanHint = "Find today's tweets worth your time, from what you have said so far",
        player = player, chapterStarts = chapterStarts,
    )

    private fun show(state: VoiceScreenState, model: VoiceScreenModel = model()) {
        compose.setContent { LooreTheme(ThemeChoice.DARK) { VoiceScreenContent(state, model, level = 0.5f) } }
    }

    @Test
    fun theScreenStaysBlankUntilItsChecksAnswered() {
        show(state(screen = VoiceScreenModel.ScreenState()))
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
        compose.onNodeWithTag("voice.textMode").assertIsDisplayed()
    }

    @Test
    fun ready() {
        show(state())
        compose.onNodeWithText("What's on your mind?").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertIsDisplayed().assertIsEnabled()
        compose.onNodeWithText("Text Mode").assertIsDisplayed()
        compose.onNodeWithTag("voice.elapsed").assertDoesNotExist()
        compose.onNodeWithTag("voice.offline").assertDoesNotExist()
    }

    /** After a live conversation: Record is there, Loore notes things down, and its short text comes. */
    @Test
    fun theQuietEndOfALiveConversation() {
        var turn by mutableStateOf(VoiceTurnController.Snapshot(closing = VoiceTurnController.Closing.NOTING))
        val model = model()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                VoiceScreenContent(state(turn = turn), model, level = 0f, proposal = { _, node, _ -> Text("proposal of $node") })
            }
        }
        compose.onNodeWithText("Loore is noting this down.").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertIsDisplayed().assertIsEnabled()

        // Its words are spoken when they come: until then the screen is the same.
        compose.runOnIdle { turn = VoiceTurnController.Snapshot(state = State.AWAITING_AUDIO, closing = VoiceTurnController.Closing.NOTING) }
        compose.onNodeWithText("Loore is noting this down.").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertIsDisplayed().assertIsEnabled()
        compose.onNodeWithText("Thinking...").assertDoesNotExist()
        compose.onNodeWithText("What's on your mind?").assertDoesNotExist()

        val text = "The question about the garden is still open."
        compose.runOnIdle {
            turn = VoiceTurnController.Snapshot(closing = VoiceTurnController.Closing.SAID, replyContent = text, lastReplyNodeId = 101)
        }
        compose.onNodeWithText("Loore is noting this down.").assertDoesNotExist()
        compose.onNodeWithText(text).assertIsDisplayed()
        compose.onNodeWithText("proposal of 101").assertDoesNotExist()
        compose.onNodeWithTag("voice.record").assertIsDisplayed()

        compose.runOnIdle { turn = turn.copy(replyContent = "$text\n\n### New Tasks\n- [ ] Water the beans") }
        compose.onNodeWithText(text).assertIsDisplayed()
        compose.onNodeWithText("proposal of 101").assertExists()

        compose.runOnIdle { turn = VoiceTurnController.Snapshot() }
        compose.onNodeWithText("What's on your mind?").assertIsDisplayed()
    }

    /** From the press on Stop on; Record opens when the server has the last words. */
    @Test
    fun stopAfterAnAnswerShowsTheReadyScreenAtOnce() {
        var turn by mutableStateOf(VoiceTurnController.Snapshot(state = State.STOPPING, isLive = true, closes = true))
        val model = model()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                VoiceScreenContent(state(turn = turn), model, level = 0f, live = { _, question -> Text("live: $question") })
            }
        }
        for (state in listOf(State.STOPPING, State.TRANSCRIBING)) {
            compose.runOnIdle { turn = turn.copy(state = state) }
            compose.onNodeWithText("Loore is noting this down.").assertIsDisplayed()
            compose.onNodeWithTag("voice.record").assertIsDisplayed().assertIsNotEnabled()
            compose.onNodeWithTag("voice.stop").assertDoesNotExist()
            compose.onNodeWithText("Thinking...").assertDoesNotExist()
            compose.onNodeWithText("live:", substring = true).assertDoesNotExist()
        }
    }

    /** On a page that is longer than the screen the words begin under the "Text Mode" button. */
    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun longClosingWordsBeginBelowTextMode() {
        val text = List(80) { "The question about the garden is still open." }.joinToString(" ")
        show(state(turn = VoiceTurnController.Snapshot(closing = VoiceTurnController.Closing.SAID, replyContent = text, lastReplyNodeId = 101)))
        val words = compose.onNodeWithTag("voice.closing.text").getUnclippedBoundsInRoot()
        val button = compose.onNodeWithTag("voice.textMode").getUnclippedBoundsInRoot()
        assertTrue("words from ${words.top}, the button to ${button.bottom}", words.top >= button.bottom + 16.dp)
        assertTrue("longer than the screen: ${words.bottom}", words.bottom > compose.onNodeWithTag("voice.screen").getUnclippedBoundsInRoot().bottom)
    }

    /** While the closing words are spoken: a reply's controls, the words, and that Loore goes on noting. */
    @Test
    fun theClosingWordsWhileTheyAreSpoken() {
        show(
            state(
                turn = VoiceTurnController.Snapshot(
                    state = State.PLAYING, closing = VoiceTurnController.Closing.NOTING, replyContent = "Sleep well.", lastReplyNodeId = 101,
                ),
                player = ChunkQueue.Snapshot(loaded = true, playing = true, time = 1.0, total = 2.0),
            ),
        )
        compose.onNodeWithTag("voice.playPause").assertExists()
        compose.onNodeWithText("Sleep well.").assertExists()
        compose.onNodeWithText("Loore is noting this down.").assertExists()
        compose.onNodeWithTag("voice.continue").assertExists()
    }

    @Test
    fun readyOfflineWithAnErrorAndALongThread() {
        show(state(turn = VoiceTurnController.Snapshot(hasError = true, lengthNotice = true), online = false))
        compose.onNodeWithText("You're offline").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertIsNotEnabled()
        compose.onNodeWithTag("voice.errorDot").assertExists()
        compose.onNodeWithTag("voice.threadLengthNotice").assertIsDisplayed()
    }

    @Test
    fun aWaitingChangeTurnsRecordOffWithItsLine() {
        val waiting = listOf(ToolApproval(id = 31, turnNodeId = 101, title = "Change your Memory"))
        show(state(turn = VoiceTurnController.Snapshot(waitingApprovals = waiting)))
        compose.onNodeWithTag("voice.record").assertIsNotEnabled()
        compose.onNodeWithText("A change to your data waits for your approval", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Review", substring = true).assertIsDisplayed()
    }

    @Test
    fun recording() {
        show(state(turn = VoiceTurnController.Snapshot(state = State.RECORDING, elapsed = 42.0)))
        compose.onNodeWithTag("voice.elapsed").assertIsDisplayed()
        compose.onNodeWithText("00:42").assertIsDisplayed()
        compose.onNodeWithTag("voice.stop").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
    }

    /** An account that speaks live has its own screen while it records, and only then. */
    @Test
    fun aLiveRecordingHasItsOwnScreen() {
        var turn by mutableStateOf(VoiceTurnController.Snapshot())
        val model = model()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                VoiceScreenContent(state(turn = turn), model, level = 0.5f, live = { _, question -> Text("live: $question") })
            }
        }
        compose.onNodeWithTag("voice.record").assertIsDisplayed()
        compose.onNodeWithText("live: What's on your mind?").assertDoesNotExist()
        for (now in listOf(
            VoiceTurnController.Snapshot(state = State.RECORDING, isLive = true),
            VoiceTurnController.Snapshot(state = State.STOPPING, isLive = true),
            VoiceTurnController.Snapshot(state = State.RECORDING, alone = CallAlone.LOST),
        )) {
            compose.runOnIdle { turn = now }
            compose.onNodeWithText("live: What's on your mind?").assertIsDisplayed()
            compose.onNodeWithTag("voice.elapsed").assertDoesNotExist()
        }
        compose.runOnIdle { turn = VoiceTurnController.Snapshot(state = State.RECORDING, elapsed = 42.0) }
        compose.onNodeWithText("live: What's on your mind?").assertDoesNotExist()
        compose.onNodeWithTag("voice.elapsed").assertIsDisplayed()
    }

    @Test
    fun recordingPausedByAnInterruption() {
        show(state(turn = VoiceTurnController.Snapshot(state = State.RECORDING, elapsed = 61.0, isPaused = true, isInterrupted = true)))
        compose.onNodeWithText("01:01 · paused").assertIsDisplayed()
        compose.onNodeWithTag("voice.resume").assertIsDisplayed()
        compose.onNodeWithTag("voice.stop").assertDoesNotExist()
        compose.onNodeWithText(
            "Recording paused — another app took the microphone. Everything up to the interruption is saved.",
        ).assertIsDisplayed()
    }

    @Test
    fun processing() {
        show(state(turn = VoiceTurnController.Snapshot(state = State.AWAITING_AUDIO)))
        compose.onNodeWithText("Thinking...").assertIsDisplayed()
        compose.onNodeWithTag("voice.cancel").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
    }

    @Test
    fun playbackWithChaptersAndContinue() {
        val chapters = listOf(QueueChapter("On it, looking that up", 0, 0.0), QueueChapter("The answer", 1, 60.0))
        show(
            state(
                turn = VoiceTurnController.Snapshot(state = State.PLAYING, lastReplyNodeId = 101),
                player = ChunkQueue.Snapshot(loaded = true, playing = true, generating = true, time = 65.0, total = 125.0, chapters = chapters, chapterIndex = 1),
                chapterStarts = listOf(0.0, 60.0),
            ),
        )
        compose.onNodeWithTag("voice.playPause").assertIsDisplayed()
        compose.onNodeWithText("1:05").assertIsDisplayed()
        compose.onNodeWithText("2:05").assertIsDisplayed()
        compose.onNodeWithTag("voice.progress").assertIsDisplayed()
        compose.onNodeWithText("I").assertIsDisplayed()
        compose.onNodeWithText("II").assertIsDisplayed()
        compose.onNodeWithText("The answer").assertIsDisplayed()
        compose.onNodeWithTag("voice.continue").assertIsDisplayed().assertIsEnabled()
    }

    @Test
    fun playbackAtTheThreadsLimitOffersANewThread() {
        show(state(turn = VoiceTurnController.Snapshot(state = State.DONE, aiBlock = VoiceAIBlock.threadTooLong())))
        compose.onNodeWithTag("voice.continue").assertDoesNotExist()
        compose.onNodeWithText("Start a new thread").assertIsDisplayed()
        compose.onNodeWithText("Back to the thread").assertDoesNotExist()
    }

    @Test
    fun theGleanPillInAGleanConversation() {
        show(state(glean = true))
        compose.onNodeWithTag("voice.glean").assertIsDisplayed().assertIsEnabled()
        compose.onNodeWithText("Glean").assertIsDisplayed()
    }

    @Test
    fun theAIBlockForTheAccount() {
        show(state(aiBlock = VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT)))
        compose.onNodeWithText("Voice mode needs AI").assertIsDisplayed()
        compose.onNodeWithText(VoiceAIBlock.ACCOUNT_BODY).assertIsDisplayed()
        compose.onNodeWithText("Account settings").assertIsDisplayed()
        compose.onNodeWithText("Back to the thread").assertDoesNotExist()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
    }

    @Test
    fun theThreadTooLongBlock() {
        show(state(aiBlock = VoiceAIBlock.threadTooLong()))
        compose.onNodeWithText("This thread is too long").assertIsDisplayed()
        compose.onNodeWithText("Start a new thread").assertIsDisplayed()
    }

    @Test
    fun theRecoveryBanner() {
        val draft = InterruptedDraft(id = 3, sessionId = "old", label = null, chunkCount = 4, streamingMimeType = "audio/mp4")
        show(state(screen = VoiceScreenModel.ScreenState(interrupted = draft, recoveryChecked = true, availabilityChecked = true)))
        compose.onNodeWithText("Unfinished Voice recording").assertIsDisplayed()
        compose.onNodeWithText("Continue recording").assertIsDisplayed()
        compose.onNodeWithText("Discard").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
    }

    /** What was said without a recording on the server is shown below Record until it is sent or discarded. */
    @Test
    fun theWordsThatWaitOnThisPhone() {
        val at = Instant.parse("2026-12-29T22:41:00Z")
        val host = Host()
        host.waiting.value = listOf(
            UnopenedRecordings.Waiting("one", USER.id, at, 12.0),
            UnopenedRecordings.Waiting("of another account", USER.id + 1, at, 33.0),
            UnopenedRecordings.Waiting("two", USER.id, at, 75.0, refusal = "A change waits for your approval."),
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { VoiceScreen(model(host = host), MutableStateFlow(0f)) } }
        compose.waitForIdle()
        compose.onNodeWithTag("voice.record").assertIsDisplayed()
        compose.onAllNodesWithText("What you said is kept on this phone").assertCountEquals(2)
        compose.onNodeWithText("${LooreDateFormat.dateTime(at)} · 00:12").assertExists()
        compose.onNodeWithText("It is sent when Loore can be reached.").assertExists()
        compose.onNodeWithText("${LooreDateFormat.dateTime(at)} · 01:15").assertExists()
        compose.onNodeWithText("A change waits for your approval.").assertExists()
        compose.onAllNodesWithTag("voice.waiting.discard")[1].performScrollTo().performClick()
        compose.waitForIdle()
        compose.onAllNodesWithTag("voice.waiting").assertCountEquals(1)
        compose.onNodeWithText("A change waits for your approval.").assertDoesNotExist()
    }

    @Test
    fun theScreenWiredToItsModel() {
        val host = Host()
        val draft = InterruptedDraft(id = 3, sessionId = "old", label = "Voice", chunkCount = 4, streamingMimeType = "audio/mp4")
        val model = model(checks = Checks(listOf(draft)), host = host)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { VoiceScreen(model, MutableStateFlow(0f)) } }
        compose.waitForIdle()
        assertEquals(listOf(true), host.visible)
        compose.onNodeWithTag("voice.recovery").assertIsDisplayed()
        compose.onNodeWithTag("voice.recovery.discard").performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("voice.record").assertIsDisplayed()
    }

    @Test
    fun aFreshConversationWithAIUsageNoneIsBlockedBeforeAnyRequest() {
        val model = model(user = USER.copy(defaultAIUsage = AIUsage.OFF))
        compose.setContent { LooreTheme(ThemeChoice.DARK) { VoiceScreen(model, MutableStateFlow(0f)) } }
        compose.waitForIdle()
        compose.onNodeWithText("Voice mode needs AI").assertIsDisplayed()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
        assertEquals(emptyList<Int?>(), backend.inits)
    }

    companion object {
        val USER = CurrentUser(
            id = 5, username = "seowriter", approved = true, termsUpToDate = true, plan = Plan.ALPHA,
            defaultAIUsage = AIUsage.CHAT, voiceModeEnabled = true, timezone = "UTC",
        )
    }
}
