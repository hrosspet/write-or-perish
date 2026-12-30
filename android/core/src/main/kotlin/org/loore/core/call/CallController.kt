package org.loore.core.call

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.loore.core.audio.PcmSource
import org.loore.core.audio.VoiceRecorder
import org.loore.core.voice.VoiceLive
import java.util.Collections
import java.util.WeakHashMap

/** What the screen shows of the live conversation of a recording. */
data class LiveState(
    val phase: Phase = Phase.OFF,
    val picture: CallPicture? = null,
    val isMuted: Boolean = false,
    /** It waits for the sound: why, in a sentence. */
    val held: String? = null,
    val place: CallPlace = CallPlace.SPEAKER,
    val places: List<CallPlace> = listOf(CallPlace.PHONE, CallPlace.SPEAKER),
) {
    /** `OFF`: nothing is live; the recording may go on alone. */
    enum class Phase { OFF, STARTING, LIVE, STOPPING }

    val isOn: Boolean get() = phase != Phase.OFF

    /** Stop was pressed as Loore began to speak: it says this answer to its end. */
    val isLast: Boolean get() = isOn && picture?.isLast == true
}

/** What a live conversation needs of the phone. All of it on the call's thread. */
interface CallPhone {
    /** Takes the phone's sound, and gives it back. Throws when it can't have it. */
    fun open()

    /** Takes it again after another app had it. Throws while that app still has it. */
    fun takeBack()
    fun close()
    fun makeSound(): CallSound

    /** Where the sound goes, and where it could go. */
    val place: CallPlace
    val places: List<CallPlace>
    fun choose(place: CallPlace)

    /** Another app took the sound (true) or gave it back. */
    var onTaken: ((Boolean) -> Unit)?

    /** The places changed. `onlyAloud`: the headset went away, and only the loudspeaker is left. */
    var onPlaces: ((onlyAloud: Boolean) -> Unit)?

    /** The network the phone uses now, null without one. Tells the present one first. */
    var onNetwork: ((String?) -> Unit)?
}

/**
 * The live conversation of the app's recordings (`docs/LIVE-CALL.md`, "Android"): what the
 * web's `useLiveCall` does, and what only a phone has: places for the sound, phone calls,
 * another network. One per app; everything of a call runs on one thread.
 */
class CallController(
    private val time: CallTime,
    private val phone: CallPhone,
    private val makeNetwork: () -> Net,
    /** The microphone of an ordinary recording, for one whose conversation got no sound from its own. */
    private val makeMicrophone: () -> PcmSource,
    /** The account's `live_call`. */
    private val isAllowed: () -> Boolean = { true },
    /** The times of a turn, for the server's measurements. */
    private val report: (replyId: Int, marks: Map<String, Double>) -> Unit = { _, _ -> },
    /** For the recording's log: numbers only. */
    private val note: (String) -> Unit = {},
) : VoiceLive {
    /** The network of one call: [CallNetwork], and what else is asked of it. */
    interface Net : CallNetwork {
        fun loadSound(url: String, done: (CallLoaded) -> Unit)

        /** Signed out: what is under way ends, nothing more is sent, and no answer comes any more. */
        fun close()
    }

    private val _state = MutableStateFlow(LiveState())
    val state: StateFlow<LiveState> = _state.asStateFlow()
    private var now: LiveState
        get() = _state.value
        set(value) {
            _state.value = value
        }

    /** The line on the screen; null while nothing is live. */
    var wave: CallWave? = null
        private set

    override val isOffered: Boolean get() = isAllowed()
    override val hasMicrophone: Boolean get() = sound != null
    override var onNode: ((Int) -> Unit)? = null
    override var onOver: ((CallOutcome) -> Unit)? = null
    override var onTaken: ((Boolean) -> Unit)? = null
    override var onHeadsetLost: (() -> Unit)? = null
    override var onSaidLast: (() -> Unit)? = null
    override var hasAnswered = false
        private set
    override val isSayingLast: Boolean get() = session != null && now.isLast

    /** Other sound stops. */
    var willStart: () -> Unit = {}

    /** The last words and recordings of the conversations that were left are sent, or given up. */
    var onFinished: () -> Unit = {}

    /** From the press until it records: its sound, and the server's answer to the start. */
    private class Pressed(
        val network: Net, val server: CallServer, val mixer: CallMixer, val starting: CallLater<Result<CallStart>>,
    )

    private val secrets = CallSecrets(time)

    /**
     * The networks of this sign-in, for its end. Weakly: one that still sends, or waits to
     * try again, is held by that, and the others have nothing to end.
     */
    private val networks: MutableSet<Net> = Collections.newSetFromMap(WeakHashMap())
    private var pressed: Pressed? = null

    /** The same, until its conversation is over: somebody still waits for the server's answer. */
    private var asking: Pressed? = null
    private var session: CallSession? = null
    private var sound: CallSound? = null

    /** The recording's side of the sound, from the press to its end. */
    private var microphone: CallMicrophone? = null

    /** What was heard between the press on Record and [open]. */
    private val early = ArrayList<CallHeard>()

    /**
     * How many conversations in a row got no sound at all from theirs. INTRODUCED HEURISTIC,
     * the iPhone's: after two, the recordings begin with the ordinary microphone until the
     * app is started anew, so that no first words are lost.
     */
    private var gaveUp = 0
    private var node: Int? = null
    private var path: String? = null
    private var knowsPath = false
    private var isOnlyAloud = false

    /** When another app took the sound, and what ends the conversation after too long. */
    private var heldSince = 0.0
    private var heldTooLong: CallTimer? = null
    private var wasHeldTooLong = false

    /** The sound is free again, and the next try to have it. */
    private var goingOn: CallTimer? = null

    /** Conversations whose last words or recordings are still being sent. */
    private val leaving = ArrayList<Leaving>()

    /** A conversation that is over still sends something: the app stays awake for it. */
    val isFinishing: Boolean get() = leaving.any { it.session !== session }

    init {
        phone.onTaken = { taken ->
            goingOn?.cancel()
            when {
                taken -> taken(HELD_TEXT)
                session != null || pressed != null -> goOnWhenGiven(FREE_TRIES)
                // The recording alone goes on with the person's "Resume", as ever.
                now.held != null -> onTaken?.invoke(false)
            }
        }
        phone.onPlaces = ::placesChanged
        phone.onNetwork = ::pathChanged
    }

    // The recording begins

    override fun press(nodeId: Int?): Boolean {
        reset()
        hasAnswered = false
        if (gaveUp >= MOST_GIVEN_UP) return false
        willStart()
        val mixer = CallMixer()
        val sound: CallSound
        val microphone: CallMicrophone
        try {
            phone.open()
            sound = phone.makeSound()
            microphone = CallMicrophone(sound)
            sound.onFrame = { if (early.size < MOST_EARLY) early += CallHeard(time.now, it) }
            sound.onGaveUp = { if (this.sound === sound) takeOrdinaryMicrophone() }
            lookAtPlaces()
            sound.start(mixer)
        } catch (_: Exception) {
            // The phone's sound is given back also when it was only half taken.
            phone.close()
            return false
        }
        this.sound = sound
        this.microphone = microphone
        val network = makeNetwork().also { networks += it }
        val server = CallServer(network, time, secrets)
        val asked = Pressed(network, server, mixer, CallLater())
        pressed = asked
        asking = asked
        server.askToStart(nodeId, isWanted = { asking === asked }) { asked.starting.set(it) }
        node = nodeId
        now = now.copy(phase = LiveState.Phase.STARTING)
        return true
    }

    /** The recorder's microphone, when it is the conversation's, or was. */
    fun microphone(): PcmSource? = microphone

    /**
     * The conversation's sound brings nothing, whatever is tried. The recording goes on with
     * the ordinary microphone, and is in everything an ordinary one from here on.
     */
    private fun takeOrdinaryMicrophone() {
        val sound = sound ?: return
        if (!sound.hasWorked) gaveUp += 1
        this.sound = null
        notHeld()
        isOnlyAloud = false
        // First: the ordinary recording finds the phone as it always does.
        phone.close()
        microphone?.goOnWith(makeMicrophone())
        // Before [open] there is none yet, and that one is told then.
        session?.soundGaveUp()
    }

    override fun open(along: CallAlong, nodeId: Int?, entry: String?) {
        val pressed = pressed ?: return
        val sound = sound
        this.pressed = null
        node = nodeId
        wasHeldTooLong = false
        val network = pressed.network
        val queue = CallRecordingQueue(network, time)
        val player = CallPlayer(time, pressed.mixer, network::loadSound)
        val last = Leaving(queue)
        // Known only after the session is there: it may be over with it.
        val starting = CallLater<Result<CallStart>>()
        var mine: CallSession? = null
        val session = CallSession(
            time, network, pressed.server, along, queue, player, CallTiming(time, report), starting, nodeId, entry,
            // One that was left may still report: the next one hears nothing of it.
            onView = { if (this.session === mine) show(it) },
            onOver = { if (this.session === mine) over(it) },
        )
        mine = session
        this.session = session
        last.session = session
        leaving += last
        wave = session.wave
        // From the press on Stop the microphone is off, also while the last words are
        // still on their way.
        session.onMicrophoneOff = { if (this.session === session) closeMicrophone() }
        session.onDeaf = {
            last.begin()
            if (this.session === session) closeSound()
        }
        session.onSettled = last::settled
        session.onNote = { note("call: $it") }
        session.leaks(now.place.kind == CallPlace.Kind.SPEAKER)
        val heard = early.toList()
        early.clear()
        session.begin(heard, isAnswered = pressed.starting.isKnown)
        sound?.onFrame = { session.frame(it) }
        sound?.onLost = { session.microphoneLost(now.held) }
        sound?.onBack = session::microphoneBack
        // What happened since the press: the sound was taken, the microphone brought
        // nothing, "Mute" was pressed.
        if (now.held != null || sound?.isLost == true) session.microphoneLost(now.held)
        if (now.isMuted) session.mute(true)
        if (knowsPath && path == null) session.networkLost()
        pressed.starting.then { start ->
            if (start.isSuccess && this.session === session && now.phase == LiveState.Phase.STARTING) {
                now = now.copy(phase = LiveState.Phase.LIVE)
            }
            starting.set(start)
        }
        // The ordinary microphone has taken over before this.
        if (sound == null) session.soundGaveUp()
    }

    // What the conversation says

    private fun show(view: CallPicture) {
        val phase = when {
            view.state == CallPicture.State.ENDING || view.state == CallPicture.State.ENDED -> LiveState.Phase.STOPPING
            else -> now.phase
        }
        val wasLast = now.isLast
        now = now.copy(phase = phase, picture = view)
        hasAnswered = hasAnswered || view.hasAnswered
        if (wasLast && view.state == CallPicture.State.ENDING) onSaidLast?.invoke()
        val newest = view.node
        if (newest != null && newest != node) {
            node = newest
            onNode?.invoke(newest)
        }
    }

    private fun over(outcome: CallOutcome) {
        session = null
        asking = null
        wave = null
        val how = outcome.how
        val isAlone = how is CallOver.Recording && how.why != CallAlone.FINALIZE
        if (isAlone) {
            // The recording keeps the microphone: nothing of what is said meanwhile is missing.
            heldTooLong?.cancel()
            sound?.let {
                it.onFrame = null
                // Not while it is only opened anew: the ordinary microphone takes over then.
                it.onLost = { if (!it.isTriedAgain) onTaken?.invoke(true) }
                it.onBack = { if (now.held == null) onTaken?.invoke(false) }
            }
            now = now.copy(phase = LiveState.Phase.OFF, picture = null)
        } else {
            closeSound()
            now = LiveState(place = now.place, places = now.places)
        }
        // Three minutes in a phone call are three minutes in which nobody spoke.
        onOver?.invoke(if (wasHeldTooLong) outcome.copy(how = quiet(how)) else outcome)
        if (isAlone && sound?.isLost == true && sound?.isTriedAgain == false) onTaken?.invoke(true)
        look()
    }

    private fun quiet(how: CallOver): CallOver = when {
        how is CallOver.Ended && how.reason == CallEndReason.STOPPED -> CallOver.Ended(CallEndReason.QUIET)
        how is CallOver.Closing -> how.copy(why = CallEndReason.QUIET)
        how is CallOver.Done -> how.copy(why = CallEndReason.QUIET)
        else -> how
    }

    override fun mute(on: Boolean) {
        now = now.copy(isMuted = on)
        session?.mute(on)
        sound?.mute(on)
    }

    fun choose(place: CallPlace) {
        isOnlyAloud = false
        phone.choose(place)
        lookAtPlaces()
    }

    // The end

    override fun stopEarly() {
        if (pressed != null) closeMicrophone()
    }

    /** The loudspeaker stays: Loore may be speaking. */
    private fun closeMicrophone() {
        // Muted, the microphone is off; [mute] would say so on the screen.
        sound?.onFrame = null
        sound?.mute(true)
        microphone?.close()
    }

    override fun takeKept(): PcmSource? {
        val kept = microphone?.takeIf { pressed != null && it.secondsKept >= VoiceRecorder.SHORTEST_KEPT_RECORDING } ?: return null
        kept.close()
        microphone = null
        return kept
    }

    override fun stop(): Boolean {
        val session = session ?: return false
        // In a phone call nobody waits for an answer that has just begun: it can't be heard.
        session.stop(atOnce = now.held != null)
        return true
    }

    override fun reset() {
        pressed = null
        asking = null
        val session = session
        this.session = null
        session?.leave()
        closeSound()
        wave = null
        now = LiveState(place = now.place, places = now.places)
        look()
    }

    private fun closeSound() {
        early.clear()
        microphone?.close()
        microphone = null
        val sound = sound ?: return
        this.sound = null
        if (sound.hasWorked) gaveUp = 0
        notHeld()
        isOnlyAloud = false
        sound.stop {
            // Another recording may have begun meanwhile.
            if (this.sound == null) phone.close()
        }
    }

    /**
     * The app stays awake until the last words and recordings are sent: without its
     * notification Android lets it sleep as soon as another one is in front.
     */
    private inner class Leaving(private val queue: CallRecordingQueue) {
        var session: CallSession? = null
        private var isSettled = false
        private var limit: CallTimer? = null
        val isDone: Boolean get() = isSettled && queue.isEmpty

        init {
            queue.onEmpty = { look() }
        }

        fun begin() {
            limit = limit ?: time.after(LAST_WORDS_FOR_MS) {
                leaving -= this
                look()
            }
        }

        fun settled() {
            isSettled = true
            look()
        }

        fun stopWaiting() {
            limit?.cancel()
        }
    }

    private fun look() {
        val wasFinishing = leaving.isNotEmpty()
        leaving.removeAll { last -> last.isDone.also { if (it) last.stopWaiting() } }
        if (wasFinishing && !isFinishing) onFinished()
    }

    /** Signed out: nothing more can be sent for this account. */
    override fun signedOut() {
        pressed = null
        asking = null
        val calls = (leaving.mapNotNull { it.session } + listOfNotNull(session)).distinct()
        session = null
        leaving.forEach { it.stopWaiting() }
        leaving.clear()
        calls.forEach { it.drop() }
        // Also what no conversation waits for any more: a start whose recording never came, an
        // end that was given up. The next account's sign-in must not go out with it.
        networks.toList().forEach { it.close() }
        networks.clear()
        secrets.forget()
        closeSound()
        wave = null
        now = LiveState(place = now.place, places = now.places)
        onFinished()
    }

    // Another app has the sound, and the places

    private fun taken(why: String) {
        val sound = sound ?: return
        if (now.held != null) return
        now = now.copy(held = why)
        heldSince = time.now
        heldTooLong = time.after(CallRules.NOBODY_SPOKE_MS) { stopIfHeldTooLong() }
        sound.hold()
    }

    /**
     * Three minutes without a word end a conversation, also when Loore was in the middle of
     * its answer: after an hour on the phone nobody expects it to go on aloud.
     */
    private fun stopIfHeldTooLong(): Boolean {
        val session = session ?: return false
        if (now.held == null || time.now - heldSince < CallRules.NOBODY_SPOKE_MS) return false
        wasHeldTooLong = true
        session.stop(atOnce = true)
        return true
    }

    private fun notHeld() {
        now = now.copy(held = null)
        heldTooLong?.cancel()
        heldTooLong = null
        goingOn?.cancel()
        goingOn = null
    }

    /** A phone call is over: Android may need a moment longer until it gives the sound to anybody. */
    private fun goOnWhenGiven(tries: Int) {
        if (goOnByItself() || now.held == null || isOnlyAloud || tries <= 1) return
        goingOn = time.after(FREE_AGAIN_MS) { goOnWhenGiven(tries - 1) }
    }

    /** Back in the app: the end of an interruption is not always told. */
    fun appBecameActive() {
        goOnByItself()
    }

    /**
     * Never aloud in place of a headset: that takes the person's "Continue". Also before the
     * recording is open, unless Stop was pressed meanwhile.
     */
    private fun goOnByItself(): Boolean =
        (session != null || (pressed != null && microphone?.isClosed == false)) && !isOnlyAloud && goOn()

    /** "Continue". While the other app still has the sound it can't, and waits on. */
    fun goOn(): Boolean {
        val sound = sound ?: return false
        // First of all: the phone may have slept, and no timer came.
        if (now.held == null || stopIfHeldTooLong()) return false
        try {
            if (isOnlyAloud) phone.choose(CallPlace.SPEAKER)
            phone.takeBack()
            sound.goOn()
            isOnlyAloud = false
            notHeld()
        } catch (_: Exception) {
            // It is still taken.
        }
        lookAtPlaces()
        return now.held == null
    }

    override fun takeBack() {
        if (now.held != null) check(goOn()) { "another app has the microphone" }
    }

    private fun placesChanged(onlyAloud: Boolean) {
        val before = now.place
        lookAtPlaces()
        if (!hasMicrophone) return
        if (session == null && pressed == null) {
            // In a pocket the phone's own microphone hears almost nothing (#423).
            if (before.kind == CallPlace.Kind.HEADSET && now.place.kind != CallPlace.Kind.HEADSET) onHeadsetLost?.invoke()
        } else if (onlyAloud) {
            isOnlyAloud = true
            // In a phone call, too: after it only the person's press goes on aloud.
            if (now.held == null) taken(ONLY_ALOUD_TEXT) else now = now.copy(held = ONLY_ALOUD_TEXT)
        } else if (isOnlyAloud && now.place.kind == CallPlace.Kind.HEADSET) {
            isOnlyAloud = false
            if (!goOn() && now.held != null) now = now.copy(held = HELD_TEXT)
        }
    }

    private fun lookAtPlaces() {
        val before = now.place.kind
        now = now.copy(place = phone.place, places = phone.places)
        // Only a real change: what was learned of the leak is forgotten with it.
        if (now.place.kind != before) session?.leaks(now.place.kind == CallPlace.Kind.SPEAKER)
    }

    // The network

    /** From Wi-Fi to the mobile network in the middle of a conversation. */
    private fun pathChanged(to: String?) {
        val was = path
        val knew = knowsPath
        path = to
        knowsPath = true
        val session = session ?: return
        when {
            to == null -> if (!knew || was != null) session.networkLost()
            knew && was == null -> session.networkBack()
            knew && was != to -> session.networkChanged()
        }
    }

    companion object {
        /** A phone call or another app has the sound: "Continue" is on the screen. */
        const val HELD_TEXT = "Loore can't hear you: a phone call or another app has the microphone. Press Continue to go on."

        /** A headset went away from a device that can't be held to the ear. */
        const val ONLY_ALOUD_TEXT = "Your headphones are gone. Press Continue to go on aloud."

        private const val MOST_GIVEN_UP = 2
        private val MOST_EARLY = (CallMicrophone.LONGEST_KEPT_MS / CallVoice.FRAME_MS).toInt()

        // INTRODUCED HEURISTICS: the sound is free again, and Android doesn't give it yet.
        private const val FREE_AGAIN_MS = 500.0
        private const val FREE_TRIES = 10

        /** INTRODUCED HEURISTIC: so long the last words and recordings keep the app awake. */
        const val LAST_WORDS_FOR_MS = 180_000.0
    }
}
