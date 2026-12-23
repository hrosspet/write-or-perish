package org.loore.core.audio

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Found on the emulator: a refused microphone left the Voice screen silent. */
class MicrophoneAccessTest {
    @Test
    fun grantedGoesOnWithoutAsking() = runBlocking {
        var asked = false
        assertTrue(MicrophoneAccess.ensure(granted = true, request = { asked = true; true }, toast = { _, _ -> error("no toast") }))
        assertFalse(asked)
    }

    @Test
    fun aRefusalSaysHowToTurnItOn() = runBlocking {
        val toasts = mutableListOf<Pair<String, Double>>()
        assertFalse(MicrophoneAccess.ensure(granted = false, request = { false }, toast = { t, d -> toasts += t to d }))
        assertEquals(listOf(MicrophoneAccess.OFF_MESSAGE to 8.0), toasts)
        assertTrue(MicrophoneAccess.ensure(granted = false, request = { true }, toast = { _, _ -> error("no toast") }))
    }
}
