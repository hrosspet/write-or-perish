package org.loore.app

import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Looper
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.call.AndroidCallPhone
import org.loore.app.call.CallButton
import org.loore.app.call.CallService
import org.loore.app.call.MainCallTime
import org.loore.core.call.CallCard
import org.loore.core.call.CallPlace
import org.loore.core.call.CallTaken
import org.loore.core.state.InMemoryPrefs
import org.robolectric.Robolectric
import org.robolectric.Shadows.shadowOf
import org.robolectric.shadows.AudioDeviceInfoBuilder
import java.time.Duration

/** A live call's notification and service, the phone's sound, and what its names for modes and devices mean. */
@RunWith(AndroidJUnit4::class)
class CallServiceTest {
    private val context = ApplicationProvider.getApplicationContext<Context>()
    private val shown: List<Notification>
        get() = shadowOf(context.getSystemService(NotificationManager::class.java)).allNotifications

    @After
    fun over() {
        CallService.stop()
        CallService.handler = null
    }

    /**
     * The ringing takes the sound, and Android says only later that it rings: the call
     * waits for a moment, and goes on while it rings, though nobody gets the focus then.
     */
    @Test
    fun aRingingThatIsKnownLate() {
        val audio = context.getSystemService(AudioManager::class.java)
        val told = ArrayList<Boolean>()
        val phone = AndroidCallPhone(
            context, MainCallTime(), CoroutineScope(Dispatchers.Main), InMemoryPrefs(), notes = {}, beginNotes = {}, debugFolder = null,
        )
        phone.onTaken = { told += it }
        phone.open()
        val focus = shadowOf(audio).lastAudioFocusRequest.listener
        focus.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(500))
        assertEquals(listOf(true), told)

        shadowOf(audio).setNextFocusRequestResponse(AudioManager.AUDIOFOCUS_REQUEST_FAILED)
        audio.mode = AudioManager.MODE_RINGTONE
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf(true, false), told)
        phone.takeBack()

        // Answered: now the phone call has it.
        audio.mode = AudioManager.MODE_IN_CALL
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf(true, false, true), told)
        assertThrows(IllegalStateException::class.java) { phone.takeBack() }

        // It is over.
        audio.mode = AudioManager.MODE_IN_COMMUNICATION
        shadowOf(Looper.getMainLooper()).idle()
        assertThrows("the focus isn't given yet", IllegalStateException::class.java) { phone.takeBack() }
        shadowOf(audio).setNextFocusRequestResponse(AudioManager.AUDIOFOCUS_REQUEST_GRANTED)
        focus.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN)
        assertEquals(listOf(true, false, true, false), told)
        phone.takeBack()
        phone.close()
        assertEquals(AudioManager.MODE_NORMAL, audio.mode)
    }

    /** The headset goes while another app has the sound. */
    @Test
    fun whereTheSoundGoesAfterAPhoneCallWithoutTheHeadset() {
        fun device(type: Int) = AudioDeviceInfoBuilder.newBuilder().setType(type).build()
        val audio = context.getSystemService(AudioManager::class.java)
        val headset = device(AudioDeviceInfo.TYPE_WIRED_HEADSET)
        val speaker = device(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER)
        for (rest in listOf(listOf(speaker), listOf(speaker, device(AudioDeviceInfo.TYPE_BUILTIN_EARPIECE)))) {
            val isTablet = rest.size == 1
            shadowOf(audio).setAvailableCommunicationDevices(rest + headset)
            val told = ArrayList<Boolean>()
            val phone = AndroidCallPhone(
                context, MainCallTime(), CoroutineScope(Dispatchers.Main), InMemoryPrefs(), notes = {}, beginNotes = {}, debugFolder = null,
            )
            phone.onPlaces = { told += it }
            phone.open()
            assertEquals(CallPlace.Kind.HEADSET, phone.place.kind)
            // Android says so a moment later than it is so.
            shadowOf(audio).setAvailableCommunicationDevices(rest)
            audio.clearCommunicationDevice()
            if (isTablet) {
                assertThrows("not aloud by itself", IllegalStateException::class.java) { phone.takeBack() }
                assertEquals(listOf(true), told)
                assertNull(audio.communicationDevice)
                phone.choose(CallPlace.SPEAKER)
            }
            phone.takeBack()
            assertEquals(if (isTablet) CallPlace.SPEAKER else CallPlace.PHONE, phone.place)
            assertEquals(rest.last().type, audio.communicationDevice?.type)
            phone.close()
        }
    }

    @Test
    fun theButtonsForWhatTheCallDoes() {
        assertEquals(listOf(CallButton.MUTE, CallButton.END), CallButton.of(CallCard("Listening")))
        assertEquals(listOf(CallButton.UNMUTE, CallButton.END), CallButton.of(CallCard("Muted", isMuted = true)))
        assertEquals(listOf(CallButton.CONTINUE, CallButton.END), CallButton.of(CallCard("No microphone", isHeld = true)))
        assertEquals("the last words are being sent", emptyList<CallButton>(), CallButton.of(CallCard("Ending", isEnding = true)))
    }

    @Test
    fun theNotificationSaysWhatTheCallDoesAndNothingThatIsSaid() {
        CallService.start(context, CallCard("Listening"))
        Robolectric.buildService(CallService::class.java, shadowOf(context as android.app.Application).nextStartedService).create().startCommand(0, 1)
        val card = shown.single()
        assertEquals("Call with Loore", card.extras.getCharSequence(Notification.EXTRA_TITLE).toString())
        assertEquals("Listening", card.extras.getCharSequence(Notification.EXTRA_TEXT).toString())
        assertEquals(listOf("Mute", "End"), card.actions.map { it.title.toString() })
        assertTrue("it can't be swiped away", card.flags and Notification.FLAG_ONGOING_EVENT != 0)
        CallService.update(context, CallCard("Muted", isMuted = true))
        assertEquals(listOf("Unmute", "End"), shown.single().actions.map { it.title.toString() })
        assertFalse("Unmute works on a locked phone", shown.single().actions.any { it.isAuthenticationRequired })
        CallService.stop()
        assertEquals("the notification goes with the call", emptyList<Notification>(), shown)
    }

    /** The call can be over before Android brings the service up: it still shows its notification once, as Android demands. */
    @Test
    fun aServiceThatComesUpAfterTheCallGoesAgain() {
        CallService.start(context, CallCard("Listening"))
        val intent = shadowOf(context as android.app.Application).nextStartedService
        CallService.stop()
        val service = Robolectric.buildService(CallService::class.java, intent).create().startCommand(0, 1).get()
        assertTrue(shadowOf(service).isStoppedBySelf)
        assertEquals(emptyList<Notification>(), shown)
    }

    @Test
    fun aButtonActsOnlyForItsOwnCall() {
        val pressed = mutableListOf<CallButton>()
        CallService.handler = { pressed += it }
        val card = CallCard("Listening")
        val mine = CallService.number
        assertTrue(CallService.accepts(CallButton.END, mine, card))
        assertFalse("not offered now", CallService.accepts(CallButton.CONTINUE, mine, card))
        assertFalse("no call", CallService.accepts(CallButton.END, mine, null))
        CallService.start(context, card)
        CallService.stop()
        assertFalse("the call before", CallService.accepts(CallButton.END, mine, card))
        assertEquals(emptyList<CallButton>(), pressed)
    }

    @Test
    fun whatThePhoneSaysOfPhoneCalls() {
        assertEquals(CallTaken.Mode.OURS, AndroidCallPhone.mode(AudioManager.MODE_IN_COMMUNICATION))
        assertEquals(CallTaken.Mode.OURS, AndroidCallPhone.mode(AudioManager.MODE_NORMAL))
        assertEquals("it rings: the call goes on", CallTaken.Mode.RINGING, AndroidCallPhone.mode(AudioManager.MODE_RINGTONE))
        for (mode in listOf(
            AudioManager.MODE_IN_CALL, AudioManager.MODE_CALL_SCREENING, AudioManager.MODE_CALL_REDIRECT, AudioManager.MODE_COMMUNICATION_REDIRECT,
        )) {
            assertEquals(CallTaken.Mode.PHONE_CALL, AndroidCallPhone.mode(mode))
        }
    }

    @Test
    fun thePhonesDevicesAsPlaces() {
        assertEquals(CallPlace.PHONE, AndroidCallPhone.placeOf(AudioDeviceInfo.TYPE_BUILTIN_EARPIECE, "Phone", 1))
        assertEquals(CallPlace.SPEAKER, AndroidCallPhone.placeOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, "Phone", 2))
        assertEquals("Buds", AndroidCallPhone.placeOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, "Buds", 3)?.name)
        // A cable has the phone's own name.
        assertEquals("Headphones", AndroidCallPhone.placeOf(AudioDeviceInfo.TYPE_WIRED_HEADPHONES, "Phone", 4)?.name)
        assertNull("music only", AndroidCallPhone.placeOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, "Buds", 5))
    }
}
