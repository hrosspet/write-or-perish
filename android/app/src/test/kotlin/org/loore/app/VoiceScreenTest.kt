package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsNotSelected
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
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
import org.junit.Assert.assertFalse
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.voice.VoiceScreen
import org.loore.app.feature.voice.VoiceScreenContent
import org.loore.app.feature.voice.VoiceScreenState
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.QueueChapter
import org.loore.core.audio.QueueEngine
import org.loore.core.audio.RecordingLeft
import org.loore.core.audio.UploadOutcome
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodePrefetch
import org.loore.core.feature.ToolApproval
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.GleanSourceRow
import org.loore.core.model.LLMStatus
import org.loore.core.model.Plan
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.SseMessage
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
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
        override suspend fun claimSession(sessionId: String, takeOver: Boolean): StreamingClaimResponse = offline()
        override fun uploadUrl(sessionId: String) = "/api/drafts/streaming/$sessionId/audio-chunk"
        override suspend fun finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?) = offline()
        override suspend fun sessionStatus(sessionId: String): StreamingSessionStatus = offline()
        override suspend fun legacyVoice(content: String, model: String?, aiUsage: String?, parentId: Int?, sessionId: String?, entry: String?): VoiceSessionResponse = offline()
        override suspend fun llmStatus(nodeId: Int): LLMStatus = offline()
        override suspend fun startGlean(nodeId: Int, source: String?): GleanStartResponse = offline()
        override suspend fun requestTTS(nodeId: Int): TTSTriggerOutcome = offline()
        override suspend fun ttsStatus(nodeId: Int): TTSStatus = offline()
        override fun ttsStream(nodeId: Int, lastChunk: Int?): Flow<SseMessage> = emptyFlow()
        override suspend fun discard(sessionId: String) = Unit
        override suspend fun pendingApprovals(nodeId: Int): List<ToolApproval> = emptyList()
        override suspend fun approvalAnnouncement(nodeId: Int) = ApprovalAnnouncement(0)
        override suspend fun timingClock(): Double = offline()
        override suspend fun postTiming(nodeId: Int, marks: Map<String, Double>, offsetMs: Double, rttMs: Double) = Unit
    }

    private class Recorder : VoiceRecording {
        override val elapsed = 0.0
        override var onSourceEnded: (() -> Unit)? = null
        override var onFatal: ((String) -> Unit)? = null
        override var onElsewhere: ((String) -> Unit)? = null
        override var onLimit: ((String) -> Unit)? = null
        override var onRefused: (() -> Unit)? = null
        override var onSourceFailed: (() -> Unit)? = null
        override fun start(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) = Unit
        override fun startHoldingChunks(sessionId: String, uploadUrl: String, firstChunkIndex: Int, elapsedOffset: Double) = Unit
        override fun releaseHeldChunks(firstChunkIndex: Int) = Unit
        override fun pause() = Unit
        override fun resume() = Unit
        override fun interrupt() = Unit
        override suspend fun stop() = UploadOutcome(produced = 0, stored = 0, failed = emptyList())
        override fun cancel() = Unit
        override fun leave(discard: suspend (String) -> Unit): Deferred<RecordingLeft> = CompletableDeferred(RecordingLeft.Nothing)
        override fun letGo(sessionId: String) = Unit
        override suspend fun beforeClaim(sessionId: String) = Unit
        override fun continuedElsewhere() = Unit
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
        override fun activateForReply() = Unit
        override fun reactivate() = Unit
        override fun switchToPlayback() = Unit
        override fun deactivate() = Unit
        override fun startCue() = Unit
        override fun stopCue() = Unit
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
    }

    private class Host : VoiceScreenHost {
        val visible = mutableListOf<Boolean>()
        override suspend fun ensureMicrophone() = true
        override suspend fun requestNotificationPermission() = Unit
        override fun voiceScreenVisible(visible: Boolean) {
            this.visible += visible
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
        compose.onNodeWithTag("voice.gleanSource").assertDoesNotExist()
    }

    /** With more than one source: the name gleans, the arrow opens the list, and choosing starts nothing. */
    @Test
    fun theGleanPillsArrowChoosesTheSource() {
        val several = listOf(GleanSourceRow("people"), GleanSourceRow("news"))
        val model = model(user = USER.copy(gleanEnabled = true, gleanSources = several, gleanSource = "people"))
        val shown = state(glean = true).copy(
            gleanLabel = model.gleanLabel, gleanSources = model.gleanSources, gleanSource = model.gleanSource,
            gleanWaiting = mapOf("news" to "635 articles, last day"),
        )
        show(shown, model)
        compose.onNodeWithText("Glean: People").assertIsDisplayed()
        compose.onNodeWithTag("gleanSource.news").assertDoesNotExist()
        compose.onNodeWithContentDescription("Glean source: People").assertIsEnabled().performClick()
        compose.onNodeWithTag("gleanSource.people").assertIsDisplayed().assertIsSelected()
        compose.onNodeWithText("635 articles, last day", useUnmergedTree = true).assertIsDisplayed()
        compose.onNodeWithTag("gleanSource.news").assertIsNotSelected().performClick()
        compose.waitForIdle()
        compose.onNodeWithTag("gleanSource.news").assertDoesNotExist()
        assertEquals("Glean: News", model.gleanLabel)
        assertFalse(model.voice.isGleaning)
    }

    /** Loore's reply is awaited, or a glean runs: both parts are off together. */
    @Test
    fun bothPartsOfTheGleanPillAreOffTogether() {
        val several = listOf(GleanSourceRow("people"), GleanSourceRow("news"))
        val model = model(user = USER.copy(gleanEnabled = true, gleanSources = several, gleanSource = "news"))
        show(state(glean = true).copy(canGlean = false, gleanLabel = model.gleanLabel, gleanSources = several, gleanSource = "news"), model)
        compose.onNodeWithTag("voice.glean").assertIsDisplayed().assertIsNotEnabled()
        compose.onNodeWithTag("voice.gleanSource").assertIsDisplayed().assertIsNotEnabled()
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

    private val left = InterruptedDraft(id = 3, sessionId = "old", label = null, chunkCount = 4, streamingMimeType = "audio/mp4")

    private fun offering(vararg drafts: InterruptedDraft, problem: String? = null) = state(
        screen = VoiceScreenModel.ScreenState(
            unfinished = drafts.toList(), discardProblem = problem, recoveryChecked = true, availabilityChecked = true,
        ),
    )

    @Test
    fun theRecoveryBanner() {
        show(offering(left))
        compose.onNodeWithText("Unfinished Voice recording").assertIsDisplayed()
        compose.onNodeWithText("Continue recording").assertIsDisplayed()
        compose.onNodeWithText("Discard").assertIsDisplayed()
        compose.onNodeWithTag("voice.recovery.note").assertDoesNotExist()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
    }

    // A.247: one that another device holds, and what became of audio that came late.
    @Test
    fun aRecordingOpenElsewhereIsOfferedInItsOwnWords() {
        show(offering(left.copy(liveElsewhere = true)))
        compose.onNodeWithText("You have a recording open in another tab or on another device.").assertIsDisplayed()
        compose.onNodeWithText("Continue it here, and it stops there.").assertIsDisplayed()
        compose.onNodeWithText("Continue here").assertIsDisplayed()
        compose.onNodeWithText("Leave it there").assertIsDisplayed()
    }

    @Test
    fun theBannerSaysWhereARecordingComesFromAndWhyADiscardFailed() {
        show(offering(left.copy(note = "It belongs to a recording that has ended."), problem = "The recording couldn't be discarded."))
        compose.onNodeWithText("It belongs to a recording that has ended.").assertIsDisplayed()
        compose.onNodeWithText("The recording couldn't be discarded.").assertIsDisplayed()
        compose.onNodeWithTag("voice.recovery.discard").assertIsEnabled()
    }

    @Test
    fun theScreenWiredToItsModel() {
        val host = Host()
        val model = model(checks = Checks(listOf(left.copy(sessionId = "tablet", liveElsewhere = true), left)), host = host)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { VoiceScreen(model, MutableStateFlow(0f)) } }
        compose.waitForIdle()
        assertEquals(listOf(true), host.visible)
        compose.onNodeWithText("Leave it there").performClick()
        compose.waitForIdle()
        compose.onNodeWithText("Unfinished Voice recording").assertIsDisplayed()
        // Nothing here reaches a server: the recording stays on offer, and the person is told.
        compose.onNodeWithTag("voice.recovery.discard").performClick()
        compose.waitUntil(10_000) {
            ShadowLooper.idleMainLooper()
            compose.onAllNodesWithTag("voice.recovery.problem").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("voice.recovery.problem").assertIsDisplayed()
        compose.onNodeWithTag("voice.recovery.discard").assertIsEnabled()
        compose.onNodeWithTag("voice.record").assertDoesNotExist()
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
