package org.loore.core.call

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.string
import org.loore.core.net.ApiEvent
import org.loore.core.voice.VoiceAIBlock

/** Why a call has not started (the web's `problem`), and what would help. */
data class CallProblem(val text: String, val help: Help = Help.NONE) {
    enum class Help { NONE, ACCOUNT_SETTINGS, PHONE_SETTINGS }
}

/** What the call's screen shows. */
data class CallScreenState(
    val phase: Phase = Phase.BEFORE,
    val picture: CallPicture? = null,
    val problem: CallProblem? = null,
    val over: CallOutcome? = null,
    /** The thread the call goes on in, and where to go from here. */
    val nodeId: Int? = null,
    /** The call waits for the sound: why, in a sentence. */
    val held: String? = null,
    val place: CallPlace = CallPlace.SPEAKER,
    val places: List<CallPlace> = listOf(CallPlace.PHONE, CallPlace.SPEAKER),
    /** Android asks whether Loore may use the microphone. */
    val asksForMicrophone: Boolean = false,
    /** The sign-in ended with the call: leaving its screen leads to the sign-in. */
    val isSignedOut: Boolean = false,
) {
    enum class Phase { BEFORE, STARTING, LIVE, ENDING, OVER }

    val isOn: Boolean get() = phase == Phase.STARTING || phase == Phase.LIVE || phase == Phase.ENDING

    /** The call is on, or its screen shows words that are nowhere else. */
    val needsItsScreen: Boolean get() = isOn || over?.unsaved != null
    val isLive: Boolean get() = phase == Phase.LIVE || phase == Phase.ENDING
}

/** What the notification shows of a call: the state in a word, never the words that are said. */
data class CallCard(val word: String, val isMuted: Boolean = false, val isHeld: Boolean = false, val isEnding: Boolean = false)

/** What a call needs of the phone. All of it on the call's thread. */
interface CallPhone {
    val isMicrophoneAllowed: Boolean

    /** Asks for the microphone (and once for notifications). */
    fun askForMicrophone(done: (allowed: Boolean) -> Unit)

    /** Takes the phone's sound for a call, and gives it back. Throws when it can't have it. */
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

    /** The notification, and with it the right to go on with the screen off. Null: it goes. */
    fun show(card: CallCard?)

    /** A call was explained once on this phone. */
    var isExplained: Boolean
}

/**
 * The live call of the app (`docs/LIVE-CALL.md`, "Android"): what the web's
 * `useCall` and `CallPage` do, and what only a phone has: places for the sound,
 * phone calls, the notification, another network. One per app; everything of a
 * call runs on one thread.
 */
class CallController(
    private val time: CallTime,
    private val phone: CallPhone,
    private val makeNetwork: () -> Net,
    /** The times of a turn, for the server's measurements. */
    private val report: (replyId: Int, marks: Map<String, Double>) -> Unit = { _, _ -> },
) {
    /** The network of one call: [CallNetwork], and what else is asked of it. */
    interface Net : CallNetwork {
        fun loadSound(url: String, done: (CallLoaded) -> Unit)
    }

    private val _screen = MutableStateFlow(CallScreenState())
    val screen: StateFlow<CallScreenState> = _screen.asStateFlow()
    private var now: CallScreenState
        get() = _screen.value
        set(value) {
            _screen.value = value
        }

    val isOn: Boolean get() = now.isOn

    /** The line on the screen; null between calls. */
    var wave: CallWave? = null
        private set

    /** The microphone and the loudspeaker are the call's. */
    val hasSound: Boolean get() = sound != null

    /** A voice turn or a dictation is being recorded. */
    var isRecording: () -> Boolean = { false }

    /** Other sound stops; and the call is over, in the thread that ends at a node. */
    var willStart: () -> Unit = {}
    var didEnd: (node: Int?) -> Unit = {}

    /** Something the person said is saved (the web's `onEntry`): Home no longer asks the first question. */
    var onEntry: () -> Unit = {}

    /** The thread takes the place of the call's screen; without a node the screen just goes. */
    var openThread: (node: Int?) -> Unit = {}

    /** The sign-out that waited for the call's last words. */
    var signOut: (ApiEvent) -> Unit = {}

    private var session: CallSession? = null
    private var sound: CallSound? = null
    private var network: Net? = null

    /** Counted up with every start and every end: what an old start still brings is ignored. */
    private var attempt = 0
    private var pressedAt: Double? = null
    private var path: String? = null
    private var knowsPath = false
    private var signOutWaits: ApiEvent? = null
    private var isOnlyAloud = false

    /** "Mute" on the notification while the call only starts: it begins muted. */
    private var startsMuted = false

    /** When another app took the sound, and what ends the call after too long. */
    private var heldSince = 0.0
    private var heldTooLong: CallTimer? = null

    /** The sound is free again, and the next try to have it. */
    private var goingOn: CallTimer? = null

    /** Calls whose last words or recordings are still being sent. */
    private val leaving = ArrayList<Leaving>()

    init {
        phone.onTaken = { taken ->
            goingOn?.cancel()
            if (taken) taken(HELD_TEXT) else goOnWhenGiven(FREE_TRIES)
        }
        phone.onPlaces = ::placesChanged
        phone.onNetwork = ::pathChanged
    }

    // The screen

    /** "Start a call" was pressed: the call's screen that opens now starts it. */
    fun press() {
        pressedAt = time.now
    }

    fun appeared(nodeId: Int?) {
        if (isOn) return
        now = CallScreenState(nodeId = nodeId, place = now.place, places = now.places)
        val isPressed = pressedAt?.let { time.now - it < PRESS_LASTS_MS } ?: false
        pressedAt = null
        // The first time, and after a link, a call is explained and waits for its button.
        if (isPressed && phone.isExplained) start()
    }

    /** The screen is gone: the call ends here, and what was said last goes out. */
    fun closed() {
        attempt += 1
        val wasOn = isOn || session != null
        session?.leave()
        val node = now.nodeId
        now = CallScreenState(place = now.place, places = now.places)
        letGo()
        if (wasOn) didEnd(node)
        signOutWaits?.let {
            signOutWaits = null
            signOut(it)
        }
    }

    fun start() {
        if (isOn || session != null) return
        now = CallScreenState(nodeId = now.nodeId, place = now.place, places = now.places)
        if (isRecording()) {
            now = now.copy(problem = CallProblem(RECORDING_TEXT))
            return
        }
        attempt += 1
        val attempt = attempt
        now = now.copy(phase = CallScreenState.Phase.STARTING)
        // First the microphone: every start uses one of the few transcription
        // secrets an account gets in an hour.
        if (phone.isMicrophoneAllowed) return begin(attempt)
        now = now.copy(asksForMicrophone = true)
        phone.askForMicrophone { allowed ->
            if (attempt != this.attempt) return@askForMicrophone
            now = now.copy(asksForMicrophone = false)
            if (allowed) begin(attempt) else fail(attempt, CallProblem(MICROPHONE_OFF_TEXT, CallProblem.Help.PHONE_SETTINGS))
        }
    }

    fun mute(on: Boolean) {
        session?.mute(on)
        sound?.mute(on)
        if (now.phase == CallScreenState.Phase.STARTING && sound != null) {
            startsMuted = on
            phone.show(card())
        }
    }

    /** The notification has "End" already while the call starts: then its page goes, as if it were left. */
    fun end() {
        if (now.phase == CallScreenState.Phase.STARTING) {
            closed()
            openThread(null)
        } else {
            session?.end()
        }
    }

    fun choose(place: CallPlace) {
        isOnlyAloud = false
        phone.choose(place)
        lookAtPlaces()
    }

    // Starting

    private fun fail(attempt: Int, problem: CallProblem) {
        if (attempt != this.attempt) return
        now = now.copy(phase = CallScreenState.Phase.BEFORE, problem = problem, held = null)
        letGo()
    }

    private fun begin(attempt: Int) {
        willStart()
        startsMuted = false
        val mixer = CallMixer()
        val sound: CallSound
        try {
            phone.show(card())
            phone.open()
            sound = phone.makeSound()
            this.sound = sound
            lookAtPlaces()
            sound.start(mixer)
        } catch (_: Exception) {
            // The phone's sound is given back also when it was only half taken.
            if (this.sound == null) phone.close()
            return fail(attempt, CallProblem(NO_MICROPHONE_TEXT))
        }
        val network = makeNetwork()
        this.network = network
        val nodeId = now.nodeId
        val body = buildJsonObject { if (nodeId != null) put("node_id", nodeId) }
        network.post(CallPath.START, body, START_MS) { answer ->
            if (attempt != this.attempt) return@post
            when (answer) {
                is CallAnswer.Ok -> {
                    val started = CallStart.of(answer.body)
                    if (started == null) fail(attempt, CallProblem(UNREACHABLE_TEXT)) else goLive(started, sound, mixer, network)
                }
                is CallAnswer.Failed -> fail(attempt, problem(answer.failure))
            }
        }
    }

    private fun problem(failure: CallFailure) = CallProblem(
        failure.text ?: UNREACHABLE_TEXT,
        if (failure.body.string("code") == VoiceAIBlock.CODE) CallProblem.Help.ACCOUNT_SETTINGS else CallProblem.Help.NONE,
    )

    private fun goLive(started: CallStart, sound: CallSound, mixer: CallMixer, network: Net) {
        val queue = CallRecordingQueue(network, time)
        val player = CallPlayer(time, mixer, network::loadSound)
        val last = Leaving(queue)
        leaving += last
        var mine: CallSession? = null // not yet, while the session is made
        val session = CallSession(
            time, network, queue, player, CallTiming(time, report), started, now.nodeId,
            // A call that was left may still report: the next one hears nothing of it.
            onView = { if (this.session === mine) show(it) },
            onOver = { if (this.session === mine) ended(it) },
        )
        mine = session
        this.session = session
        last.session = session
        wave = session.wave
        // From the press on End the microphone is off, also while the last words
        // are still on their way.
        session.onDeaf = {
            last.begin()
            if (this.session === session) closeSound()
        }
        session.onSettled = last::settled
        sound.onFrame = session::frame
        sound.onLost = { session.microphoneLost(now.held) }
        sound.onBack = session::microphoneBack
        phone.isExplained = true
        now = now.copy(phase = CallScreenState.Phase.LIVE)
        // What happened while the call began: the sound was taken, the microphone brought
        // nothing, "Mute" was pressed.
        if (now.held != null || sound.isLost) session.microphoneLost(now.held)
        if (startsMuted) session.mute(true)
        startsMuted = false
        phone.show(card())
        if (knowsPath && path == null) session.networkLost()
    }

    // What the call says

    private fun show(view: CallPicture) {
        if (now.phase == CallScreenState.Phase.OVER) return
        if (view.node != null) onEntry()
        val isEnding = view.state == CallPicture.State.ENDING || view.state == CallPicture.State.ENDED
        now = now.copy(
            picture = view, nodeId = view.node ?: now.nodeId,
            phase = if (isEnding) CallScreenState.Phase.ENDING else CallScreenState.Phase.LIVE,
        )
        phone.show(card())
    }

    private fun ended(outcome: CallOutcome) {
        if (outcome.node != null) onEntry()
        now = now.copy(phase = CallScreenState.Phase.OVER, over = outcome, nodeId = outcome.node ?: now.nodeId)
        // The words said last are tried on, and stand on the screen meanwhile.
        if (outcome.trying) return
        letGo()
        didEnd(now.nodeId)
        if (outcome.reason == CallEndReason.PERSON && outcome.unsaved == null) openThread(now.nodeId)
    }

    private fun card(): CallCard {
        val picture = now.picture
        val word = when {
            now.held != null -> "No microphone"
            now.phase == CallScreenState.Phase.STARTING || picture == null -> "Starting"
            else -> word(picture.state)
        }
        val isEnding = !now.isOn || now.phase == CallScreenState.Phase.ENDING
        return CallCard(
            if (isEnding) word(CallPicture.State.ENDING) else word,
            isMuted = picture?.muted ?: startsMuted, isHeld = now.held != null && !isEnding, isEnding = isEnding,
        )
    }

    // Letting go

    private fun closeSound() {
        val sound = sound ?: return
        this.sound = null
        notHeld()
        isOnlyAloud = false
        sound.stop {
            // Another call may have begun meanwhile.
            if (this.sound == null) phone.close()
        }
    }

    private fun letGo() {
        closeSound()
        session = null
        network = null
        wave = null
        look()
    }

    /**
     * The notification stays until the last words and recordings are sent: without
     * it Android lets the app sleep as soon as another one is in front.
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

    /** The call that is on, and those that were left. */
    private fun calls(): List<CallSession> = (leaving.mapNotNull { it.session } + listOfNotNull(session)).distinct()

    private fun look() {
        leaving.removeAll { last -> last.isDone.also { if (it) last.stopWaiting() } }
        if (!isOn) phone.show(if (leaving.isEmpty()) null else card())
    }

    /**
     * The app was swiped away: a call that is on ends, and one that only starts doesn't
     * begin. The end is an ordinary one: with the notification Android lets the app go
     * on, so the last words are tried until they are saved, as after "End". A call that
     * is ending already goes on with that; its words are on their way once.
     */
    fun appCloses() {
        session?.let { return it.leave() }
        if (!isOn) return
        attempt += 1
        now = CallScreenState(nodeId = now.nodeId, place = now.place, places = now.places)
        letGo()
    }

    // Signing out

    /** Signed out: nothing more can be sent for this account. */
    fun signedOut() {
        attempt += 1
        val calls = calls()
        leaving.forEach { it.stopWaiting() }
        leaving.clear()
        calls.forEach { it.drop() }
        now = CallScreenState(place = now.place, places = now.places)
        signOutWaits = null
        letGo()
    }

    /**
     * The server no longer takes the sign-in. The words said last are nowhere but
     * here: the call ends by its own next answer and shows them, and the app
     * signs out when the page is left.
     */
    fun waitsWithSignOut(event: ApiEvent): Boolean {
        if (session == null && !(now.phase == CallScreenState.Phase.OVER && now.over?.unsaved != null)) return false
        signOutWaits = event
        now = now.copy(isSignedOut = true)
        return true
    }

    // Another app has the sound, and the places

    private fun taken(why: String) {
        val sound = sound ?: return
        if (now.held != null) return
        now = now.copy(held = why)
        heldSince = time.now
        heldTooLong = time.after(CallRules.NOBODY_SPOKE_MS) { endIfHeldTooLong() }
        sound.hold()
        phone.show(card())
    }

    /**
     * Three minutes without a word end a call, also when Loore was in the middle of
     * its answer: after an hour on the phone nobody expects it to go on aloud.
     */
    private fun endIfHeldTooLong(): Boolean {
        val session = session ?: return false
        if (now.held == null || time.now - heldSince < CallRules.NOBODY_SPOKE_MS) return false
        session.end(CallEndReason.QUIET)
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

    /** Never aloud in place of a headset: that takes the person's "Continue". */
    private fun goOnByItself(): Boolean = !isOnlyAloud && goOn()

    /** "Continue". While the other app still has the sound it can't, and the call waits on. */
    fun goOn(): Boolean {
        val sound = sound ?: return false
        // First of all: the phone may have slept, and no timer came.
        if (now.held == null || endIfHeldTooLong()) return false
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
        phone.show(card())
        return now.held == null
    }

    private fun placesChanged(onlyAloud: Boolean) {
        lookAtPlaces()
        if (!hasSound) return
        if (onlyAloud) {
            isOnlyAloud = true
            // In a phone call, too: after it only the person's press goes on aloud.
            if (now.held == null) taken(ONLY_ALOUD_TEXT) else now = now.copy(held = ONLY_ALOUD_TEXT)
        } else if (isOnlyAloud && now.place.kind == CallPlace.Kind.HEADSET) {
            isOnlyAloud = false
            if (!goOn() && now.held != null) now = now.copy(held = HELD_TEXT)
        }
    }

    private fun lookAtPlaces() {
        now = now.copy(place = phone.place, places = phone.places)
    }

    // The network

    /** From Wi-Fi to the mobile network in the middle of a call. */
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
        const val UNREACHABLE_TEXT = "Loore can't be reached. Check your connection, then start the call again."
        const val MICROPHONE_OFF_TEXT =
            "Microphone access is off for Loore. Turn it on in Settings → Apps → Loore → Permissions → Microphone, " +
                "then start the call again."
        const val NO_MICROPHONE_TEXT = "Loore can't use the microphone right now. Try again in a moment."
        const val RECORDING_TEXT = "A recording is still running. Stop it, then start the call."

        /** The microphone brings nothing (the web's words). */
        const val MICROPHONE_LOST_TEXT =
            "Loore can't hear you: the microphone was disconnected, or another app is using it. The call goes on when it is back."

        /** A phone call or another app has the sound: "Continue" is on the screen. */
        const val HELD_TEXT = "Loore can't hear you: a phone call or another app has the microphone. Press Continue to go on."

        /** A headset went away from a device that can't be held to the ear. */
        const val ONLY_ALOUD_TEXT = "Your headphones are gone. Press Continue to go on aloud."

        private const val START_MS = 60_000L

        /** A press is for the page it leads to, not for a visit minutes later (the web's). */
        private const val PRESS_LASTS_MS = 5000.0

        // INTRODUCED HEURISTICS: the sound is free again, and Android doesn't give it yet.
        private const val FREE_AGAIN_MS = 500.0
        private const val FREE_TRIES = 10

        /** INTRODUCED HEURISTIC: so long the last words and recordings keep the app awake. */
        const val LAST_WORDS_FOR_MS = 180_000.0

        /** What the call does, in a word: on the screen and in the notification. */
        fun word(state: CallPicture.State): String = when (state) {
            CallPicture.State.LISTENING -> "Listening"
            CallPicture.State.MUTED -> "Muted"
            CallPicture.State.THINKING -> "Thinking"
            CallPicture.State.SPEAKING -> "Speaking"
            CallPicture.State.RECONNECTING -> "Reconnecting"
            CallPicture.State.NO_MICROPHONE -> "No microphone"
            CallPicture.State.ENDING, CallPicture.State.ENDED -> "Ending"
        }
    }
}
