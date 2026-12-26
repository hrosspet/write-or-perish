package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestCoroutineScheduler
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordedChunk
import org.loore.core.model.ChosenSettings
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiEvent
import org.loore.core.state.RecordingHooks
import org.loore.core.state.UnsentText
import org.loore.core.state.UnsentTexts
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.Instant

/**
 * A recording and a text that wait on this phone (A.246), of an account that
 * was deleted elsewhere after this phone's sign-in had ended (#777): the phone
 * learns of the deletion at the restore question, or from an answer that comes
 * while nobody is signed in (as the iPhone's `AccountRestoreModel` and
 * `AppState`). The two always go together.
 */
class RestoreQuestionTest : StubbedAppTest() {
    private val root: File = Files.createTempDirectory("uploads").toFile()
    private val ends = Instant.parse("2027-01-24T05:00:00Z")
    private var clock = Instant.parse("2026-12-25T10:00:00Z")
    private val uploader = ChunkUploader(root, "this phone", scope).apply {
        retryDelay = { 1L }
        now = { clock }
        transport = { throw IOException("offline") }
    }
    private val textRoot: File = Files.createTempDirectory("texts").toFile()
    private val texts = UnsentTexts(textRoot, scope) { clock }

    @After
    fun clean() {
        root.deleteRecursively()
        textRoot.deleteRecursively()
    }

    /** What still waits on the phone. */
    private val waiting: List<String>
        get() = listOf("a recording" to File(root, "s1"), "a text" to File(textRoot, "5/k.json")).filter { it.second.exists() }.map { it.first }

    /** The day the account can't be restored any more. */
    private fun itsLastDay() {
        clock = ends
        removeEnded()
    }

    private fun removeEnded() {
        uploader.removeEnded()
        texts.removeEnded()
    }

    /** Recorded and written under account 5 and not sent; then the sign-in ends by itself. The queue is held as the app holds it. */
    private suspend fun recordedAndWritten() {
        app.unsentTexts = texts
        app.recordingHooks = object : RecordingHooks {
            override fun signedIn(account: Int) { uploader.resumePending(account) }
            override fun signedOutByPerson(account: Int?) = uploader.reset(account)
            override fun signedOutBySystem(deleted: DeletedAccount?) {
                uploader.hold()
                deleted?.let(uploader::accountDeleted)
            }
            override fun accountDeleted(deleted: DeletedAccount) = uploader.accountDeleted(deleted)
        }
        uploader.resumePending(account = 5)
        uploader.open("s1", "http://127.0.0.1:9/chunk")
        uploader.enqueue("s1", RecordedChunk(0, ByteArray(8), 1.0))
        uploader.settle("s1")
        texts.signedIn(5)
        texts.keep(UnsentText(5, null, null, "k", 1, "A line.", ChosenSettings(), null, null, null, null, null, changedAt = clock))
        app.signOutLocally()
        assertTrue(eventually { waiting == both })
    }

    private suspend fun askedToRestore(restorable: Boolean): AccountRestoreModel {
        backend.stub {
            if (it.call == "GET /api/account/restore") {
                json(200, """{"username":"ana","user_id":5,"delete_on":"$ends","restorable":$restorable,"writing_comes_back":false}""")
            } else if (it.call == "GET /api/dashboard/") {
                json(200, """{"user":{"id":5,"username":"ana","approved":true,"terms_up_to_date":true}}""")
            } else {
                json(200, "{}")
            }
        }
        app.signInCompleted("/account-restore")
        return AccountRestoreModel(app).apply { load() }
    }

    @Test
    fun bothGoOnTheAccountsLastDayWhenItStaysDeleted() = test {
        recordedAndWritten()
        askedToRestore(restorable = true).keepDeleted()
        app.leaveAccountDeletionScreen()
        removeEnded()
        assertEquals("the account can still be restored", both, waiting)
        itsLastDay()
        assertEquals(emptyList<String>(), waiting)
    }

    @Test
    fun bothStayWithARestoredAccount() = test {
        recordedAndWritten()
        askedToRestore(restorable = true).restore()
        assertEquals(5, app.user.value?.id)
        itsLastDay()
        assertEquals(both, waiting)
        app.signOutLocally()
        removeEnded()
        assertEquals("also when that sign-in ends", both, waiting)
    }

    @Test
    fun bothGoAtOnceWhenTheAccountCanNoLongerBeRestored() = test {
        recordedAndWritten()
        askedToRestore(restorable = false)
        assertEquals(emptyList<String>(), waiting)
    }

    @Test
    fun anAnswerThatNamesTheDeletionCountsWhileNobodyIsSignedIn() = test {
        recordedAndWritten()
        app.handle(ApiEvent.Unauthorized(DeletedAccount(6, ends, restorable = false)))
        assertEquals("another account's deletion", both, waiting)
        app.handle(ApiEvent.Unauthorized(DeletedAccount(5, ends, restorable = true)))
        assertEquals("the account can still be restored", both, waiting)
        itsLastDay()
        assertEquals(emptyList<String>(), waiting)
    }

    /** Written in the last moment, it is not on the phone yet when the sign-in ends. */
    @Test
    fun aTextStillOnItsWayToThePhoneGoesToo() = test {
        val writer = StandardTestDispatcher(TestCoroutineScheduler())
        for (restorable in listOf(true, false)) {
            clock = ends.minusSeconds(60)
            val late = UnsentTexts(textRoot, CoroutineScope(SupervisorJob() + writer)) { clock }
            late.signedIn(5)
            late.keep(UnsentText(5, null, null, "k", 1, "A line.", ChosenSettings(), null, null, null, null, null, changedAt = clock))
            late.signedOutBySystem(DeletedAccount(5, ends, restorable))
            writer.scheduler.advanceUntilIdle()
            assertEquals(restorable, "a text" in waiting)
            clock = ends
            late.removeEnded()
            assertFalse("a text" in waiting)
        }
    }

    private companion object {
        val both = listOf("a recording", "a text")
    }
}
