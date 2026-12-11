package org.loore.core.audio

/**
 * The microphone at the record tap (the iPhone's `ensureMicrophone`, Voice
 * and dictation): granted → go on; not yet asked → ask; refused → say how to
 * turn it on (8 s) and go no further.
 *
 * Found on the emulator: after "Don't allow" the Voice screen said nothing.
 */
object MicrophoneAccess {
    /** Android's path to the switch, in place of the iPhone's Settings → Loore → Microphone. */
    const val OFF_MESSAGE =
        "Microphone access is off for Loore. Turn it on in Settings → Apps → Loore → Permissions → Microphone, then try again."

    suspend fun ensure(granted: Boolean, request: suspend () -> Boolean, toast: (String, Double) -> Unit): Boolean {
        if (granted) return true
        if (request()) return true
        toast(OFF_MESSAGE, 8.0)
        return false
    }
}
