package org.loore.app.call

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import kotlinx.coroutines.CoroutineScope
import org.loore.core.audio.Coalescer
import org.loore.core.audio.RecordingNotes
import org.loore.core.call.CallCard
import org.loore.core.call.CallPhone
import org.loore.core.call.CallPlace
import org.loore.core.call.CallSound
import org.loore.core.call.CallTaken
import org.loore.core.call.CallTimer
import org.loore.core.call.FileCallSound
import org.loore.core.call.PhoneCallSound
import org.loore.core.state.DevicePrefs
import java.io.File

/**
 * What a call takes of the phone and gives back at its end: the sound (mode,
 * focus, place), the screen at the ear, the processor, the notification. On the
 * main thread. Between calls nothing of it is in use, so that an ordinary
 * recording finds the phone as it always did (`AudioRouting`).
 *
 * [debugFolder]: debug builds, files instead of the microphone and the player.
 */
class AndroidCallPhone(
    context: Context,
    private val time: MainCallTime,
    scope: CoroutineScope,
    private val prefs: DevicePrefs,
    private val notes: RecordingNotes,
    private val beginNotes: (String) -> Unit,
    private val debugFolder: File?,
) : CallPhone {
    private val context = context.applicationContext
    private val audio = context.getSystemService(AudioManager::class.java)
    private val power = context.getSystemService(PowerManager::class.java)
    private val connectivity = context.getSystemService(ConnectivityManager::class.java)
    private val handler = Handler(Looper.getMainLooper())

    // The permissions: asked by the call's screen, which has the Activity.

    /** Null while no screen can ask. */
    var permissions: CallPermissions? = null

    override val isMicrophoneAllowed: Boolean
        get() = debugFolder != null || CallPermissions.missing(context).isEmpty()

    override fun askForMicrophone(done: (Boolean) -> Unit) {
        val ask = permissions ?: return done(CallPermissions.hasMicrophone(context))
        ask.ask { done(CallPermissions.hasMicrophone(context)) }
    }

    override var isExplained: Boolean
        get() = prefs.bool(EXPLAINED) ?: false
        set(value) = prefs.setBool(EXPLAINED, value)

    // The sound

    override var onTaken: ((Boolean) -> Unit)? = null
    override var onPlaces: ((Boolean) -> Unit)? = null
    override var place = CallPlace.SPEAKER
        private set
    override var places = listOf(CallPlace.PHONE, CallPlace.SPEAKER)
        private set

    private var isOpen = false
    private val taken = CallTaken(time) { on ->
        notes.note("call: ${if (on) "another app has the sound" else "the sound is back"}")
        if (on) darkens(false)
        onTaken?.invoke(on)
    }

    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
        .setAudioAttributes(AndroidCallEngine.ATTRIBUTES)
        .setWillPauseWhenDucked(false)
        .setOnAudioFocusChangeListener({ change ->
            when (change) {
                AudioManager.AUDIOFOCUS_GAIN -> taken.focus(true)
                AudioManager.AUDIOFOCUS_LOSS, AudioManager.AUDIOFOCUS_LOSS_TRANSIENT -> taken.focus(false)
                // A message's sound for a second: Loore goes on.
                else -> Unit
            }
        }, handler)
        .build()

    private val awake = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "loore:call").apply { setReferenceCounted(false) }

    /** At the ear the screen goes dark. */
    private val dark = if (power.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)) {
        power.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "loore:call-ear").apply { setReferenceCounted(false) }
    } else {
        null
    }

    override fun open() {
        if (isOpen) return
        beginNotes("call")
        takeSound()
        isOpen = true
        taken.reset()
        places = readPlaces()
        place = CallPlace.first(places)
        listen(true)
        apply(place)
        @SuppressLint("WakelockTimeout") // released with the call, which ends by itself when nobody speaks
        awake.acquire()
    }

    /** Throws while a phone call, or an app that doesn't share, has it. */
    private fun takeSound() {
        check(mode(audio.mode) != CallTaken.Mode.PHONE_CALL) { "a phone call has the sound" }
        check(audio.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) { "another app has the sound" }
        audio.mode = AudioManager.MODE_IN_COMMUNICATION
    }

    override fun takeBack() {
        check(isOpen)
        // While it rings Android gives nobody the sound's focus: the call goes on without
        // it, as it does when the ringing is known at once ([CallTaken]).
        if (mode(audio.mode) != CallTaken.Mode.RINGING) {
            try {
                takeSound()
            } catch (e: IllegalStateException) {
                notes.note("call: ${e.message}")
                throw e
            }
            taken.reset()
        }
        val before = places
        places = readPlaces()
        val next = CallPlace.next(place, before, places)
        if (next == null) {
            // The headset went, and Android has not said so yet.
            onPlaces?.invoke(true)
            error("only the loudspeaker is left")
        }
        place = next
        apply(place)
    }

    override fun close() {
        if (!isOpen) return
        isOpen = false
        listen(false)
        settling?.cancel()
        taken.reset()
        darkens(false)
        audio.clearCommunicationDevice()
        audio.mode = AudioManager.MODE_NORMAL
        audio.abandonAudioFocusRequest(focus)
        if (awake.isHeld) awake.release()
        notes.note("call: the phone's sound is given back")
    }

    override fun makeSound(): CallSound {
        debugFolder?.let { return FileCallSound(it, time) }
        return PhoneCallSound(time, time::onThread, notes::note) { AndroidCallEngine(notes::note) }
    }

    // The places

    override fun choose(place: CallPlace) {
        this.place = place
        apply(place)
    }

    private fun apply(place: CallPlace) {
        // While a phone call has the sound, its place is its own matter ([takeBack]).
        if (!isOpen || taken.isTaken) return
        val device = audio.availableCommunicationDevices.firstOrNull { placeOf(it) == place }
        if (device == null || !audio.setCommunicationDevice(device)) audio.clearCommunicationDevice()
        notes.note("call: sound to ${place.kind.name.lowercase()}")
        darkens(place.kind == CallPlace.Kind.PHONE)
    }

    private fun readPlaces(): List<CallPlace> {
        val found = audio.availableCommunicationDevices.mapNotNull(::placeOf)
        // One headset may offer two ways to it (classic and low energy).
        val headsets = found.filter { it.kind == CallPlace.Kind.HEADSET }.distinctBy { it.name }
        return headsets + listOfNotNull(CallPlace.PHONE.takeIf { it in found }) + CallPlace.SPEAKER
    }

    private fun placesChanged() {
        if (!isOpen) return
        val before = places
        places = readPlaces()
        if (places == before) return
        val next = CallPlace.next(place, before, places)
        if (next != null && next != place) choose(next)
        onPlaces?.invoke(next == null)
    }

    private val devices = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) = placesChanged()
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) = placesChanged()
    }

    private var settling: CallTimer? = null

    /**
     * Until a Bluetooth headset is connected the phone names the earpiece. What it
     * says after a while is so: a headset that could not be reached.
     */
    private val deviceListener = AudioManager.OnCommunicationDeviceChangedListener {
        placesChanged()
        settling?.cancel()
        settling = time.after(HEADSET_CONNECTS_MS) {
            val now = audio.communicationDevice?.let(::placeOf)
            if (isOpen && !taken.isTaken && now != null && now != place && now in places) {
                place = now
                darkens(now.kind == CallPlace.Kind.PHONE)
                onPlaces?.invoke(false)
            }
        }
    }

    private val modeListener = AudioManager.OnModeChangedListener { taken.mode(mode(it)) }

    private val network = object : ConnectivityManager.NetworkCallback() {
        private var now: Network? = null

        override fun onAvailable(network: Network) {
            now = network
            onNetwork?.invoke(network.toString())
        }

        override fun onLost(network: Network) {
            if (network != now) return
            now = null
            onNetwork?.invoke(null)
        }
    }

    override var onNetwork: ((String?) -> Unit)? = null

    private fun listen(on: Boolean) {
        if (on) {
            audio.registerAudioDeviceCallback(devices, handler)
            audio.addOnCommunicationDeviceChangedListener(context.mainExecutor, deviceListener)
            audio.addOnModeChangedListener(context.mainExecutor, modeListener)
            connectivity.registerDefaultNetworkCallback(network, handler)
        } else {
            audio.unregisterAudioDeviceCallback(devices)
            audio.removeOnCommunicationDeviceChangedListener(deviceListener)
            audio.removeOnModeChangedListener(modeListener)
            connectivity.unregisterNetworkCallback(network)
        }
    }

    @SuppressLint("WakelockTimeout") // released with the call or with another place
    private fun darkens(on: Boolean) {
        val dark = dark ?: return
        if (on && isOpen && !dark.isHeld) dark.acquire()
        if (!on && dark.isHeld) dark.release(PowerManager.RELEASE_FLAG_WAIT_FOR_NO_PROXIMITY)
    }

    // The notification

    private var shown: CallCard? = null
    private val updates = Coalescer<CallCard>(scope) { CallService.update(this.context, it) }

    override fun show(card: CallCard?) {
        if (card == shown) return
        val isNew = shown == null
        shown = card
        when {
            card == null -> {
                updates.reset()
                CallService.stop()
            }
            isNew -> CallService.start(context, card)
            else -> updates.offer(card)
        }
    }

    companion object {
        /** Kept on the phone, also after a sign-out (the web's `loore_call_explained`). */
        private const val EXPLAINED = "loore_call_explained"

        /** INTRODUCED HEURISTIC: Bluetooth needs one to three seconds. */
        private const val HEADSET_CONNECTS_MS = 4000.0

        fun mode(mode: Int): CallTaken.Mode = when (mode) {
            AudioManager.MODE_RINGTONE -> CallTaken.Mode.RINGING
            AudioManager.MODE_NORMAL, AudioManager.MODE_IN_COMMUNICATION -> CallTaken.Mode.OURS
            else -> CallTaken.Mode.PHONE_CALL // a phone call, or the phone answers one by itself
        }

        private val HEADSETS = setOf(
            AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_HEARING_AID,
            AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET,
        )

        fun placeOf(device: AudioDeviceInfo): CallPlace? = placeOf(device.type, device.productName, device.id)

        fun placeOf(type: Int, name: CharSequence?, id: Int): CallPlace? = when (type) {
            // With a cable the phone gives its own name.
            AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES -> CallPlace.headset(null, id)
            in HEADSETS -> CallPlace.headset(name?.toString(), id)
            AudioDeviceInfo.TYPE_BUILTIN_EARPIECE -> CallPlace.PHONE
            AudioDeviceInfo.TYPE_BUILTIN_SPEAKER -> CallPlace.SPEAKER
            else -> null
        }
    }
}
