package org.loore.core.state

import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordedChunk
import org.loore.core.auth.StoredCookie
import org.loore.core.model.ChosenSettings
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiEvent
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
        assertTrue(
            "what waits of earlier recordings is named too",
            SignOutQuestion.WHILE_RECORDING.message!!.endsWith("is deleted from this phone, also from earlier recordings."),
        )
        assertEquals("a gate's Sign out keeps its words", SignOutQuestion.SIGN_OUT, app.signOutQuestion())

        app.signOut()

        assertEquals(listOf("left", "deleted"), order)
        assertEquals(Phase.SignedOut, app.phase.value)
    }

    /** Text written in a form (A.246): the same question, which names what there is. */
    @Test
    fun unsentTextAsksTooAndGoesWithTheirOwnSignOutOnly() = test {
        app.recordingHooks = hooks
        val texts = UnsentTexts(Files.createTempDirectory("texts").toFile(), scope)
        app.unsentTexts = texts
        suspend fun write() {
            texts.signedIn(5)
            texts.keep(
                UnsentText(5, null, null, "k", 1, "Text.", ChosenSettings(), null, null, null, null, null, java.time.Instant.now()),
            )
            texts.of(5)
        }
        write()
        assertEquals(SignOutQuestion.signOut(UnsentHere.TEXT), app.signOutQuestion())
        assertEquals(
            "Some text you wrote hasn't reached Loore yet. Logging out deletes it from this phone. " +
                "If you stay logged in, it is saved when you're back online.",
            app.signOutQuestion(SignOutQuestion.LOG_OUT)?.message,
        )
        queue(5, "s5")
        assertEquals(SignOutQuestion.logOut(UnsentHere.BOTH), app.signOutQuestion(SignOutQuestion.LOG_OUT))
        app.useForTesting(null)
        assertEquals(SignOutQuestion.everyAccount(UnsentHere.BOTH), app.signOutQuestion())

        app.useForTesting(USER)
        app.signOutLocally()
        assertTrue("the sign-in ended by itself", texts.holds(5))
        app.useForTesting(USER)
        write()
        app.signOut()
        assertFalse(texts.holds(null))
        assertFalse(uploader.holdsUnsentAudio(null))
    }

    @Test
    fun aSignOutThePersonDidNotAskForKeepsTheAudio() = test {
        app.recordingHooks = hooks
        queue(5, "s5")
        app.signOutLocally()
        assertTrue(uploader.holdsUnsentAudio(5))
    }

    // The sign-in ends by itself during a recording (A.249): said once, on the
    // sign-in screen until the person signs in again, with the sound and a
    // notification.

    private val alerts = mutableListOf<String>()
    private val messages: List<Pair<String, Boolean>> get() = app.toasts.toasts.value.map { it.message to it.lasting }

    private fun hearAlerts() {
        app.recordingHooks = hooks
        app.alertSignedOut = { alerts += "alert" }
        app.withdrawSignedOut = { alerts += "withdrawn" }
    }

    @Test
    fun aSignInThatEndsDuringARecordingIsSaidWithTheSound() = test {
        hearAlerts()
        app.recordingRunning = { true }
        app.recordingInProgress = { true }

        // Several requests are refused at the same moment.
        listOf(scope.launch { app.signOutLocally() }, scope.launch { app.signOutLocally() }).joinAll()
        app.handle(ApiEvent.Unauthorized())

        assertEquals(Phase.SignedOut, app.phase.value)
        assertEquals(listOf("alert"), alerts)
        assertEquals(
            listOf(
                "You’ve been signed out, so recording stopped here. What you recorded is kept on this phone; " +
                    "sign in again to send it to Loore." to true,
            ),
            messages,
        )
    }

    @Test
    fun aFinishedRecordingStillBeingSentIsSaidToo() = test {
        hearAlerts()
        queue(5, "s5")
        app.recordingInProgress = { true }
        app.signOutLocally()
        assertEquals(listOf("alert"), alerts)
        assertEquals(listOf("You’ve been signed out. What you recorded is kept on this phone; sign in again to send it to Loore." to true), messages)
    }

    @Test
    fun audioLeftFromEarlierIsSaidWithoutASound() = test {
        hearAlerts()
        queue(5, "s5")
        app.signOutLocally()
        assertEquals(emptyList<String>(), alerts)
        assertEquals(1, messages.size)
    }

    @Test
    fun withNothingUnsentNothingIsSaid() = test {
        hearAlerts()
        app.signOutLocally()
        assertEquals(emptyList<String>(), alerts)
        assertEquals(emptyList<Pair<String, Boolean>>(), messages)
    }

    @Test
    fun signingInAgainTakesTheMessageAway() = test {
        hearAlerts()
        backend.stub { json(200, """{"user":{"id":5,"username":"somebody","approved":true,"terms_up_to_date":true}}""") }
        queue(5, "s5")
        app.signOutLocally()
        app.signInCompleted()
        assertEquals(emptyList<Pair<String, Boolean>>(), messages)
        assertEquals(listOf("withdrawn"), alerts)
    }

    @Test
    fun aLogoutDuringWhichTheSignInEndsSaysNothing() = test {
        hearAlerts()
        queue(5, "s5")
        app.leaveRecording = { app.signOutLocally() }
        app.signOut()
        assertFalse("deleted, as the person agreed", uploader.holdsUnsentAudio(5))
        assertEquals(emptyList<Pair<String, Boolean>>(), messages)
        assertEquals(emptyList<String>(), alerts)
    }

    // The sign-in can end by itself while Logout waits (a 401 to the last piece), and somebody can sign in meanwhile.

    /** Two accounts' unsent audio on this phone, account 5 signed in with a cookie. */
    private fun twoAccountsAudio() {
        app.recordingHooks = hooks
        queue(7, "s7")
        queue(5, "s5")
        signInCookie("of 5")
    }

    private fun signInCookie(value: String) =
        backend.jar.set(StoredCookie("session", value, "127.0.0.1").toCookie(sessionOnly = true))

    /** Account 5's session ends (a 401), and account 7 signs in. */
    private suspend fun anotherAccountSignsIn() {
        app.signOutLocally()
        signInCookie("of 7")
        app.signInCompleted()
    }

    private fun assertAccount7IsSignedIn() {
        assertEquals(Phase.SignedIn, app.phase.value)
        assertEquals(7, app.user.value?.id)
        assertTrue("its sign-in is still in the jar", backend.auth.hasAuthCookies)
        assertEquals("its recordings go on uploading", 7, uploader.account)
        assertTrue(uploader.holdsUnsentAudio(7))
    }

    @Test
    fun aSignInThatEndsWhileLogoutWaitsDeletesOnlyItsOwnAudio() = test {
        twoAccountsAudio()
        app.leaveRecording = { app.signOutLocally() }

        app.signOut()

        assertEquals(Phase.SignedOut, app.phase.value)
        assertTrue("another account's audio is never this Logout's", uploader.holdsUnsentAudio(7))
        assertFalse("this account's goes, as the person agreed", uploader.holdsUnsentAudio(5))
    }

    @Test
    fun aNewSignInWhileLogoutWaitsIsLeftAlone() = test {
        backend.stub { json(200, """{"user":{"id":7,"username":"another","approved":true,"terms_up_to_date":true}}""") }
        twoAccountsAudio()
        app.leaveRecording = { anotherAccountSignsIn() }

        app.signOut()

        assertAccount7IsSignedIn()
        assertFalse(calls.toString(), calls.any { it.endsWith("/auth/logout") })
    }

    @Test
    fun aNewSignInWhileTheLogoutRequestIsOnItsWayIsLeftAlone() = test {
        backend.stub { seen ->
            if (seen.path == "/auth/logout") runBlocking(main) { anotherAccountSignsIn() }
            json(200, """{"user":{"id":7,"username":"another","approved":true,"terms_up_to_date":true}}""")
        }
        twoAccountsAudio()

        app.signOut()

        assertTrue(calls.any { it.endsWith("/auth/logout") })
        assertAccount7IsSignedIn()
    }
}
