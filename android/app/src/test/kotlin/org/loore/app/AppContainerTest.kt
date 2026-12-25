package org.loore.app

import android.content.Context
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import org.junit.After
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.state.AppContainer
import org.loore.app.state.LaunchOptions
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordedChunk
import org.loore.core.model.DeletedAccount
import org.robolectric.Shadows.shadowOf
import java.io.File
import java.time.Duration
import java.time.Instant

/** What the app does by itself when it starts and when it comes to the front. Nobody is signed in, so nothing is sent. */
@RunWith(AndroidJUnit4::class)
class AppContainerTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val queue = File(context.noBackupFilesDir, "voice-uploads")
    private val ends = Instant.parse("2027-01-24T05:00:00Z")

    private val process = object : LifecycleOwner {
        override val lifecycle = LifecycleRegistry(this)
    }

    @After
    fun close() {
        process.lifecycle.currentState = Lifecycle.State.DESTROYED
    }

    /** A recording that waited on this phone when its account was deleted; the account can be restored until [ends]. */
    private fun waitingRecording(session: String): File {
        val stopped = CoroutineScope(Job().apply { cancel() })
        ChunkUploader(queue, "this phone", stopped).apply {
            now = { ends.minus(Duration.ofDays(30)) }
            resumePending(account = 5)
            open(session, "http://127.0.0.1:9/chunk")
            enqueue(session, RecordedChunk(0, ByteArray(8), 1.0))
            hold()
            accountDeleted(DeletedAccount(5, ends, restorable = true))
        }
        return File(queue, session).also { assertTrue("it waits on the phone", it.exists()) }
    }

    /** The app starts and comes to the front, with this clock. */
    private fun start(now: () -> Instant) {
        AppContainer(context, LaunchOptions(), process.lifecycle).apply { uploads.uploader.now = now }.start()
        front(true)
    }

    private fun front(inFront: Boolean) {
        process.lifecycle.currentState = if (inFront) Lifecycle.State.RESUMED else Lifecycle.State.CREATED
        shadowOf(android.os.Looper.getMainLooper()).idleFor(Duration.ofSeconds(2))
    }

    @Test
    fun aDeletedAccountsRecordingGoesWhenTheAppStartsAfterTheAccountsEnd() {
        val kept = waitingRecording("s1")
        start { ends }
        assertFalse(kept.exists())
    }

    @Test
    fun andWhenTheAppComesToTheFrontAfterIt() {
        val kept = waitingRecording("s2")
        var clock = ends.minusSeconds(1)
        start { clock }
        assertTrue("the account can still be restored", kept.exists())

        front(false)
        clock = ends
        front(true)
        assertFalse(kept.exists())
    }
}
