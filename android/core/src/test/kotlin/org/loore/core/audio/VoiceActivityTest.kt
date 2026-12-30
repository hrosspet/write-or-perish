package org.loore.core.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test
import org.loore.core.audio.VoiceActivityState.Button
import org.loore.core.audio.VoiceActivityState.Phase

/** The notification's texts and buttons (the iPhone's Live Activity table, design §3.18). */
class VoiceActivityTest {
    /** After a live conversation Record is there at once, and Loore still notes things down. */
    @Test
    fun readyWhileLooreCloses() {
        val state = VoiceActivityState(Phase.READY, closing = true)
        assertEquals("Loore is noting this down", state.title)
        assertEquals(listOf(Button.RECORD), state.buttons)
        assertEquals("Record", state.recordLabel)
        assertEquals("Loore is replying", VoiceActivityState(Phase.REPLYING, closing = true).title)
    }

    @Test
    fun eachPhaseHasTheLiveActivitysTextsAndButtons() {
        val recording = VoiceActivityState(Phase.RECORDING, elapsed = 83, clockRunning = true)
        assertEquals("Recording", recording.title)
        assertNull("the running clock stands there", recording.detail)
        assertEquals(listOf(Button.PAUSE, Button.STOP), recording.buttons)

        val paused = VoiceActivityState(Phase.PAUSED, elapsed = 83)
        assertEquals("Paused", paused.title)
        assertEquals("1:23", paused.detail)
        assertEquals(listOf(Button.RESUME, Button.STOP), paused.buttons)

        val interrupted = VoiceActivityState(Phase.INTERRUPTED, elapsed = 5)
        assertEquals("Recording paused", interrupted.title)
        assertEquals("0:05 · a call or another app took the microphone", interrupted.detail)

        assertEquals("Starting…", VoiceActivityState(Phase.STARTING).title)
        assertEquals(emptyList<Button>(), VoiceActivityState(Phase.STARTING).buttons)
        assertEquals("Sending…", VoiceActivityState(Phase.SENDING).title)
        assertEquals("Thinking…", VoiceActivityState(Phase.THINKING).title)
        assertEquals(emptyList<Button>(), VoiceActivityState(Phase.THINKING).buttons)

        val replying = VoiceActivityState(Phase.REPLYING)
        assertEquals("Loore is replying", replying.title)
        assertEquals("Loore · Voice", replying.detail)
        assertEquals(listOf(Button.RECORD), replying.buttons)
        assertEquals("Record a reply", replying.recordLabel)
        assertEquals("Reply finished", VoiceActivityState(Phase.FINISHED).title)
        assertEquals("Record", VoiceActivityState(Phase.READY).recordLabel)
    }

    /** An account that speaks live: the word is the screen's, and the buttons go with it. */
    @Test
    fun aLiveConversation() {
        fun live(word: String, muted: Boolean = false, held: Boolean = false, phase: Phase = Phase.RECORDING) =
            VoiceActivityState(phase, elapsed = 83, live = VoiceActivityState.Live(word, muted, held))
        assertEquals("Thinking", live("Thinking").title)
        assertEquals("no clock runs", "Loore · Voice", live("Thinking").detail)
        assertEquals(listOf(Button.MUTE, Button.STOP), live("Listening").buttons)
        assertEquals(listOf(Button.UNMUTE, Button.STOP), live("Muted", muted = true).buttons)
        assertEquals(listOf(Button.CONTINUE, Button.STOP), live("No microphone", held = true).buttons)
        val last = VoiceActivityState(Phase.RECORDING, live = VoiceActivityState.Live("Speaking", isLast = true))
        assertEquals("the microphone is off, and Stop ends the answer", listOf(Button.STOP), last.buttons)
        assertEquals("paused by its person", listOf(Button.UNMUTE, Button.STOP), live("Muted", muted = true, phase = Phase.PAUSED).buttons)
    }

    @Test
    fun aChangeWaitingForApprovalTakesRecordAway() {
        val state = VoiceActivityState(Phase.FINISHED, approvalWaiting = true, glean = VoiceActivityState.GleanButton.READY)
        assertFalse(state.offersRecord)
        assertEquals(VoiceActivityState.APPROVAL_WAITING_LINE, state.detail)
        assertEquals(listOf(Button.GLEAN), state.buttons)
    }

    @Test
    fun gleaningHasItsOwnTexts() {
        assertEquals("Gleaning…", VoiceActivityState(Phase.GLEANING).title)
        assertEquals("Loore · Glean", VoiceActivityState(Phase.GLEANING).detail)
        val accepted = VoiceActivityState(Phase.GLEANING, gleanAccepted = true)
        assertEquals("Gleaning", accepted.title)
        assertEquals("Open Loore to read it when it's ready", accepted.detail)
        val ready = VoiceActivityState(Phase.READY, gleaned = true)
        assertEquals("Gleaning ready", ready.title)
        assertEquals("Open Loore to read it", ready.detail)
        assertEquals("the dimmed Glean is not a button", listOf(Button.RECORD),
            VoiceActivityState(Phase.REPLYING, glean = VoiceActivityState.GleanButton.WAITING).buttons)
    }
}
