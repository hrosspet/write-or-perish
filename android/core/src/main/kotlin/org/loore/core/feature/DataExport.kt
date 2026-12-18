package org.loore.core.feature

import org.loore.core.net.ApiClient
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.text.LooreDateFormat
import java.io.File
import java.time.Instant

/**
 * The account's data as one file (port of `DataExport`): `GET
 * /api/export/threads` into `loore-export-YYYY-MM-DD.txt`, named as the web
 * names it, for the share sheet. Files shared out live in one folder
 * ([ShareFiles]); Android does not say when the receiving app has read them,
 * so they go at the next launch, at sign-out, and when a newer file of the
 * same kind replaces them.
 */
object DataExport {
    const val FAILED_MESSAGE = "Export failed. Please try again."
    const val DOWNLOAD_LABEL = "Download your data"
    const val DOWNLOAD_FAILED_MESSAGE = "The download couldn't start. Please try again."
    private const val PREFIX = "loore-export-"

    fun fileName(now: Instant = Instant.now()) = "$PREFIX${LooreDateFormat.ymd(now).replace('/', '-')}.txt"

    suspend fun download(api: ApiClient, shareDir: File, now: Instant = Instant.now()): File {
        shareDir.mkdirs()
        // A newer export replaces any earlier one.
        shareDir.listFiles { f -> f.name.startsWith(PREFIX) }?.forEach { it.delete() }
        val target = File(shareDir, fileName(now))
        api.download(ApiRequest("GET", ApiPath.EXPORT_THREADS, accept = "text/plain,*/*", timeoutSeconds = 120), target)
        return target
    }
}

/** The folder of files shared out of the app (`cacheDir/share/`). */
object ShareFiles {
    const val DIR = "share"

    /** Deletes everything shared out before (at launch and at sign-out). */
    fun clear(shareDir: File) {
        shareDir.listFiles()?.forEach { it.deleteRecursively() }
    }
}
