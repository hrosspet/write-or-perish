package org.loore.app.audio

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordingDevice
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiClient
import org.loore.core.state.RecordingHooks
import org.loore.core.voice.LiveVoiceBackend
import java.io.File
import java.time.Duration

/**
 * The recording upload queue as the app holds it (design §3.12): the
 * uploader in `noBackupFilesDir/voice-uploads/`, its OkHttp transport on the
 * app's client (cookies from the same jar), WorkManager for the background
 * copies, the recording log, and this install's device key (in
 * `loore_device.xml`, which the backup rules leave out, §3.6).
 */
class RecordingUploads(context: Context, private val api: ApiClient, private val scope: CoroutineScope) : RecordingHooks {
    private val appContext = context.applicationContext

    /** This install's recording key (#388), made once. */
    val deviceKey: String = appContext.getSharedPreferences("loore_device", Context.MODE_PRIVATE).let { prefs ->
        prefs.getString(RecordingDevice.PREFS_KEY, null)?.takeIf { it.isNotEmpty() }
            ?: RecordingDevice.newKey().also { prefs.edit().putString(RecordingDevice.PREFS_KEY, it).apply() }
    }

    val uploader = ChunkUploader(File(appContext.noBackupFilesDir, "voice-uploads"), deviceKey, scope).apply {
        transport = { r ->
            val (status, body) = r.content?.let { api.uploadBytes(r.url, r.contentType, it) } ?: api.uploadFile(r.url, r.contentType, r.body)
            ChunkUploader.UploadAnswer(status, body)
        }
        onBackgroundCopy = { sid -> UploadWorker.enqueue(appContext, sid) }
    }

    val log = RecordingLog(File(appContext.noBackupFilesDir, "recording-logs"))

    /** What was said before the server had opened a recording for it, when Voice was left meanwhile. */
    val unopened = UnopenedRecordings(
        File(appContext.noBackupFilesDir, "voice-unopened"), uploader, scope,
        LiveVoiceBackend(api = { api }, deviceKey = { deviceKey }), makeEncoder = { MediaCodecAacEncoder() }, notes = log,
    )

    /** `POST …/release` for a session a killed app left (set where the Voice backend is made). */
    var release: suspend (String) -> Unit = {}

    /** The releases a sign-in started; the Voice screen waits for them before asking for interrupted drafts. */
    var releasing: kotlinx.coroutines.Job? = null
        private set

    override fun signedIn(account: Int) {
        val toRelease = uploader.resumePending(account, releaseMargin = Duration.ofSeconds(5))
        if (toRelease.isNotEmpty()) releasing = scope.launch { toRelease.forEach { runCatching { release(it) } } }
        unopened.sendAll()
    }

    override fun signedOutByPerson(account: Int?) {
        unopened.delete(account)
        uploader.reset(account)
        UploadWorker.cancelAll(appContext)
        log.deleteAll()
    }

    override fun holdsUnsentAudio(account: Int?): Boolean = uploader.holdsUnsentAudio(account) || unopened.holds(account)

    override fun signedOutBySystem(deleted: DeletedAccount?) {
        if (deleted != null) unopened.delete(deleted.account) else unopened.hold()
        uploader.hold()
        UploadWorker.cancelAll(appContext)
        deleted?.let(uploader::accountDeleted)
    }

    /** The app went to the background with no audio service running: pending chunks become WorkManager work. */
    fun handOffToBackground() {
        uploader.sessionsWithPendingChunks().forEach { UploadWorker.enqueue(appContext, it) }
    }
}
