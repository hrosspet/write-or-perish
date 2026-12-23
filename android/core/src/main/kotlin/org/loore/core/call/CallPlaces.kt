package org.loore.core.call

/**
 * Where a call's sound goes: the loudspeaker, the phone at the ear, or a
 * headset (`docs/LIVE-CALL.md`, "Android"). [id]: the headset's number, to
 * choose it.
 */
data class CallPlace(val kind: Kind, val name: String, val id: Int? = null) {
    enum class Kind { HEADSET, PHONE, SPEAKER }

    companion object {
        val SPEAKER = CallPlace(Kind.SPEAKER, "Speaker")
        val PHONE = CallPlace(Kind.PHONE, "Phone")

        fun headset(name: String?, id: Int) = CallPlace(Kind.HEADSET, name?.trim()?.ifEmpty { null } ?: "Headphones", id)

        private fun headset(places: List<CallPlace>, name: String? = null) =
            places.firstOrNull { it.kind == Kind.HEADSET && (name == null || it.name == name) }

        /** A call begins: a headset that is connected, else the loudspeaker. */
        fun first(places: List<CallPlace>): CallPlace = headset(places) ?: SPEAKER

        /**
         * The devices have changed from [before] to [places]: where the sound goes
         * that went to [now]. A headset that connects takes over. One that goes away
         * hands over to another one or to the earpiece, never to the loudspeaker:
         * Loore would say private things aloud among other people. Null: there is
         * neither (a tablet), and the call waits.
         *
         * A headset is known by its name: a phone that numbers its devices anew has
         * none that connects, and the person's own choice of another place stays.
         */
        fun next(now: CallPlace, before: List<CallPlace>, places: List<CallPlace>): CallPlace? {
            places.firstOrNull { it.kind == Kind.HEADSET && headset(before, it.name) == null }?.let { return it }
            if (now in places || now.kind == Kind.SPEAKER) return now
            return headset(places, now.name) ?: headset(places) ?: PHONE.takeIf { it in places } ?: SPEAKER.takeIf { now.kind == Kind.PHONE }
        }
    }
}

/**
 * Whether another app has the sound: a phone call that was taken, an app that
 * plays. While the phone only rings the call goes on: many a call is
 * not taken. An app that took the sound for good never gives it back by itself:
 * then the person's "Continue" does it ([reset]).
 */
class CallTaken(private val time: CallTime, private val onChange: (Boolean) -> Unit) {
    /** What the phone is doing. */
    enum class Mode { OURS, RINGING, PHONE_CALL }

    var isTaken = false
        private set

    private var mode = Mode.OURS
    private var hasFocus = true
    private var asking: CallTimer? = null

    fun mode(value: Mode) {
        mode = value
        look()
    }

    fun focus(has: Boolean) {
        hasFocus = has
        look()
    }

    /** The call has the sound (again). */
    fun reset() {
        asking?.cancel()
        asking = null
        mode = Mode.OURS
        hasFocus = true
        isTaken = false
    }

    private fun look() {
        val now = mode == Mode.PHONE_CALL || (!hasFocus && mode != Mode.RINGING)
        asking?.cancel()
        asking = null
        if (now == isTaken) return
        // The ringing takes the sound a moment before the phone says that it rings.
        if (now && mode == Mode.OURS) {
            asking = time.after(SETTLE_MS) {
                asking = null
                tell(true)
            }
        } else {
            tell(now)
        }
    }

    private fun tell(taken: Boolean) {
        isTaken = taken
        onChange(taken)
    }

    companion object {
        /** INTRODUCED HEURISTIC. */
        const val SETTLE_MS = 300.0
    }
}
