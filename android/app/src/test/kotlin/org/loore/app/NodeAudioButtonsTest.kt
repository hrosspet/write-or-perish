package org.loore.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.app.audio.AudioFiles
import org.loore.app.feature.listen.speechOff
import org.loore.core.audio.ListenTarget
import org.loore.core.model.AIUsage

/** The speaker's AI-usage rule and the download names (the iPhone's `SpeakerButton.speechOff`, web `DownloadAudioIcon`). */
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
    fun theDownloadKeepsTheRecordingsOwnExtension() {
        assertEquals("m4a", AudioFiles.fileExtension("/media/user/3/node/9/original.m4a.enc", "webm"))
        assertEquals("webm", AudioFiles.fileExtension("/media/user/3/node/9/original.webm?v=2", "mp3"))
        assertEquals("webm", AudioFiles.fileExtension("/media/user/3/node/9/original", "webm"))
    }
}
