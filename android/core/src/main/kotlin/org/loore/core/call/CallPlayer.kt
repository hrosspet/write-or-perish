package org.loore.core.call

/** What answers a request for a part of Loore's speech. */
sealed interface CallLoaded {
    class Samples(val samples: FloatArray) : CallLoaded

    /** `mayPass`: trying again may help. */
    data class Failed(val mayPass: Boolean) : CallLoaded
}

/**
 * Loore's voice in a live call (the web's `call/player.js`): loads the parts of
 * a reply and hands them to the mixer in their order. One reply at a time; what
 * arrives for one that was silenced is never heard.
 */
class CallPlayer(
    private val time: CallTime,
    val mixer: CallMixer = CallMixer(),
    private val load: (url: String, done: (CallLoaded) -> Unit) -> Unit,
) : CallVoicePlaying {
    override var onSounding: ((Int) -> Unit)? = null
    override var onHeard: ((Int, Int) -> Unit)? = null

    private class Reply(val id: Int) {
        /** The parts asked for; null while one loads, empty when it could not be loaded. */
        val parts = HashMap<Int, FloatArray?>()
        var added = 0
        var heard = 0
        var isBegun = false
        var isOut = false
    }

    private var reply: Reply? = null
    private var looking: CallTimer? = null

    override fun load(replyId: Int, index: Int, url: String) {
        if (reply?.id != replyId) {
            silence()
            reply = Reply(replyId)
        }
        val reply = reply ?: return
        if (index in reply.parts) return
        reply.parts[index] = null
        fetch(reply, index, url, time.now, 1)
    }

    private fun fetch(reply: Reply, index: Int, url: String, since: Double, tries: Int) {
        load(url) { loaded ->
            if (this.reply === reply) take(loaded, reply, index, url, since, tries)
        }
    }

    private fun take(loaded: CallLoaded, reply: Reply, index: Int, url: String, since: Double, tries: Int) {
        if (loaded is CallLoaded.Failed) {
            val wait = minOf(2000.0, 300.0 * tries)
            if (if (loaded.mayPass) time.now + wait - since < TRY_FOR_MS else tries < TRIES) {
                time.after(wait) { if (this.reply === reply) fetch(reply, index, url, since, tries + 1) }
                return
            }
        }
        reply.parts[index] = (loaded as? CallLoaded.Samples)?.samples ?: FloatArray(0)
        addParts(reply)
    }

    /** The parts that are here, in their order. */
    private fun addParts(reply: Reply) {
        while (true) {
            val samples = reply.parts[reply.added] ?: break
            val skip = if (reply.added == 0) CallMixer.silenceBefore(samples) else 0
            mixer.add(if (skip > 0) samples.copyOfRange(skip, samples.size) else samples)
            reply.added += 1
        }
        look()
    }

    override fun begin(replyId: Int) {
        val reply = reply ?: return
        if (reply.id != replyId || reply.isBegun) return
        reply.isBegun = true
        mixer.begin()
        look()
    }

    /** Looks how far the voice has come, while there is something to be heard. */
    private fun look() {
        val reply = reply ?: return
        if (!reply.isBegun || looking != null) return
        if (!reply.isOut && mixer.isOut) {
            reply.isOut = true
            onSounding?.invoke(reply.id)
        }
        // What the calls below change may be this reply itself.
        while (this.reply === reply && reply.heard < mixer.partsHeard) {
            reply.heard += 1
            onHeard?.invoke(reply.id, reply.heard - 1)
        }
        if (this.reply !== reply || reply.heard >= reply.added) return
        looking = time.after(LOOK_EVERY_MS) {
            looking = null
            look()
        }
    }

    override fun quieter() = mixer.fade(CallMixer.QUIET)
    override fun hold() = mixer.hold()
    override fun louder() = if (mixer.isHeld) mixer.goOn() else mixer.fade(1f)

    override fun silence() {
        reply = null
        looking?.cancel()
        looking = null
        mixer.silence()
    }

    override fun position(): CallPosition? = mixer.position()
    override val isSounding: Boolean get() = mixer.isSounding
    override fun latest(count: Int): FloatArray = mixer.latest(count)
    override fun close() = silence()

    companion object {
        // INTRODUCED HEURISTICS. A part that can't be loaded is a hole in what Loore
        // says. The web gives up after three quick tries; a phone that goes from Wi-Fi
        // to the mobile network needs some seconds.
        const val TRY_FOR_MS = 15_000.0
        const val TRIES = 3 // when the server says no
        const val LOOK_EVERY_MS = 40.0
    }
}
