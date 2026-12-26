package org.loore.app.audio

import org.loore.core.audio.RecordingNotes
import java.io.File
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/**
 * The recording log (design §3.11; the iPhone's `RecordingLog`): one
 * plain-text file per record tap in `noBackupFilesDir/recording-logs/`,
 * with the route and format, interruptions, restarts, chunk sizes and the
 * input level once a second. No audio and no words. The newest 20 are kept;
 * all are deleted at every sign-out. Read from a debug build with
 * `adb shell run-as org.loore.app cat no_backup/recording-logs/<file>`.
 */
class RecordingLog(private val dir: File) : RecordingNotes {
    private var file: File? = null
    private var lastLevelAt = 0L

    /** A record tap: a new file. */
    @Synchronized
    fun begin(what: String) {
        dir.mkdirs()
        val name = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss-SSS")) + ".txt"
        file = File(dir, name)
        prune()
        note(what)
    }

    @Synchronized
    override fun note(text: String) {
        val f = file ?: return
        runCatching { f.appendText(LocalDateTime.now().format(TIME) + " " + text + "\n") }
    }

    /** The input level, written at most once a second. */
    fun level(value: Float) {
        val now = System.currentTimeMillis()
        if (now - lastLevelAt < 1000) return
        lastLevelAt = now
        note("level ${"%.2f".format(value)}")
    }

    /** Any sign-out, a deleted account's too: every log goes, and later notes write nothing. */
    @Synchronized
    fun deleteAll() {
        file = null
        dir.deleteRecursively()
    }

    private fun prune() {
        val logs = dir.listFiles()?.sortedBy { it.name } ?: return
        logs.dropLast(KEPT).forEach { it.delete() }
    }

    private companion object {
        const val KEPT = 20
        val TIME: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm:ss.SSS")
    }
}
