package org.loore.app

import android.content.pm.ServiceInfo
import org.junit.Assert.assertEquals
import org.junit.Test
import org.loore.app.audio.AudioService

/**
 * Found on the emulator: starting the service with the microphone type
 * without `RECORD_AUDIO` threw a SecurityException that ended the app.
 */
class AudioServiceTest {
    @Test
    fun theMicrophoneTypeOnlyWithThePermission() {
        assertEquals(
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE,
            AudioService.foregroundTypes(microphoneGranted = true),
        )
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK, AudioService.foregroundTypes(microphoneGranted = false))
    }
}
