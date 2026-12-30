package org.loore.core.call

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

/** Where the sound goes (the iPhone's `CallPlaceTests`). */
class CallPlaceTest {
    private val buds = CallPlace.headset("Buds", 7)
    private val cable = CallPlace.headset("Cable", 8)
    private val speaker = CallPlace.SPEAKER
    private val phone = CallPlace.PHONE

    @Test
    fun aCallBeginsInTheHeadsetOrAloud() {
        assertEquals(speaker, CallPlace.first(listOf(phone, speaker)))
        assertEquals(buds, CallPlace.first(listOf(buds, phone, speaker)))
    }

    @Test
    fun aHeadsetThatConnectsTakesOver() {
        assertEquals(buds, CallPlace.next(phone, listOf(phone, speaker), listOf(buds, phone, speaker)))
        assertEquals(cable, CallPlace.next(buds, listOf(buds, phone, speaker), listOf(buds, cable, phone, speaker)))
    }

    @Test
    fun aHeadsetThatGoesAwayNeverHandsOverToTheLoudspeaker() {
        assertEquals(phone, CallPlace.next(buds, listOf(buds, phone, speaker), listOf(phone, speaker)))
        assertEquals(cable, CallPlace.next(buds, listOf(buds, cable, phone, speaker), listOf(cable, phone, speaker)))
        assertNull("a tablet has no earpiece: the call waits", CallPlace.next(buds, listOf(buds, speaker), listOf(speaker)))
    }

    @Test
    fun whatThePersonChoseStays() {
        // The loudspeaker was chosen while a headset is connected; it goes away.
        assertEquals(speaker, CallPlace.next(speaker, listOf(buds, phone, speaker), listOf(phone, speaker)))
        assertEquals(phone, CallPlace.next(phone, listOf(buds, phone, speaker), listOf(phone, speaker)))
        // A cable takes the earpiece away on some phones.
        assertEquals(speaker, CallPlace.next(phone, listOf(phone, speaker), listOf(speaker)))
        // The headset is still the same one when the phone gives it another number.
        val same = CallPlace.headset("Buds", 9)
        assertEquals(speaker, CallPlace.next(speaker, listOf(buds, phone, speaker), listOf(same, phone, speaker)))
        assertEquals(same, CallPlace.next(buds, listOf(cable, buds, phone, speaker), listOf(cable, same, phone, speaker)))
    }
}

/** Who has the sound. */
class CallTakenTest {
    private val time = SimulatedTime()
    private val told = ArrayList<Boolean>()
    private val taken = CallTaken(time) { told += it }

    @Test
    fun whileThePhoneRingsTheCallGoesOn() {
        taken.focus(false) // the ringing takes it, and only then the phone says that it rings
        time.pass(100.0)
        taken.mode(CallTaken.Mode.RINGING)
        time.pass(20_000.0)
        assertEquals(emptyList<Boolean>(), told)
        // Not taken: the sound comes back in either order.
        taken.mode(CallTaken.Mode.OURS)
        time.pass(100.0)
        taken.focus(true)
        time.pass(5000.0)
        assertEquals(emptyList<Boolean>(), told)
    }

    @Test
    fun aPhoneCallThatWasTaken() {
        taken.focus(false)
        taken.mode(CallTaken.Mode.RINGING)
        time.pass(3000.0)
        taken.mode(CallTaken.Mode.PHONE_CALL)
        assertEquals(listOf(true), told)
        time.pass(60_000.0)
        taken.mode(CallTaken.Mode.OURS)
        assertEquals("the sound isn't back yet", listOf(true), told)
        taken.focus(true)
        assertEquals(listOf(true, false), told)
    }

    @Test
    fun anotherAppThatPlays() {
        taken.focus(false)
        time.pass(CallTaken.SETTLE_MS + 1)
        assertEquals(listOf(true), told)
        taken.focus(true)
        assertEquals(listOf(true, false), told)
    }

    @Test
    fun takenBackByThePerson() {
        taken.focus(false)
        time.pass(1000.0)
        taken.reset()
        assertFalse(taken.isTaken)
        time.pass(1000.0)
        assertEquals(listOf(true), told)
        taken.focus(false)
        time.pass(1000.0)
        assertEquals("and taken once more", listOf(true, true), told)
    }
}

/** The phone's sound with engines that only pretend (the iPhone's `PhoneCallSoundTests`). */
class PhoneCallSoundTest {
    internal class Engine(private val fails: Boolean = false) : CallSoundEngine {
        var isRunning = false
        var isMuted = false
        var hasMicrophone = false
        var heard: ((ShortArray) -> Unit)? = null
        var silenced: ((Boolean) -> Unit)? = null
        var broken: ((String) -> Unit)? = null

        override fun start(
            mixer: CallMixer, heard: (ShortArray) -> Unit, silenced: (Boolean) -> Unit, broken: (String) -> Unit,
        ) {
            if (fails) throw IllegalStateException("no input")
            isRunning = true
            hasMicrophone = true
            this.heard = heard
            this.silenced = silenced
            this.broken = broken
        }

        override fun mute(on: Boolean) {
            isMuted = on
        }

        override fun stopMicrophone() {
            hasMicrophone = false
        }

        override fun stop() {
            isRunning = false
            hasMicrophone = false
        }

        fun hear() = heard!!(ShortArray(CallVoice.FRAME))
    }

    private val time = SimulatedTime()
    private val engines = ArrayList<Engine>()
    private var fails = false
    private var frames = 0
    private val said = ArrayList<String>()
    private val sound = PhoneCallSound(time, onThread = { it() }) { Engine(fails).also { engines += it } }.apply {
        onFrame = { frames += 1 }
        onLost = { said += "lost" }
        onBack = { said += "back" }
    }

    @Test
    fun aPhoneCallTakesTheMicrophoneAndItGoesOnMuted() {
        sound.start(CallMixer())
        engines[0].hear()
        assertEquals(1, frames)
        sound.mute(true)

        sound.hold()
        assertFalse(engines[0].isRunning)
        assertEquals(listOf("lost"), said)
        engines[0].hear()
        assertEquals("what an old engine still sends is ignored", 1, frames)
        time.pass(60_000.0)
        assertEquals("nothing is tried while another app has the sound", 1, engines.size)

        fails = true
        assertThrows(IllegalStateException::class.java) { sound.goOn() }
        time.pass(60_000.0)
        assertEquals("it still waits", 2, engines.size)

        fails = false
        sound.goOn()
        assertTrue(engines[2].isMuted)
        assertEquals("muted, no frame comes to say it", listOf("lost", "back"), said)
        engines[2].hear()
        assertEquals(listOf("lost", "back"), said)
    }

    /** The recording hears it at once, on the sound's own thread, and nothing while the microphone isn't ours. */
    @Test
    fun theRecordingHearsTheSameMicrophone() {
        var heard = 0
        sound.onSound = { heard += 1 }
        sound.start(CallMixer())
        engines[0].hear()
        assertEquals(1, heard)
        engines[0].silenced!!(true)
        engines[0].hear()
        assertEquals("the silence of another app's microphone", 1, heard)
        engines[0].silenced!!(false)
        sound.hold()
        engines[0].hear()
        assertEquals(1, heard)
        sound.goOn()
        engines[1].hear()
        assertEquals(2, heard)
        sound.stop {}
        engines[1].hear()
        assertEquals("after Stop there is nothing", 2, heard)
    }

    /** Both open, and stop again at once, and so on. */
    @Test
    fun tryingAgainHasALimit() {
        sound.start(CallMixer())
        repeat(10) { engines.last().broken!!("dead object") }
        assertEquals(1 + PhoneCallSound.AT_ONCE, engines.size)
        assertEquals("the screen says so", listOf("lost"), said)
        time.pass(PhoneCallSound.AGAIN_EVERY_MS + 1)
        assertEquals(2 + PhoneCallSound.AT_ONCE, engines.size)
        repeat(10) { engines.last().broken!!("dead object") }
        assertEquals("from then on each waits", 2 + PhoneCallSound.AT_ONCE, engines.size)

        // It works at last, and the next time is an ordinary one.
        time.pass(PhoneCallSound.AGAIN_EVERY_MS + 1)
        engines.last().hear()
        assertEquals(listOf("lost", "back"), said)
        val before = engines.size
        engines.last().broken!!("dead object")
        assertEquals(before + 1, engines.size)
    }

    @Test
    fun nothingHeardForTwoSecondsIsSaidAlsoWhenTheMicrophoneWasJustOpened() {
        sound.start(CallMixer())
        engines[0].hear()
        time.pass(1500.0)
        engines[0].broken!!("dead object")
        assertEquals(2, engines.size)
        time.pass(1100.0)
        assertEquals(listOf("lost"), said)
    }

    @Test
    fun aMicrophoneThatBringsNothingIsOpenedAgain() {
        sound.start(CallMixer())
        fails = true
        time.pass(2600.0)
        assertEquals(listOf("lost"), said)
        assertTrue(engines.size > 1)
        fails = false
        time.pass(4000.0)
        engines.last().hear()
        assertEquals(listOf("lost", "back"), said)
    }

    /** The ordinary microphone takes over within seconds, whatever this one's trouble is. */
    @Test
    fun oneThatBringsNothingGivesUp() {
        for (trouble in listOf("silent", "does not start", "stops again")) {
            engines.clear()
            said.clear()
            fails = false
            var gaveUpAt: Double? = null
            val sound = PhoneCallSound(time, onThread = { it() }) { Engine(fails).also { engines += it } }
            val from = time.now
            sound.onGaveUp = { gaveUpAt = time.now - from }
            sound.start(CallMixer())
            fails = trouble == "does not start"
            repeat(80) {
                if (trouble == "stops again") engines.last().broken!!("dead object")
                time.pass(100.0)
            }
            assertEquals(trouble, PhoneCallSound.GIVE_UP_AFTER_MS, gaveUpAt!!, PhoneCallSound.LOOK_EVERY_MS)
            assertFalse(sound.hasWorked)
            assertFalse("nothing of it stays open", engines.any { it.isRunning })
            val tried = engines.size
            time.pass(60_000.0)
            assertEquals("and nothing is tried any more", tried, engines.size)
        }
    }

    @Test
    fun oneThatHasWorkedGivesUpTooAndSaysSo() {
        var gaveUp = 0
        sound.onGaveUp = { gaveUp += 1 }
        sound.start(CallMixer())
        repeat(100) {
            engines[0].hear()
            time.pass(20.0)
        }
        assertTrue(sound.hasWorked)
        time.pass(5000.0)
        assertEquals("a headset may need a moment", 0, gaveUp)
        time.pass(1500.0)
        assertEquals(1, gaveUp)
    }

    /** Muted, held by a phone call, or silent for another app: that is no dead microphone. */
    @Test
    fun noneOfTheseGivesUp() {
        var gaveUp = 0
        sound.onGaveUp = { gaveUp += 1 }
        sound.start(CallMixer())
        sound.mute(true)
        time.pass(60_000.0)
        sound.mute(false)
        engines.last().hear()
        sound.hold()
        time.pass(60_000.0)
        sound.goOn()
        engines.last().hear()
        engines.last().silenced!!(true)
        repeat(200) {
            engines.last().hear()
            time.pass(100.0)
        }
        assertEquals(0, gaveUp)
    }

    @Test
    fun aPlayerThatBreaksIsOpenedAgainWithoutAWord() {
        sound.start(CallMixer())
        engines[0].broken!!("dead object")
        assertEquals(2, engines.size)
        assertFalse(engines[0].isRunning)
        engines[0].broken!!("dead object")
        assertEquals("the old one's trouble is over", 2, engines.size)
        engines[1].hear()
        assertEquals(emptyList<String>(), said)
    }

    /** Another app records: Android gives silence, and says when that is over. */
    @Test
    fun anotherAppHasTheMicrophone() {
        sound.start(CallMixer())
        engines[0].hear()
        engines[0].silenced!!(true)
        assertEquals(listOf("lost"), said)
        repeat(200) {
            engines[0].hear()
            time.pass(20.0)
        }
        assertEquals("the silence isn't the person's", 1, frames)
        assertEquals("the microphone stays open", 1, engines.size)
        engines[0].silenced!!(false)
        engines[0].hear()
        assertEquals(listOf("lost", "back"), said)
        assertEquals(2, frames)
    }

    /** Muted, the microphone is off: that is no dead one. */
    @Test
    fun mutedNothingIsOpenedAgain() {
        sound.start(CallMixer())
        sound.mute(true)
        time.pass(60_000.0)
        assertEquals(1, engines.size)
        assertEquals(emptyList<String>(), said)
    }

    @Test
    fun atTheEndTheMicrophoneGoesOffAtOnceAndTheRestAfterTheFade() {
        sound.start(CallMixer())
        var isDone = false
        sound.stop { isDone = true }
        assertFalse(engines[0].hasMicrophone)
        assertTrue("Loore's voice fades out", engines[0].isRunning)
        assertFalse(isDone)
        time.pass(PhoneCallSound.FADE_OUT_MS + 1)
        assertFalse(engines[0].isRunning)
        assertTrue(isDone)
        time.pass(60_000.0)
        assertEquals(1, engines.size)
    }
}

class CallLanguageTest {
    @Test
    fun thePhonesLanguagesAreTheHint() {
        assertEquals("cs, en;q=0.9, de;q=0.8", LiveCallNetwork.hint(listOf("cs-CZ", "en-GB", "en-US", "de")))
        assertEquals("en", LiveCallNetwork.hint(listOf("en_US")))
        assertEquals("", LiveCallNetwork.hint(emptyList()))
    }
}

class CallResampleTest {
    private fun tone(hz: Double, rate: Int, count: Int) = FloatArray(count) { sin(2 * PI * hz * it / rate).toFloat() }

    @Test
    fun speechAtAnotherRateKeepsItsLengthAndItsTones() {
        for (rate in listOf(44_100, 48_000, 16_000)) {
            val out = CallPcm.resampled(tone(1000.0, rate, rate), rate)
            assertEquals(CallVoice.RATE.toDouble(), out.size.toDouble(), 1.0)
            val expected = tone(1000.0, CallVoice.RATE, CallVoice.RATE)
            for (i in 200 until out.size - 200) assertEquals("$rate at $i", expected[i], out[i], 0.02f)
        }
    }

    /** What 24 kHz can't hold is gone, not folded down into the voice. */
    @Test
    fun whatIsTooHighGoes() {
        val out = CallPcm.resampled(tone(16_000.0, 48_000, 48_000), 48_000)
        assertTrue(out.drop(200).dropLast(200).all { abs(it) < 0.03 })
    }
}
