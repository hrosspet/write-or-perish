package org.loore.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordedChunk
import org.loore.core.model.DeletedAccount
import java.io.IOException
import java.nio.file.Files

/** The sign-out question (#763, the iPhone's `SignOutQuestionTests`): asked when unsent audio would go. */
class SignOutQuestionTest : StubbedAppTest() {
    private val root = Files.createTempDirectory("signout").toFile()
    private val uploader = ChunkUploader(root, "KEY", scope).apply {
        transport = { throw IOException("offline") }
        retryDelay = { 1 }
    }

    private val hooks = object : RecordingHooks {
        override fun signedIn(account: Int) { uploader.resumePending(account) }
        override fun signedOutByPerson(account: Int?) = uploader.reset(account)
        override fun signedOutBySystem(deleted: DeletedAccount?) = uploader.hold()
        override fun holdsUnsentAudio(account: Int?) = uploader.holdsUnsentAudio(account)
    }

    private fun queue(account: Int, sid: String) {
        uploader.resumePending(account)
        uploader.open(sid, "/api/drafts/streaming/$sid/audio-chunk")
        uploader.enqueue(sid, RecordedChunk(0, ByteArray(64) { 1 }, 15.0))
    }

    @Test
    fun nothingUnsentMeansNoQuestion() = test {
        app.recordingHooks = hooks
        assertFalse(app.signOutDeletesUnsentAudio)
        assertNull(app.signOutQuestion())
        assertNull(app.signOutQuestion(SignOutQuestion.LOG_OUT))
    }

    @Test
    fun unsentAudioOfThisAccountAsksInTheButtonsWords() = test {
        app.recordingHooks = hooks
        queue(5, "s5")
        assertTrue(app.signOutDeletesUnsentAudio)
        assertEquals(SignOutQuestion.SIGN_OUT, app.signOutQuestion())
        assertEquals(SignOutQuestion.LOG_OUT, app.signOutQuestion(SignOutQuestion.LOG_OUT))
    }

    @Test
    fun anotherAccountsAudioAsksNothingAndStaysAtThisSignOut() = test {
        app.recordingHooks = hooks
        queue(7, "s7")
        uploader.resumePending(5)
        assertNull("account 5 signed in: account 7's audio is not this sign-out's", app.signOutQuestion())
        app.signOut()
        assertTrue(uploader.holdsUnsentAudio(7))
        assertTrue(java.io.File(root, "s7").exists())
    }

    @Test
    fun withNoUserLoadedTheQuestionSaysEveryAccount() = test {
        app.recordingHooks = hooks
        queue(7, "s7")
        app.useForTesting(null)
        // The iPhone's rule: the account could not be loaded, so every account's unsent audio would go, and the question says so.
        assertEquals(SignOutQuestion.EVERY_ACCOUNT, app.signOutQuestion())
    }

    /** #768: a running recording's last piece is on no disk yet; Logout asks, and sends it before the queue goes. */
    @Test
    fun aRunningRecordingAsksAndIsSentBeforeTheSignOut() = test {
        val order = mutableListOf<String>()
        var running = true
        app.recordingHooks = object : RecordingHooks by hooks {
            override fun signedOutByPerson(account: Int?) { order += "deleted" }
        }
        app.recordingRunning = { running }
        app.leaveRecording = { order += "left"; running = false }
        assertTrue(app.signOutDeletesUnsentAudio)
        assertEquals(SignOutQuestion.WHILE_RECORDING, app.signOutQuestion(SignOutQuestion.LOG_OUT))
        assertEquals("a gate's Sign out keeps its words", SignOutQuestion.SIGN_OUT, app.signOutQuestion())

        app.signOut()

        assertEquals(listOf("left", "deleted"), order)
        assertEquals(Phase.SignedOut, app.phase.value)
    }

    @Test
    fun aSignOutThePersonDidNotAskForKeepsTheAudio() = test {
        app.recordingHooks = hooks
        queue(5, "s5")
        app.signOutLocally()
        assertTrue(uploader.holdsUnsentAudio(5))
    }
}
