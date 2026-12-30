package org.loore.core.call

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Whole simulated calls, in simulated time, through this app's own code (not
 * the engine alone): a network that breaks and comes back, a transcription
 * connection that drops, mutes, a phone call that takes the microphone, Stop at any
 * moment, and a screen that goes away in the middle of one. "Every word stands in the
 * thread once" must hold (`frontend/src/call/simulation.js`, the same check).
 */
class CallSimulationTest {
    /** Fixed seeds, so a failure is always the same one. */
    private fun problems(seeds: IntRange, options: CallSimulation.Options): List<String> = seeds.mapNotNull { seed ->
        val result = CallSimulation(seed, options).run()
        if (result.problems.isEmpty()) null else "seed $seed: ${result.problems.joinToString("; ")}"
    }

    @Test
    fun callsWithEverythingThatCanBreak() {
        assertEquals(emptyList<String>(), problems(1..25, CallSimulation.Options()))
    }

    @Test
    fun callsThatEndWhenTheScreenGoesAway() {
        assertEquals(emptyList<String>(), problems(1..15, CallSimulation.Options(leaves = true)))
    }

    @Test
    fun theLiveTimeIsUsedUpAndTheRecordingGoesOn() {
        val options = CallSimulation.Options(
            limitAfterMs = 6000.0, transcriptionFails = false, networkFails = false, phoneTroubles = false, mutes = false,
            listening = 0.0, failed = 0.0,
        )
        assertEquals(emptyList<String>(), problems(1..10, options))
        val over = (1..10).flatMap { CallSimulation(it, options).run().over }.map { it.how }
        assertTrue("$over", CallOver.Recording(CallAlone.LIMIT) in over)
    }

    @Test
    fun aWholeConversation() {
        val options = CallSimulation.Options(
            conversation = true, transcriptionFails = false, networkFails = false, phoneTroubles = false,
        )
        assertEquals(emptyList<String>(), problems(1..5, options))
        val results = (1..5).map { CallSimulation(it, options).run() }
        assertTrue(results.sumOf { it.waits.size } >= 10)
    }
}
