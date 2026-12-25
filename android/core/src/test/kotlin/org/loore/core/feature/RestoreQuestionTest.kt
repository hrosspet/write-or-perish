package org.loore.core.feature

import org.junit.After
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordedChunk
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiEvent
import org.loore.core.state.RecordingHooks
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.Instant

/**
 * A recording that waits on this phone, of an account that was deleted
 * elsewhere after this phone's sign-in had ended (#777): the phone learns of
 * the deletion at the restore question, or from an answer that comes while
 * nobody is signed in (as the iPhone's `AccountRestoreModel` and `AppState`).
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

    @After
    fun clean() {
        root.deleteRecursively()
    }

    /** Recorded under account 5 and not sent; then the sign-in ends by itself. The queue is held as the app holds it. */
    private suspend fun waitingRecording(): File {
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
        app.signOutLocally()
        return File(root, "s1").also { assertTrue("it waits on the phone", it.exists()) }
    }

    private suspend fun askedToRestore(restorable: Boolean): AccountRestoreModel {
        backend.stub {
            if (it.call == "GET /api/account/restore") {
                json(200, """{"username":"ana","user_id":5,"delete_on":"$ends","restorable":$restorable,"writing_comes_back":false}""")
            } else {
                json(200, "{}")
            }
        }
        app.signInCompleted("/account-restore")
        return AccountRestoreModel(app).apply { load() }
    }

    @Test
    fun aRecordingGoesOnTheAccountsLastDayWhenItStaysDeleted() = test {
        val waiting = waitingRecording()
        askedToRestore(restorable = true).keepDeleted()
        app.leaveAccountDeletionScreen()
        uploader.removeEnded()
        assertTrue("the account can still be restored", waiting.exists())
        clock = ends
        uploader.removeEnded()
        assertFalse(waiting.exists())
    }

    @Test
    fun itGoesAtOnceWhenTheAccountCanNoLongerBeRestored() = test {
        val waiting = waitingRecording()
        askedToRestore(restorable = false)
        assertFalse(waiting.exists())
    }

    @Test
    fun anAnswerThatNamesTheDeletionCountsWhileNobodyIsSignedIn() = test {
        val waiting = waitingRecording()
        app.handle(ApiEvent.Unauthorized(DeletedAccount(6, ends, restorable = false)))
        assertTrue("another account's deletion", waiting.exists())
        app.handle(ApiEvent.Unauthorized(DeletedAccount(5, ends, restorable = false)))
        assertFalse(waiting.exists())
    }
}
