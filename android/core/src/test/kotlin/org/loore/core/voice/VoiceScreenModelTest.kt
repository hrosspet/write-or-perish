package org.loore.core.voice

import kotlinx.coroutines.delay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.QueueEngine
import org.loore.core.feature.NodePrefetch
import org.loore.core.feature.ThreadModel
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.LLMStatus
import org.loore.core.model.ThreadLength
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.text.SpendCap

/**
 * The Voice screen's logic (the non-drawing parts of `VoiceView.swift`): the
 * checks before anything shows, the route applied only where Voice may run,
 * the recovery banner, the presses' gates and leaving the screen.
 */
class VoiceScreenModelTest : StubbedAppTest() {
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

    private class Checks : VoiceScreenChecks {
        var availability: VoiceAvailability? = null
        var drafts: List<InterruptedDraft> = emptyList()
        val asked = mutableListOf<String>()
        override suspend fun availability(threadId: Int): VoiceAvailability? {
            asked += "availability $threadId"
            return availability
        }

        override suspend fun interruptedDrafts(): List<InterruptedDraft> {
            asked += "interrupted"
            return drafts
        }

        override suspend fun discard(sessionId: String) {
            asked += "discard $sessionId"
        }
    }

    private class Host : VoiceScreenHost {
        var microphone = true
        val log = mutableListOf<String>()
        override suspend fun ensureMicrophone(): Boolean {
            log += "microphone"
            return microphone
        }

        override suspend fun requestNotificationPermission() {
            log += "notifications"
        }

        override fun voiceScreenVisible(visible: Boolean) {
            log += "visible $visible"
        }

        override fun forgetLocalChunks(sessionId: String) {
            log += "forget $sessionId"
        }

        override suspend fun awaitAbandonedReleased() {
            log += "released"
        }
    }

    private val voiceBackend = FakeVoiceBackend { System.currentTimeMillis() / 1000.0 }
    private val voice = VoiceTurnController(voiceBackend, FakeRecorder(scope), FakeAudio(), FakeNotices(), scope).apply {
        aiUsage = { "chat" }
    }
    private val checks = Checks()
    private val host = Host()
    private val player = ChunkQueue(Engine())
    private val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })

    private fun model(parentId: Int? = null, resume: Int? = null, glean: Boolean = false) = VoiceScreenModel(
        app, voice, VoiceApprovals(backend.client, voice, scope), checks, player, host, prefetch, scope, parentId, resume, glean,
    )

    @Test
    fun aBlockedThreadShowsWhyAndIsNotContinued() = test {
        checks.availability = VoiceAvailability(allowed = false, code = "ai_usage_none", scope = "thread")
        val screen = model(parentId = 12)
        screen.appear()
        assertFalse("blank until the checks answered", screen.screen.value.ready)
        screen.load()
        assertTrue(screen.screen.value.ready)
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), screen.aiBlock())
        assertNull("the route waits while Voice is closed", voice.threadParentId)
        assertEquals(12, screen.backThreadId(screen.aiBlock()!!))
        assertEquals(listOf("availability 12", "interrupted"), checks.asked)
    }

    @Test
    fun anOpenThreadIsContinuedAndItsLengthNoted() = test {
        checks.availability = VoiceAvailability(allowed = true, threadLength = ThreadLength.NOTICE)
        val screen = model(parentId = 12)
        screen.appear()
        screen.load()
        assertNull(screen.aiBlock())
        assertEquals(12, voice.threadParentId)
        assertTrue(voice.lengthNotice)
        // Back from another tab: the route is not applied again.
        voice.setThreadParent(40)
        screen.appear()
        assertEquals(40, voice.threadParentId)
    }

    @Test
    fun aFreshConversationFollowsTheAccountsDefault() = test {
        app.useForTesting(USER.copy(defaultAIUsage = AIUsage.OFF))
        val screen = model()
        screen.load()
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT), screen.aiBlock())
        assertNull(screen.backThreadId(screen.aiBlock()!!))
        assertTrue("no thread to ask about", checks.asked.none { it.startsWith("availability") })
        screen.startRecording()
        delay(50)
        assertTrue("nothing records", voiceBackend.log.isEmpty())
    }

    @Test
    fun theRecoveryBannerPausesAReplyAndDiscardPlaysItOn() = test {
        checks.drafts = listOf(InterruptedDraft(id = 3, sessionId = "old", chunkCount = 4, streamingMimeType = "audio/mp4"))
        player.load(listOf("https://x/a.mp3"), listOf(5.0), title = "Voice", source = ChunkQueue.Source.Voice)
        assertTrue(player.isPlaying)
        val screen = model()
        screen.load()
        assertEquals("old", screen.screen.value.interrupted?.sessionId)
        assertFalse("a playing reply pauses for the banner", player.isPlaying)
        assertTrue(host.log.contains("released"))

        screen.discard(screen.screen.value.interrupted!!)
        assertNull(screen.screen.value.interrupted)
        assertTrue(eventually { checks.asked.contains("discard old") })
        assertTrue(host.log.contains("forget old"))
        assertTrue("it plays on after Discard", player.isPlaying)
    }

    @Test
    fun continueRecordingAsksForTheMicrophoneBeforeTheClaim() = test {
        val draft = InterruptedDraft(id = 3, sessionId = "old", chunkCount = 4, streamingMimeType = "audio/mp4")
        val screen = model()
        host.microphone = false
        screen.continueRecording(draft)
        delay(50)
        assertTrue("nothing claimed without the microphone", voiceBackend.claimed.isEmpty())
        host.microphone = true
        screen.continueRecording(draft)
        assertTrue(eventually { voice.state == VoiceTurnController.State.RECORDING })
        assertEquals(listOf("old"), voiceBackend.claimed)
    }

    @Test
    fun recordAsksForTheMicrophoneThenNotificationsThenStarts() = test {
        val screen = model()
        screen.load()
        screen.startRecording()
        assertTrue(eventually { voice.state == VoiceTurnController.State.RECORDING })
        assertEquals(listOf("microphone", "notifications"), host.log.filter { it == "microphone" || it == "notifications" })
        assertEquals("init parent=nil ai=chat", voiceBackend.log.first())
    }

    @Test
    fun theSpendCapRefusesRecordBeforeAnyRequestAndSaysIt() = test {
        SpendCap.liftsWithPayment = false
        app.notifySpendBlocked()
        val screen = model()
        screen.load()
        screen.startRecording()
        delay(50)
        assertTrue(voiceBackend.log.isEmpty())
        assertTrue(host.log.none { it == "microphone" })
        assertEquals(SpendCap.toastMessage(SpendCap.Action.RECORD), app.toasts.toasts.value.last().message)
    }

    @Test
    fun poppedTheConversationEndsATabSwitchKeepsIt() = test {
        val screen = model(parentId = 12)
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Voice(12)))
        screen.appear()
        screen.load()
        assertEquals(12, voice.threadParentId)
        screen.disappear()
        assertEquals("a tab switch keeps the conversation", 12, voice.threadParentId)
        assertEquals(listOf("visible true", "visible false"), host.log.filter { it.startsWith("visible") })

        app.router.setPath(AppTab.REFLECT, emptyList())
        screen.disappear()
        assertNull("popped: the next Voice screen is a new conversation", voice.threadParentId)
    }

    /**
     * A page over Voice (an errand's note, A.240) makes the screen again on the way back: a reply that
     * is awaited is still awaited, and the link's reply is not begun again. The threads the recordings
     * go into are in the app's `VoiceScreenTest`.
     */
    @Test
    fun aScreenMadeAgainForItsPageGoesOn() = test {
        voiceBackend.llmStatuses[300] = listOf(
            LLMStatus.from(LooreJson.parseObject("""{"node_id":300,"status":"processing","tts_streaming":true,"tts_task_status":"processing","warnings":[]}""")),
        )
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Voice(9, 300)))
        val page = VoicePage()
        fun screen(page: VoicePage) = VoiceScreenModel(
            app, voice, VoiceApprovals(backend.client, voice, scope), checks, player, host, prefetch, scope, 9, 300, page = page,
        )
        val first = screen(page)
        first.appear()
        first.load()
        assertEquals(VoiceTurnController.State.AWAITING_AUDIO, voice.state)
        assertTrue(page.goesOn)
        val conversation = voice.conversation
        first.disappear()
        val second = screen(page)
        second.appear()
        second.load()
        assertEquals(conversation, voice.conversation)
        assertEquals(VoiceTurnController.State.AWAITING_AUDIO, voice.state)
        // Another page with the same link begins its own.
        screen(VoicePage()).load()
        assertEquals(conversation + 1, voice.conversation)
        assertFalse(page.goesOn)
        assertFalse(page.isItsOwn)
    }

    /**
     * The owner's report (2026-12-15): Text Mode right after a reply was heard
     * opened a fresh Text mode. A reply spoken while it is written (#367) has
     * no finished text yet; its own page shows it as it is written.
     */
    @Test
    fun textModeOpensTheReplyBeingWrittenNotAFreshTextMode() = test {
        voiceBackend.llmStatuses[300] = listOf(
            LLMStatus.from(
                LooreJson.parseObject(
                    """{"node_id":300,"status":"processing","tts_streaming":true,"tts_task_status":"processing","warnings":[]}""",
                ),
            ),
        )
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Voice(9, 300)))
        app.router.select(AppTab.REFLECT)
        val screen = model(parentId = 9, resume = 300)
        voice.startNewConversation(9)
        voice.resumeReply(300, 9)
        assertNull("its text is still being written", voice.lastReplyNodeId)
        screen.openTextMode()
        assertTrue(eventually { app.router.path(AppTab.REFLECT).lastOrNull() == AppRoute.Thread(300) })
        assertFalse(app.router.path(AppTab.REFLECT).any { it is AppRoute.TextMode })
    }

    @Test
    fun textModeWithNothingSavedYetOpensAFreshTextMode() = test {
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Voice()))
        app.router.select(AppTab.REFLECT)
        val screen = model()
        voice.startNewConversation(null)
        screen.openTextMode()
        assertEquals(listOf(AppRoute.Voice(), AppRoute.TextMode()), app.router.path(AppTab.REFLECT))
    }

    @Test
    fun startANewThreadReplacesTheScreen() = test {
        app.router.setPath(AppTab.REFLECT, listOf(AppRoute.Thread(12), AppRoute.Voice(12)))
        app.router.select(AppTab.REFLECT)
        val screen = model(parentId = 12)
        screen.startNewThread()
        assertEquals(listOf(AppRoute.Thread(12), AppRoute.Voice(null, null, false)), app.router.path(AppTab.REFLECT))
        assertNull(voice.threadParentId)
    }
}
