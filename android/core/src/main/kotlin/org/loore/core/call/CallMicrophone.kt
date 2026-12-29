package org.loore.core.call

import org.loore.core.audio.PcmSource

/**
 * The live conversation's microphone as the recorder's source: both hear the same.
 * It stays the recording's also when the conversation has given way to it.
 */
class CallMicrophone(private val sound: CallSound) : PcmSource {
    override var onBuffer: ((ShortArray, Int) -> Unit)? = null
    override var onEnd: (() -> Unit)? = null
    override var onFailure: ((String) -> Unit)? = null

    override fun start() {
        val doubler = CallPcm.Doubler()
        sound.onSound = { frame ->
            val samples = doubler.doubled(frame)
            onBuffer?.invoke(samples, samples.size)
        }
    }

    // The conversation opens and closes it, and opens it again after a phone call.
    override fun pause() = Unit
    override fun resume() = Unit

    override fun stop() {
        sound.onSound = null
    }
}
