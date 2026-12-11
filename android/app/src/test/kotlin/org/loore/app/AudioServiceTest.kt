package org.loore.app

import android.content.pm.ServiceInfo
import org.junit.Assert.assertEquals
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
