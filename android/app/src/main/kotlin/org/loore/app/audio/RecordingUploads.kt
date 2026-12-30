package org.loore.app.audio

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.loore.core.audio.ChunkUploader
import org.loore.core.audio.RecordingDevice
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.model.DeletedAccount
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.state.RecordingHooks
import org.loore.core.voice.LiveVoiceBackend
import org.loore.core.voice.LocalNotice
import java.io.File

/**
 * The recording upload queue as the app holds it (design §3.12): the
 * uploader in `noBackupFilesDir/voice-uploads/`, its OkHttp transport on the
 * app's client (cookies from the same jar), WorkManager for the background
 * copies, the recording log, and this install's device key (in
 * `loore_device.xml`, which the backup rules leave out, §3.6). What the
 * server says about a recording nobody makes here any more reaches the person
 * from here (A.247).
 */
class RecordingUploads(context: Context, private val app: AppState, private val scope: CoroutineScope) : RecordingHooks {
    private val appContext = context.applicationContext
    private val api get() = app.api

    /** This install's recording key (#388), made once. */
    override val deviceKey: String = appContext.getSharedPreferences("loore_device", Context.MODE_PRIVATE).let { prefs ->
        prefs.getString(RecordingDevice.PREFS_KEY, null)?.takeIf { it.isNotEmpty() }
            ?: RecordingDevice.newKey().also { prefs.edit().putString(RecordingDevice.PREFS_KEY, it).apply() }
    }

    private val backend = LiveVoiceBackend(api = { api }, deviceKey = { deviceKey })

    val uploader = ChunkUploader(File(appContext.noBackupFilesDir, "voice-uploads"), deviceKey, scope)

    init {
        uploader.transport = { r ->
            val (status, body) = api.uploadBytes(r.url, r.contentType, r.body)
            ChunkUploader.UploadAnswer(status, body)
        }
        uploader.release = backend::release
        uploader.onBackgroundCopy = { sid -> UploadWorker.enqueue(appContext, sid) }
        // Refused for the usage limit or too many open recordings, with no recorder to say it: once, in the server's words.
        uploader.onRefused = { _, words -> app.toasts.show(words, 10.0) }
        // Where a late piece of a recording went, or what became of it: stays until dismissed, as it says where to find
        // what was said. A recording stopped just now may be in a pocket.
        uploader.onMessage = { sid, words ->
            app.toasts.showLasting(words)
            if (uploader.isStopping(sid)) Alerts.post(appContext, LocalNotice.RECORDING_STOPPED, words)
        }
        // Any request finds out whether the sign-in has ended, and signs out then (`ApiEvent.Unauthorized`).
        uploader.onSignedOut = {
            scope.launch {
                try {
                    api.send(ApiRequest("GET", ApiPath.DASHBOARD, query = listOf("profile" to "0")))
                } catch (_: ApiError) {
                }
            }
        }
    }

    val log = RecordingLog(File(appContext.noBackupFilesDir, "recording-logs"))

    /** What was said before the server had opened a recording for it, when Voice was left meanwhile. */
    val unopened = UnopenedRecordings(
        File(appContext.noBackupFilesDir, "voice-unopened"), uploader, scope,
        backend, makeEncoder = { MediaCodecAacEncoder() }, notes = log,
    )

    /** What a killed app, or a sign-out the person did not ask for, left of this account's recordings is sent and released. */
    override fun signedIn(account: Int) {
        uploader.resumePending(account)
        unopened.sendAll()
    }

    override fun hasInHand(sessionId: String): Boolean = uploader.hasInHand(sessionId)

    override suspend fun sendRest(sessionId: String): Boolean = uploader.sendRest(sessionId)

    override fun forget(sessionId: String) = uploader.forget(sessionId)

    override suspend fun awaitReleases() {
        withTimeoutOrNull(LiveVoiceBackend.RELEASE_TIMEOUT_SECONDS * 1000) { uploader.awaitReleases() }
    }

    /** The app is in front again: audio that could not be sent goes now, and a deleted account's may have to leave (#777). */
    fun cameToFront() {
        uploader.removeEnded()
        uploader.tryAgain()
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
        log.deleteAll()
        deleted?.let(uploader::accountDeleted)
    }

    override fun accountDeleted(deleted: DeletedAccount) {
        unopened.delete(deleted.account)
        uploader.accountDeleted(deleted)
    }

    /** The app went to the background with no audio service running: pending chunks become WorkManager work. */
    fun handOffToBackground() {
        uploader.sessionsWithPendingChunks().forEach { UploadWorker.enqueue(appContext, it) }
    }
}
