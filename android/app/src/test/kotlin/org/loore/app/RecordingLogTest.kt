package org.loore.app

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.work.Configuration
import androidx.work.WorkManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.audio.RecordingUploads
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.io.File
import java.time.Instant

/** The technical log of recordings (no audio, no words) goes at every sign-out, as on the iPhone. */
@RunWith(AndroidJUnit4::class)
class RecordingLogTest {
    private val context: Context = ApplicationProvider.getApplicationContext()

    /** A sign-out also cancels the uploads in the background; the app starts that library itself, a test has to. */
    @Before
    fun backgroundWork() {
        if (!WorkManager.isInitialized()) WorkManager.initialize(context, Configuration.Builder().build())
    }

    private fun logs(): List<String> = File(context.noBackupFilesDir, "recording-logs").list().orEmpty().toList()

    /** Ana has recorded, [end] ends the sign-in, and the recorder has one more thing to note. */
    private fun logsLeftAfter(end: suspend AppState.() -> Unit): List<String> {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser.from(LooreJson.parseObject("""{"id":5,"username":"ana","approved":true,"terms_up_to_date":true}""")))
        }
        val uploads = RecordingUploads(context, app, scope)
        app.recordingHooks = uploads
        uploads.log.begin("record tap")
        assertEquals("a recording has its log", 1, logs().size)
        runBlocking { app.end() }
        uploads.log.note("recorder stopped")
        return logs()
    }

    @Test
    fun itGoesWhenTheServerEndsTheSignIn() {
        assertEquals(emptyList<String>(), logsLeftAfter { signOutLocally() })
    }

    @Test
    fun itGoesWhenTheAccountIsDeleted() {
        assertEquals(emptyList<String>(), logsLeftAfter { accountDeletionScheduled(Instant.parse("2027-01-24T05:00:00Z")) })
    }
}
