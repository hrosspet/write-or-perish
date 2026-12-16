package org.loore.core.audio

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

/** The notification updates' gate (found on the emulator: Android dropped the last update). */
@OptIn(ExperimentalCoroutinesApi::class)
class CoalescerTest {
    @Test
    fun aBurstPostsTheFirstAndTheLastValueAndNeverRepeats() = runTest {
        val posted = mutableListOf<String>()
        val gate = Coalescer<String>(backgroundScope, intervalMs = 300) { posted += it }
        gate.offer("Recording")
        runCurrent()
        repeat(10) { gate.offer("Recording 0:0$it") }
        gate.offer("Thinking…")
        gate.offer("Voice")
        runCurrent()
        assertEquals(listOf("Recording"), posted)
        advanceTimeBy(301)
        runCurrent()
        assertEquals("the last value of the burst is posted", listOf("Recording", "Voice"), posted)
        gate.offer("Voice")
        advanceTimeBy(1000)
        runCurrent()
        assertEquals("the same value is not posted again", listOf("Recording", "Voice"), posted)
    }

    @Test
    fun atMostOnePostPerInterval() = runTest {
        val posted = mutableListOf<Int>()
        val gate = Coalescer<Int>(backgroundScope, intervalMs = 300) { posted += it }
        for (i in 1..20) {
            gate.offer(i)
            advanceTimeBy(100)
            runCurrent()
        }
        advanceTimeBy(1000)
        runCurrent()
        assertEquals(20, posted.last())
        assertEquals(true, posted.size <= 8)
    }
}
