package org.loore.app.audio

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.loore.app.LooreApplication
import java.util.concurrent.TimeUnit

/**
 * The iPhone's background upload copy, on Android (design §3.12): one
 * unique piece of work per recording (KEEP, network required, exponential
 * backoff from 30 s). It runs the uploader's [org.loore.core.audio.ChunkUploader.backgroundPass]
 * with the same order rule and the per-recording lock, and survives the
 * process ending and a reboot. It sends only while the account that
 * recorded the audio is signed in (#763): otherwise it waits and retries.
 */
class UploadWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val sessionId = inputData.getString(KEY_SESSION) ?: return Result.success()
        val container = withContext(Dispatchers.Main) {
            (applicationContext as LooreApplication).container(null).also { it.start() }
        }
        val uploader = container.uploads.uploader
        // The sign-in is restored at start; wait for it (the uploader knows the account then).
        var waited = 0
        while (waited < 30 && withContext(Dispatchers.Main) { uploader.account == null }) {
            delay(1000)
            waited += 1
        }
        val done = withContext(Dispatchers.Main) { uploader.backgroundPass(sessionId) }
        return if (done) Result.success() else Result.retry()
    }

    companion object {
        private const val KEY_SESSION = "session"

        /** Enqueues the recording's work (kept if it is already queued). */
        fun enqueue(context: Context, sessionId: String) {
            val request = OneTimeWorkRequestBuilder<UploadWorker>()
                .setInputData(workDataOf(KEY_SESSION to sessionId))
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .addTag(TAG)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("upload-$sessionId", ExistingWorkPolicy.KEEP, request)
        }

        /** Sign-out: no upload work stays (each would carry that sign-in). */
        fun cancelAll(context: Context) {
            WorkManager.getInstance(context).cancelAllWorkByTag(TAG)
        }

        private const val TAG = "loore-uploads"
    }
}
