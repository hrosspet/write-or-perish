package org.loore.app.audio

import org.loore.core.net.ApiClient
import org.loore.core.net.ApiRequest
import java.io.File

/**
 * Audio files fetched to the phone (the iPhone's `AudioDownloader`): the
 * WebM recording's MP3 for listening, and a node's audio for the share
 * sheet ("Download"), named as the web names its downloads.
 */
object AudioFiles {
    class NothingToDownload : Exception()

    /** Fetches [path] (a server path or an absolute URL on the backend) to `dir/name`, 300 s. */
    suspend fun fetch(api: ApiClient, dir: File, path: String, name: String): File {
        val relative = if (path.startsWith("http")) {
            val u = java.net.URI(path)
            u.rawPath + (u.rawQuery?.let { "?$it" } ?: "")
        } else {
            path
        }
        val (p, query) = relative.substringBefore('?') to relative.substringAfter('?', "")
        val pairs = query.split('&').filter { it.isNotEmpty() }.map { kv -> kv.substringBefore('=') to java.net.URLDecoder.decode(kv.substringAfter('=', ""), "UTF-8") }
        dir.mkdirs()
        val target = File(dir, name)
        api.download(ApiRequest("GET", p, pairs, accept = "*/*", timeoutSeconds = 300), target)
        return target
    }

    /** Web `original_url.split('.').pop().replace(/\.enc$/, '')`. */
    fun fileExtension(url: String, fallback: String): String {
        val path = url.substringBefore('?').removeSuffix(".enc")
        val ext = path.substringAfterLast('/').substringAfterLast('.', "")
        return ext.ifEmpty { fallback }
    }

    /**
     * Download a node's audio (web `DownloadAudioIcon`): the original
     * recording, else the merged recording as MP3, else the spoken file.
     */
    suspend fun download(api: ApiClient, nodeId: Int, dir: File): File {
        val urls = api.get("/api/nodes/$nodeId/audio", read = org.loore.core.audio.AudioUrls::from)
        urls.originalUrl?.let { return fetch(api, dir, it, "node-$nodeId-recording.${fileExtension(it, "webm")}") }
        if (urls.hasAudioChunks) {
            runCatching { fetch(api, dir, "/api/nodes/$nodeId/audio-download?format=mp3", "node-$nodeId-recording.mp3") }
                .getOrNull()?.let { return it }
        }
        urls.ttsUrl?.let { return fetch(api, dir, it, "node-$nodeId-tts.mp3") }
        throw NothingToDownload()
    }
}
