package org.loore.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.app.audio.AudioFiles
import org.loore.app.feature.listen.downloadOff
import org.loore.app.feature.listen.speechOff
import org.loore.core.audio.ListenTarget
import org.loore.core.model.AIUsage

/**
 * The speaker's AI-usage rule and the download names (the iPhone's
 * `SpeakerButton.speechOff`, `DownloadAudioButton.downloadOff`, web
 * `SpeakerIcon`, `DownloadAudioIcon`). Speech or a recording already stored
 * plays (Peter, 2026-12-14: "account ai usage None means no AI requests go
 * out. Already created AI content should be able to be viewed / heard").
 */
class NodeAudioButtonsTest {
    @Test
    fun speechIsOffWhereAIMayNotRead() {
        assertTrue(speechOff(ListenTarget.Node(1), AIUsage.OFF))
        assertTrue(speechOff(ListenTarget.Profile(1), AIUsage.OFF))
        assertFalse(speechOff(ListenTarget.Node(1), AIUsage.CHAT))
        assertFalse("an unknown AI usage does not turn it off", speechOff(ListenTarget.Node(1), null))
        assertFalse("saved references have no AI usage", speechOff(ListenTarget.Item(1), AIUsage.OFF))
    }

    @Test
    fun theAccountsAIUsageDecidesForEveryTarget() {
        // The account's Default AI usage; null (not known) leaves it to the server.
        assertTrue(speechOff(ListenTarget.Item(3), null, accountAIUsage = AIUsage.OFF))
        assertFalse(speechOff(ListenTarget.Item(3), null, accountAIUsage = AIUsage.CHAT))
        assertFalse(speechOff(ListenTarget.Item(3), null, accountAIUsage = null))
        // An account set to None makes no new speech of a Chat entry or profile either.
        assertTrue(speechOff(ListenTarget.Node(1), AIUsage.CHAT, accountAIUsage = AIUsage.OFF))
        assertTrue(speechOff(ListenTarget.Profile(2), AIUsage.CHAT, accountAIUsage = AIUsage.OFF))
        assertTrue(speechOff(ListenTarget.Node(1), AIUsage.OFF, accountAIUsage = AIUsage.CHAT))
        assertFalse(speechOff(ListenTarget.Node(1), AIUsage.CHAT, accountAIUsage = AIUsage.CHAT))
    }

    @Test
    fun storedSpeechAndRecordingsPlay() {
        // Playing a stored file sends nothing to a provider.
        assertFalse(speechOff(ListenTarget.Node(1), AIUsage.OFF, hasTTS = true))
        assertFalse(speechOff(ListenTarget.Node(1), AIUsage.OFF, hasRecording = true))
        assertFalse(speechOff(ListenTarget.Node(1), AIUsage.CHAT, accountAIUsage = AIUsage.OFF, hasTTS = true))
        assertFalse(speechOff(ListenTarget.Profile(2), AIUsage.OFF, accountAIUsage = AIUsage.OFF, hasTTS = true))
        assertFalse(speechOff(ListenTarget.Item(3), null, accountAIUsage = AIUsage.OFF, hasTTS = true))
    }

    @Test
    fun downloadIsOffOnlyWhereNothingIsStored() {
        assertTrue(downloadOff(AIUsage.OFF, hasTTS = false, hasRecording = false))
        assertFalse(downloadOff(AIUsage.OFF, hasTTS = true, hasRecording = false))
        assertFalse(downloadOff(AIUsage.OFF, hasTTS = false, hasRecording = true))
        assertFalse(downloadOff(AIUsage.CHAT, hasTTS = false, hasRecording = false))
    }

    /** A reply's own AI usage None with its speech stored: the node's flags turn the speaker on. */
    @Test
    fun anLLMReplyDecodesItsStoredFlagsForTheSpeaker() {
        val node = org.loore.core.model.NodeDetail.from(
            org.loore.core.json.LooreJson.parseObject(
                """{"id":101,"content":"A reply","node_type":"llm","llm_model":"gpt-6-luna","ai_usage":"none",
                   "privacy_level":"private","user_id":9,"username":"gpt-6-luna","ancestors":[],"children":[],
                   "has_tts":true,"has_original_audio":false}""",
            ),
        )
        assertEquals(AIUsage.OFF, node.aiUsage)
        assertTrue(node.hasTTS)
        assertTrue(speechOff(ListenTarget.Node(node.id), node.aiUsage))
        assertFalse(speechOff(ListenTarget.Node(node.id), node.aiUsage, hasTTS = node.hasTTS, hasRecording = node.hasOriginalAudio))
    }

    /** With the account at None the selector offers no Chat or Train, but an entry already marked keeps its mark. */
    @Test
    fun theSelectorOffersNoChatOrTrainButKeepsAMark() {
        fun values(current: AIUsage) = org.loore.app.feature.write.PrivacyOptions.offeredAI(false, accountAIOff = true, current = current).map { it.first }
        assertEquals(listOf(AIUsage.OFF), values(AIUsage.OFF))
        assertEquals(listOf(AIUsage.OFF, AIUsage.CHAT), values(AIUsage.CHAT))
        assertEquals(listOf(AIUsage.OFF, AIUsage.TRAIN), values(AIUsage.TRAIN))
        assertEquals(listOf(AIUsage.OFF, AIUsage.CHAT, AIUsage.TRAIN), org.loore.app.feature.write.PrivacyOptions.offeredAI(false).map { it.first })
        assertEquals(listOf(AIUsage.OFF, AIUsage.CHAT), org.loore.app.feature.write.PrivacyOptions.offeredAI(true).map { it.first })
    }

    @Test
    fun theDownloadKeepsTheRecordingsOwnExtension() {
        assertEquals("m4a", AudioFiles.fileExtension("/media/user/3/node/9/original.m4a.enc", "webm"))
        assertEquals("webm", AudioFiles.fileExtension("/media/user/3/node/9/original.webm?v=2", "mp3"))
        assertEquals("webm", AudioFiles.fileExtension("/media/user/3/node/9/original", "webm"))
    }
}
