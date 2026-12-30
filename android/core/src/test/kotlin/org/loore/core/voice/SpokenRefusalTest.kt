package org.loore.core.voice

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.ThreadLength
import org.loore.core.net.ApiError
import org.loore.core.net.ServerErrorBody

/**
 * The refusals' sentences, the words of a waiting change and the clip-or-speech
 * order (ports of `VoiceRefusalSpeechTurnTests.testTheSentencesAreTheServersInPlainWords`,
 * `RefusalVoiceTests` and `VoiceApprovalTurnTests.testTheWords`).
 */
class SpokenRefusalTest {
    @Test
    fun theSentencesAreTheServersInPlainWords() {
        // backend/utils/voice_refusals.py SPOKEN_REFUSALS, and the web's.
        assertEquals(
            "You've reached your monthly usage limit, so Loore can't reply until it resets.",
            SpokenRefusal.USAGE_LIMIT.text,
        )
        assertEquals("AI usage is set to None, so Loore can't reply here.", SpokenRefusal.AI_USAGE.text)
        assertEquals(
            "A change to your data is waiting for your approval. Approve or reject it on the screen to continue.",
            SpokenRefusal.APPROVAL_WAITING.text,
        )
        assertEquals(ThreadLength.SPOKEN_TEXT, SpokenRefusal.THREAD_TOO_LONG.text)
        assertEquals("This thread is too long for another reply. Start a new thread to keep talking.", ThreadLength.SPOKEN_TEXT)
        // A Glean with nothing of the day left (#717): ca_feed.GLEAN_DAY_DONE_MESSAGE.
        assertEquals("You've gleaned through all of today's tweets. New ones come in once a day.", SpokenRefusal.GLEANED_THROUGH.text)
        assertEquals(SpokenRefusal.GLEANED_THROUGH, SpokenRefusal.fromCode("glean_day_done"))
        // A recording kept after the access ended (#438): the server's on-screen
        // text, which names the state and never where or how to pay.
        assertEquals("Your subscription has ended, so Loore doesn't reply. Your recording is saved.", SpokenRefusal.SUBSCRIPTION_ENDED.text)
        assertEquals("Your last payment didn't go through, so Loore doesn't reply. Your recording is saved.", SpokenRefusal.PAYMENT_FAILED.text)
        assertEquals("Your free month has ended, so Loore doesn't reply. Your recording is saved.", SpokenRefusal.FREE_MONTH_ENDED.text)
        assertEquals("Loore doesn't reply on an account without a subscription. Your recording is saved.", SpokenRefusal.NO_SUBSCRIPTION.text)
        // This phone's own (#1032), as the web's.
        assertEquals("Recording didn't start. Loore can't be reached.", SpokenRefusal.NOT_REACHED.text)
        assertEquals("Loore can't be reached. What you said is kept.", SpokenRefusal.NOT_REACHED_KEPT.text)
        assertFalse(SpokenRefusal.NOT_REACHED_KEPT.hasClip)
        for (refusal in SpokenRefusal.entries) {
            assertFalse(refusal.code, refusal.text.any { it.isDigit() })
            val words = if (refusal.isAccessEnded) {
                listOf("$", "€", "buy", "price", "subscribe", "upgrade", "plan")
            } else {
                listOf("$", "€", "buy", "pay", "price", "subscri", "upgrade", "plan")
            }
            for (word in words) assertFalse("${refusal.code}: $word", refusal.text.lowercase().contains(word))
        }
        assertEquals(SpokenRefusal.PAYMENT_FAILED, SpokenRefusal.fromCode("subscription_required_past_due"))
        assertNull("the start's refusal has no sentence", SpokenRefusal.fromCode("subscription_required"))
        assertEquals(SpokenRefusal.FREE_MONTH_ENDED, SpokenRefusal.fromKeptRecordingMessage(SpokenRefusal.FREE_MONTH_ENDED.text))
        assertNull(SpokenRefusal.fromKeptRecordingMessage(SpokenRefusal.USAGE_LIMIT.text))
        assertNull(SpokenRefusal.fromKeptRecordingMessage(null))
        assertEquals(SpokenRefusal.APPROVAL_WAITING, SpokenRefusal.fromCode("approval_pending"))
        assertNull(SpokenRefusal.fromCode("model_read_only"))
        assertNull(SpokenRefusal.fromCode(null))
        assertEquals("/api/voice/refusal/monthly_spend_limit_reached.mp3", SpokenRefusal.USAGE_LIMIT.clipPath)
    }

    @Test
    fun theWordsOfAWaitingChange() {
        assertEquals("A change to your data waits for your approval", VoiceApproval.waitingLine(1))
        assertEquals("3 changes to your data wait for your approval", VoiceApproval.waitingLine(3))
        assertEquals(
            "A change to your data waits for your approval. Open Loore to approve or reject it before you record again.",
            VoiceApproval.recordRefusal(1),
        )
        assertEquals(
            "2 changes to your data wait for your approval. Open Loore to approve or reject them before you record again.",
            VoiceApproval.recordRefusal(2),
        )
        assertTrue(VoiceApproval.isRefusal(ApiError.Server(409, ServerErrorBody(code = "approval_pending"))))
        assertFalse(VoiceApproval.isRefusal(ApiError.Server(403, ServerErrorBody(code = "ai_usage_none"))))
    }

    @Test
    fun theAnnouncementPlaysOnlyWhileAChangeWaits() {
        assertEquals("/a.mp3", ApprovalAnnouncement(1, "/a.mp3", 4.5).clip)
        assertNull(ApprovalAnnouncement(0, "/a.mp3").clip)
        assertNull(ApprovalAnnouncement(1, "").clip)
        assertNull(ApprovalAnnouncement(1, null).clip)
        val decoded = ApprovalAnnouncement.from(org.loore.core.json.LooreJson.parseObject("""{"count":1,"url":"/c.mp3","duration":4.5}"""))
        assertEquals(ApprovalAnnouncement(1, "/c.mp3", 4.5), decoded)
        assertEquals(ApprovalAnnouncement(0), ApprovalAnnouncement.from(org.loore.core.json.LooreJson.parseObject("""{"count":"x","url":null}""")))
    }

    // RefusalVoice: the clip, else the device's speech.

    private val log = mutableListOf<String>()
    private val clips = mutableMapOf(
        SpokenRefusal.USAGE_LIMIT to "mp3-limit".toByteArray(),
        SpokenRefusal.AI_USAGE to "mp3-ai".toByteArray(),
    )
    private var clipPlays = true
    private var fetchGate: CompletableDeferred<Unit>? = null
    private var holdFetch = false

    private val voice = RefusalVoice().apply {
        fetch = { refusal ->
            log += "fetch ${refusal.code}"
            if (holdFetch) CompletableDeferred<Unit>().also { fetchGate = it }.await()
            clips[refusal]
        }
        playClip = { data ->
            log += "clip ${String(data)}"
            clipPlays
        }
        stopClip = { log += "clip.stop" }
        sayOnDevice = { text -> log += "device $text" }
        stopDevice = { log += "device.stop" }
    }

    private val said: List<String> get() = log.filter { it.startsWith("clip mp3") || (it.startsWith("device ") && it != "device.stop") }

    @Test
    fun theClipIsPlayedAndAskedForOncePerRun() = runTest {
        voice.say(SpokenRefusal.USAGE_LIMIT)
        voice.say(SpokenRefusal.USAGE_LIMIT)
        assertEquals(listOf("fetch monthly_spend_limit_reached"), log.filter { it.startsWith("fetch") })
        assertEquals(listOf("clip mp3-limit", "clip mp3-limit"), said)
    }

    @Test
    fun noClipMeansTheDevicesSpeech() = runTest {
        voice.say(SpokenRefusal.APPROVAL_WAITING)
        assertEquals(listOf("device ${SpokenRefusal.APPROVAL_WAITING.text}"), said)
    }

    /** Loore can't be reached (#1032): it isn't asked for a clip first. */
    @Test
    fun whatTheServerHasNoClipOfIsSaidAtOnce() = runTest {
        voice.say(SpokenRefusal.NOT_REACHED)
        assertEquals(listOf("device ${SpokenRefusal.NOT_REACHED.text}"), said)
        assertTrue(log.none { it.startsWith("fetch") })
    }

    @Test
    fun aClipThatCannotPlayIsSaidByTheDevice() = runTest {
        clipPlays = false
        voice.say(SpokenRefusal.AI_USAGE)
        assertEquals(listOf("clip mp3-ai", "device ${SpokenRefusal.AI_USAGE.text}"), said)
    }

    @Test
    fun stoppedWhileTheClipIsAskedForSaysNothing() = runTest {
        holdFetch = true
        val saying = launch { voice.say(SpokenRefusal.USAGE_LIMIT) }
        runCurrent()
        assertTrue(fetchGate != null)
        voice.stop()
        fetchGate?.complete(Unit)
        saying.join()
        assertTrue("a new recording started meanwhile", said.isEmpty())
        assertTrue(log.contains("clip.stop") && log.contains("device.stop"))
    }
}
