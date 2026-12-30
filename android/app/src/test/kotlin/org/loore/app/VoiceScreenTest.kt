package org.loore.app

import android.os.Looper
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsNotSelected
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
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
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.voice.VoiceScreen
import org.loore.app.feature.voice.VoiceScreenContent
import org.loore.app.feature.voice.VoiceScreenState
import org.loore.app.state.SessionModels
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
import org.loore.core.model.GleanSourceRow
import org.loore.core.model.LLMStatus
import org.loore.core.model.Plan
import org.loore.core.model.TaskStatus
import org.loore.core.model.ThreadLength
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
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
import org.loore.core.voice.StreamingStatus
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
import org.loore.core.voice.VoiceTurnController.Phase
import org.loore.core.voice.VoiceTurnController.State
import java.time.Duration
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

        /** The reply's node that each recording gets (one without anything to be read aloud); empty: no server. */
        val replies = ArrayDeque<Int>()
        override suspend fun startSession(parentId: Int?, aiUsage: String): StreamingInitResponse {
            inits += parentId
            return if (replies.isEmpty()) offline() else StreamingInitResponse("sid-${inits.size}")
        }
        override suspend fun claimSession(sessionId: String, takeOver: Boolean): StreamingClaimResponse = offline()
        override fun uploadUrl(sessionId: String) = "/api/drafts/streaming/$sessionId/audio-chunk"
        override suspend fun finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?) {
            if (replies.isEmpty()) offline()
        }
        override suspend fun sessionStatus(sessionId: String): StreamingSessionStatus {
            val reply = replies.removeFirstOrNull() ?: offline()
            return StreamingSessionStatus(streamingStatus = StreamingStatus.COMPLETED, content = "Spoken.", llmNodeId = reply, userNodeId = reply - 1)
        }
        override suspend fun legacyVoice(content: String, model: String?, aiUsage: String?, parentId: Int?, sessionId: String?, entry: String?): VoiceSessionResponse = offline()
        /** The replies that are never finished. */
        val awaited = mutableSetOf<Int>()
        override suspend fun llmStatus(nodeId: Int): LLMStatus =
            if (nodeId in awaited) LLMStatus(nodeId, TaskStatus.PROCESSING) else LLMStatus(nodeId, TaskStatus.COMPLETED, content = "")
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

    private class Recorder(private val chunks: Int = 0) : VoiceRecording {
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
        override var storeOnly = false
        override fun cut() = 0
        override fun pause() = Unit
        override fun resume() = Unit
        override fun interrupt() = Unit
        override suspend fun stop() = UploadOutcome(produced = chunks, stored = chunks, failed = emptyList())
        override fun cancel() = Unit
        override fun leave(offered: Boolean, discard: suspend (String) -> Unit): Deferred<RecordingLeft> = CompletableDeferred(RecordingLeft.Nothing)
        override suspend fun offer(sessionId: String) = Unit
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
        override fun activateForLive() = Unit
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

    /** An errand's offer (A.240) stands between the player and Continue, for the reply that was just heard. */
    @Test
    fun anErrandsOfferStandsUnderThePlayer() {
        val turn = VoiceTurnController.Snapshot(state = State.DONE, lastReplyNodeId = 101, replyContent = "Yes.\n\n### Errand\nI could look.")
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                VoiceScreenContent(
                    state(turn = turn), model(), level = 0f,
                    proposal = { _, _, _ -> error("the reply has no proposal") },
                    errand = { content, nodeId, _ -> androidx.compose.material3.Text("offer of $nodeId: ${content.substringAfterLast('\n')}") },
                )
            }
        }
        val offer = compose.onNodeWithText("offer of 101: I could look.").fetchSemanticsNode().positionInRoot.y
        assertTrue(offer > compose.onNodeWithTag("voice.playPause").fetchSemanticsNode().positionInRoot.y)
        assertTrue(offer < compose.onNodeWithTag("voice.continue").fetchSemanticsNode().positionInRoot.y)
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

    // Which thread a recording goes into, when the screen is made again for its page (review of PR 999).

    /** The stacks, the conversation, and a screen for the page on top, made as `MainTabs` and `VoiceRoute` make it. */
    private inner class Phone {
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        private val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
            .apply { useForTesting(USER) }
        val router get() = app.router
        val models = SessionModels(app)
        val voice = VoiceTurnController(backend, Recorder(chunks = 1), Audio(), Notices(), scope).apply { aiUsage = { "chat" } }
        lateinit var screen: VoiceScreenModel

        /** The Voice page on top is drawn. */
        fun draw() {
            val path = router.path(router.selectedTab.value)
            val route = path.last() as AppRoute.Voice
            models.prune(router.paths.value)
            screen = VoiceScreenModel(
                app, voice, VoiceApprovals(api, voice, scope), Checks(), player, Host(), models.prefetch, scope,
                route.parentId, route.resumeLLMId, route.glean, page = models.voicePage(router.selectedTab.value, path.size - 1, route),
            )
            screen.appear()
            kotlinx.coroutines.runBlocking { screen.load() }
        }

        /** Another page, another tab or no app at all is there instead. */
        fun gone() {
            screen.disappear()
            models.prune(router.paths.value)
        }

        /** Record, or Continue under a reply: the thread the recording went into. */
        fun speaks(reply: Int): Int? {
            backend.replies += reply
            if (voice.phase == Phase.PLAYBACK) screen.continueConversation() else screen.startRecording()
            until(State.RECORDING)
            voice.stop()
            until(if (reply in backend.awaited) State.AWAITING_AUDIO else State.DONE)
            return backend.inits.last()
        }

        fun until(state: State) {
            repeat(100) {
                if (voice.state != state) shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(200))
            }
            assertEquals(state, voice.state)
        }
    }

    /** An errand's note, or another tab, and back: the reply is still there, and Continue goes on under it. */
    @Test
    fun aPageOverVoiceLeavesTheConversationAsItWas() {
        val phone = Phone()
        phone.app.open(AppRoute.Voice(12))
        phone.draw()
        assertEquals(12, phone.speaks(reply = 40))
        phone.router.push(AppRoute.Errand(7))
        phone.gone()
        assertTrue(phone.models.voiceShowsBelow(40))
        assertFalse("the errand of another session", phone.models.voiceShowsBelow(30))
        phone.router.pop()
        phone.draw()
        assertEquals(State.DONE, phone.voice.state)
        assertEquals(40, phone.speaks(reply = 42))
        phone.voice.noteThreadLength(ThreadLength.LIMIT)
        phone.router.select(AppTab.LOG)
        phone.gone()
        phone.router.select(AppTab.REFLECT)
        phone.draw()
        assertTrue("a thread that is full stays so", phone.screen.aiBlock()!!.isThreadTooLong)
    }

    /** "Voice Mode" on the same entry again, from the Log: the stack is the same list as before, the conversation is a new one. */
    @Test
    fun voiceModeAgainOnTheSameEntryAnswersThatEntry() {
        val phone = Phone()
        phone.router.select(AppTab.LOG)
        phone.router.push(AppRoute.Thread(12))
        phone.app.open(AppRoute.Voice(12))
        phone.draw()
        assertEquals(12, phone.speaks(reply = 40))
        val stack = phone.router.path(AppTab.REFLECT)
        phone.router.select(AppTab.LOG)
        phone.gone()
        phone.app.open(AppRoute.Voice(12))
        assertEquals(stack, phone.router.path(AppTab.REFLECT))
        phone.draw()
        assertEquals("nothing of the last conversation is shown", State.IDLE, phone.voice.state)
        assertEquals(12, phone.speaks(reply = 50))
    }

    /** The app swiped away, or half an hour in the background: the conversation is over, the page is still there. */
    @Test
    fun aConversationThatWasEndedBeginsAsItsPageWasOpened() {
        val phone = Phone()
        phone.router.push(AppRoute.Thread(12))
        phone.app.open(AppRoute.Voice(12))
        phone.draw()
        assertEquals(12, phone.speaks(reply = 40))
        phone.voice.tearDown()
        phone.gone()
        phone.draw()
        assertEquals(12, phone.speaks(reply = 50))
        // The same with the page left open.
        phone.voice.tearDown()
        assertEquals(12, phone.speaks(reply = 60))
        assertEquals(60, phone.speaks(reply = 62))
        // Over, also when the lock screen began something new meanwhile.
        phone.voice.tearDown()
        phone.gone()
        phone.voice.startNewConversation(77)
        assertFalse(phone.models.voicePage(AppTab.REFLECT, 1, AppRoute.Voice(12)).goesOn)
    }

    /** Voice, a thread, Voice on that thread, and back twice: the first page doesn't show the other's conversation. */
    @Test
    fun anotherVoicePageAboveLeavesNothingOnTheFirst() {
        val phone = Phone()
        phone.app.open(AppRoute.Voice())
        phone.draw()
        assertNull(phone.speaks(reply = 40))
        phone.router.push(AppRoute.Thread(99))
        phone.gone()
        phone.app.open(AppRoute.Voice(99))
        phone.draw()
        assertEquals(99, phone.speaks(reply = 140))
        phone.router.pop()
        phone.gone()
        phone.router.pop()
        phone.draw()
        assertEquals(State.IDLE, phone.voice.state)
        assertNull(phone.speaks(reply = 150))
    }

    /** A recording that runs is kept on whatever Voice page opens, and goes where it was begun; the next one goes where that page was opened. */
    @Test
    fun aRunningRecordingIsKeptAndTheNextOneIsThePagesOwn() {
        val phone = Phone()
        phone.app.open(AppRoute.Voice(12))
        phone.draw()
        backend.replies += 40
        phone.screen.startRecording()
        phone.until(State.RECORDING)
        phone.router.push(AppRoute.Thread(99))
        phone.gone()
        phone.app.open(AppRoute.Voice(99))
        phone.draw()
        assertEquals(State.RECORDING, phone.voice.state)
        assertEquals(12, phone.voice.threadParentId)
        backend.awaited += 40
        phone.voice.stop()
        phone.until(State.AWAITING_AUDIO)
        phone.voice.cancelProcessing()
        assertEquals(99, phone.speaks(reply = 140))
    }

    /** After ✕ the page shows only Record; made again, it begins as it was opened, as it always did. */
    @Test
    fun aPageThatShowsNothingBeginsAnew() {
        val phone = Phone()
        phone.app.open(AppRoute.Voice(12))
        phone.draw()
        assertEquals(12, phone.speaks(reply = 40))
        backend.awaited += 42
        assertEquals(40, phone.speaks(reply = 42))
        phone.router.push(AppRoute.Errand(7))
        phone.gone()
        phone.router.pop()
        phone.draw()
        assertEquals("a reply that is awaited is still awaited", State.AWAITING_AUDIO, phone.voice.state)
        phone.voice.cancelProcessing()
        phone.router.select(AppTab.LOG)
        phone.gone()
        phone.router.select(AppTab.REFLECT)
        phone.draw()
        assertEquals(12, phone.speaks(reply = 50))
    }

    companion object {
        val USER = CurrentUser(
            id = 5, username = "seowriter", approved = true, termsUpToDate = true, plan = Plan.ALPHA,
            defaultAIUsage = AIUsage.CHAT, voiceModeEnabled = true, timezone = "UTC",
        )
    }
}
