package org.loore.core.voice

import kotlinx.coroutines.delay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.LeftRecording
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
    }

    private val voiceBackend = FakeVoiceBackend { System.currentTimeMillis() / 1000.0 }
    private val voice = VoiceTurnController(voiceBackend, FakeRecorder(scope), FakeAudio(), FakeNotices(), scope).apply {
        aiUsage = { "chat" }
    }
    private val checks = Checks()
    private val host = Host()
    private val phone = FakeRecordingHooks().also { app.recordingHooks = it }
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

    private fun left(id: Int, session: String, elsewhere: Boolean = false, type: String = "audio/mp4") =
        InterruptedDraft(id = id, sessionId = session, chunkCount = 4, streamingMimeType = type, liveElsewhere = elsewhere)

    @Test
    fun theRecoveryBannerPausesAReplyAndDiscardPlaysItOn() = test {
        backend.stub { json(200, "{}") }
        checks.drafts = listOf(left(3, "old"))
        player.load(listOf("https://x/a.mp3"), listOf(5.0), title = "Voice", source = ChunkQueue.Source.Voice)
        assertTrue(player.isPlaying)
        val screen = model()
        screen.load()
        assertEquals("old", screen.screen.value.interrupted?.sessionId)
        assertFalse("a playing reply pauses for the banner", player.isPlaying)
        assertEquals("asked for once this phone's own are released", listOf("await releases"), phone.log)

        screen.dismiss(screen.screen.value.interrupted!!)
        assertTrue(eventually { screen.screen.value.interrupted == null })
        assertEquals(listOf("DELETE /api/drafts/streaming/old/discard"), calls)
        assertEquals("what still comes from here is not kept either", "device_key=PHONE", backend.seen.single().query)
        assertTrue(phone.log.contains("forget old"))
        assertTrue("it plays on after Discard", player.isPlaying)
    }

    // A.247: each unfinished recording is offered, one after the other; "Leave it there" deletes nothing.
    @Test
    fun theNextRecordingIsOfferedAfterDiscardAndAfterLeaveItThere() = test {
        backend.stub { json(200, "{}") }
        checks.drafts = listOf(left(3, "tablet", elsewhere = true), left(4, "old"), left(5, "older"))
        player.load(listOf("https://x/a.mp3"), listOf(5.0), title = "Voice", source = ChunkQueue.Source.Voice)
        val screen = model()
        screen.load()
        assertEquals("tablet", screen.screen.value.interrupted?.sessionId)

        screen.dismiss(screen.screen.value.interrupted!!)
        assertEquals("old", screen.screen.value.interrupted?.sessionId)
        assertTrue("it stays with the tablet", calls.isEmpty())

        screen.dismiss(screen.screen.value.interrupted!!)
        assertTrue(eventually { screen.screen.value.interrupted?.sessionId == "older" })
        assertFalse("one more to decide about", player.isPlaying)

        screen.dismiss(screen.screen.value.interrupted!!)
        assertTrue(eventually { screen.screen.value.interrupted == null })
        assertEquals(listOf("DELETE /api/drafts/streaming/old/discard", "DELETE /api/drafts/streaming/older/discard"), calls)
        assertTrue(player.isPlaying)
    }

    // A Discard that did not work is said, and the recording stays on offer, with what this phone holds of it.
    @Test
    fun aDiscardThatIsRefusedSaysSoAndTheOfferStays() = test {
        val words = "This recording is still in progress in another tab or on another device."
        backend.stub { json(409, "{\"error\":\"$words\",\"code\":\"session_live\"}") }
        checks.drafts = listOf(left(3, "old"))
        val screen = model()
        screen.load()
        screen.dismiss(screen.screen.value.interrupted!!)
        assertTrue(screen.screen.value.discarding)
        assertTrue(eventually { screen.screen.value.discardProblem == words })
        assertEquals("old", screen.screen.value.interrupted?.sessionId)
        assertFalse(screen.screen.value.discarding)

        backend.stub { json(500, "{}") }
        screen.dismiss(screen.screen.value.interrupted!!)
        assertTrue(eventually { screen.screen.value.discardProblem == LeftRecording.DISCARD_FAILED })
        assertFalse(phone.log.any { it.startsWith("forget") })

        // It was gone already: that is what was wanted.
        backend.stub { json(404, "{\"error\":\"Session not found\"}") }
        screen.dismiss(screen.screen.value.interrupted!!)
        assertTrue(eventually { screen.screen.value.interrupted == null })
        assertNull(screen.screen.value.discardProblem)
        assertTrue(phone.log.contains("forget old"))
    }

    // What this phone still sends of a recording comes back by itself, and one that a browser holds could not be
    // recorded further here ("Continue here" would only take it away from there).
    @Test
    fun aRecordingStillBeingSentAndOneInAnotherFormatAreNotOffered() = test {
        phone.inHand += "sending"
        checks.drafts = listOf(left(1, "sending"), left(2, "browser", elsewhere = true, type = "audio/webm"), left(3, "tab", type = "audio/webm"))
        val screen = model()
        screen.load()
        assertEquals("a left one can be discarded here", listOf("tab"), screen.screen.value.unfinished.map { it.sessionId })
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
