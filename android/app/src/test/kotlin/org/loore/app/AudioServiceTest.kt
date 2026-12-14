package org.loore.app

import android.content.pm.ServiceInfo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.audio.AudioService

/**
 * Found on the emulator: starting the service with the microphone type
 * without `RECORD_AUDIO` threw a SecurityException that ended the app.
 */
@RunWith(androidx.test.ext.junit.runners.AndroidJUnit4::class)
class AudioServiceTest {
    @Test
    fun theMicrophoneTypeOnlyWithThePermission() {
        assertEquals(
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE,
            AudioService.foregroundTypes(microphoneGranted = true),
        )
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK, AudioService.foregroundTypes(microphoneGranted = false))
    }

    /** Review 4, finding 5: a button acts only for its own conversation, and only while it is offered. */
    @Test
    fun aButtonActsOnlyForItsConversationAndWhileOffered() {
        val context = androidx.test.core.app.ApplicationProvider.getApplicationContext<android.content.Context>()
        val recording = org.loore.app.audio.VoiceNotice("Recording", actions = listOf(org.loore.app.audio.VoiceAction.PAUSE, org.loore.app.audio.VoiceAction.STOP))
        val mine = AudioService.conversation
        assertTrue(AudioService.accepts(org.loore.app.audio.VoiceAction.STOP, mine, recording))
        assertFalse("not offered now", AudioService.accepts(org.loore.app.audio.VoiceAction.RECORD, mine, recording))
        assertFalse("no conversation shown", AudioService.accepts(org.loore.app.audio.VoiceAction.STOP, mine, null))
        AudioService.stop(context)
        assertEquals("a stop ends the conversation", mine + 1, AudioService.conversation)
        assertFalse("an earlier conversation's button does nothing", AudioService.accepts(org.loore.app.audio.VoiceAction.STOP, mine, recording))
    }

    @Test
    fun startingANewTurnOrAGleaningAsksForTheUnlockAndTheRestDoNot() {
        val unlock = org.loore.app.audio.VoiceAction.entries.filter { it.needsUnlock }.toSet()
        assertEquals(setOf(org.loore.app.audio.VoiceAction.RECORD, org.loore.app.audio.VoiceAction.GLEAN), unlock)
    }

    /**
     * Found in review: a stop cleared the buttons' receiver, which Voice sets
     * once, so the second conversation's Pause and Stop said "Loore was closed".
     */
    @Test
    fun aStopKeepsTheButtonsReceiver() {
        val received = mutableListOf<org.loore.app.audio.VoiceAction>()
        val receiver: (org.loore.app.audio.VoiceAction) -> Unit = { received += it }
        AudioService.handler = receiver
        try {
            AudioService.stop(androidx.test.core.app.ApplicationProvider.getApplicationContext())
            assertEquals(receiver, AudioService.handler)
        } finally {
            AudioService.handler = null
        }
    }
}
