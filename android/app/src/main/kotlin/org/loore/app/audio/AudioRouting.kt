package org.loore.app.audio

import android.content.Context
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.AudioRecordingConfiguration
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper

/**
 * Audio routing for recording (design §3.17).
 *
 * - Record tap: a Bluetooth headset among the communication devices becomes
 *   the communication device (`MODE_IN_COMMUNICATION`) and the recording uses
 *   `VOICE_COMMUNICATION`; a wired or USB headset microphone is the preferred
 *   input; otherwise the phone's microphone.
 * - Stop: the communication device is cleared and the mode is normal again,
 *   so the reply plays over A2DP.
 * - While recording: the app's recording reported silenced (a call, another
 *   app took the microphone) calls [onSilenced] (true when it starts, false
 *   when it ends); the headset microphone going away calls [onHeadsetLost].
 *   A change the app makes itself at Stop is ignored.
 */
class AudioRouting(context: Context) {
    private val manager = context.getSystemService(AudioManager::class.java)
    private val handler = Handler(Looper.getMainLooper())

    /** What the next recording uses. */
    data class Route(val source: Int, val preferredInput: AudioDeviceInfo?, val headset: AudioDeviceInfo?, val describe: String)

    var onSilenced: ((Boolean) -> Unit)? = null
    var onHeadsetLost: (() -> Unit)? = null

    private var headset: AudioDeviceInfo? = null
    private var watching = false
    private var silenced = false

    /** Chooses the route at the record tap and sets the communication device when it is a Bluetooth headset. */
    fun beginRecording(): Route {
        val bluetooth = manager.availableCommunicationDevices.firstOrNull {
            it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO || it.type == AudioDeviceInfo.TYPE_BLE_HEADSET
        }
        val route = if (bluetooth != null) {
            manager.mode = AudioManager.MODE_IN_COMMUNICATION
            manager.setCommunicationDevice(bluetooth)
            Route(MediaRecorder.AudioSource.VOICE_COMMUNICATION, null, bluetooth, "bluetooth headset (${bluetooth.type})")
        } else {
            val wired = manager.getDevices(AudioManager.GET_DEVICES_INPUTS).firstOrNull {
                it.type == AudioDeviceInfo.TYPE_WIRED_HEADSET || it.type == AudioDeviceInfo.TYPE_USB_HEADSET ||
                    it.type == AudioDeviceInfo.TYPE_USB_DEVICE
            }
            if (wired != null) {
                Route(MediaRecorder.AudioSource.MIC, wired, wired, "wired or USB headset (${wired.type})")
            } else {
                Route(MediaRecorder.AudioSource.MIC, null, null, "phone microphone")
            }
        }
        headset = route.headset
        startWatching()
        return route
    }

    /** Stop (Voice) or the end of dictation: the reply plays over A2DP again. */
    fun endRecording() {
        stopWatching()
        if (manager.mode == AudioManager.MODE_IN_COMMUNICATION) {
            headset = null
            manager.clearCommunicationDevice()
            manager.mode = AudioManager.MODE_NORMAL
        }
        headset = null
    }

    private val recordingCallback = object : AudioManager.AudioRecordingCallback() {
        override fun onRecordingConfigChanged(configs: MutableList<AudioRecordingConfiguration>) {
            // Only this app's recordings are reported to it.
            val nowSilenced = configs.isNotEmpty() && configs.all { it.isClientSilenced }
            if (nowSilenced != silenced) {
                silenced = nowSilenced
                onSilenced?.invoke(nowSilenced)
            }
        }
    }

    private val deviceCallback = object : AudioDeviceCallback() {
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) {
            val h = headset ?: return
            if (removed.any { it.id == h.id }) {
                headset = null
                onHeadsetLost?.invoke()
            }
        }
    }

    private fun startWatching() {
        if (watching) return
        watching = true
        silenced = false
        manager.registerAudioRecordingCallback(recordingCallback, handler)
        manager.registerAudioDeviceCallback(deviceCallback, handler)
    }

    private fun stopWatching() {
        if (!watching) return
        watching = false
        manager.unregisterAudioRecordingCallback(recordingCallback)
        manager.unregisterAudioDeviceCallback(deviceCallback)
    }
}
