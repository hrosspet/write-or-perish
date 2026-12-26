package org.loore.core.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.loore.core.json.LooreJson
import org.loore.core.json.int
import org.loore.core.json.long
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.model.AIUsage
import org.loore.core.model.ChosenSettings
import org.loore.core.model.DeletedAccount
import org.loore.core.model.PrivacyLevel
import java.io.File
import java.io.IOException
import java.time.Instant

/** A text the person wrote that hasn't reached Loore, as it waits on the phone (`docs/DRAFTS.md`). */
internal data class UnsentText(
    val account: Int,
    val nodeId: Int?,
    val parentId: Int?,
    val key: String,
    val revision: Int,
    val text: String,
    val settings: ChosenSettings,
    val base: String?,
    val sessionId: String?,
    val version: String?,
    val row: Int?,
    val savedAt: Instant?,
    val changedAt: Instant,
    val under: ChosenSettings = ChosenSettings(),
) {
    fun encode(): String = buildJsonObject {
        put("account", account)
        nodeId?.let { put("node_id", it) }
        parentId?.let { put("parent_id", it) }
        put("form_key", key)
        put("revision", revision)
        put("content", text)
        settings.privacy?.let { put("privacy_level", it.raw) }
        settings.aiUsage?.let { put("ai_usage", it.raw) }
        under.privacy?.let { put("under_privacy_level", it.raw) }
        under.aiUsage?.let { put("under_ai_usage", it.raw) }
        base?.let { put("base_content", it) }
        sessionId?.let { put("session_id", it) }
        version?.let { put("version", it) }
        row?.let { put("id", it) }
        savedAt?.let { put("saved_at", it.toEpochMilli()) }
        put("changed_at", changedAt.toEpochMilli())
    }.toString()

    companion object {
        /** Null for a file that isn't one of these. */
        fun decode(json: String): UnsentText? = runCatching {
            val o = LooreJson.parseObject(json)
            UnsentText(
                o.requireInt("account"), o.int("node_id"), o.int("parent_id"), o.string("form_key")!!, o.requireInt("revision"),
                o.string("content")!!, ChosenSettings(o.string("privacy_level")?.let(::PrivacyLevel), o.string("ai_usage")?.let(::AIUsage)),
                o.string("base_content"), o.string("session_id"), o.string("version"), o.int("id"),
                o.long("saved_at")?.let(Instant::ofEpochMilli), Instant.ofEpochMilli(o.long("changed_at")!!),
                ChosenSettings(o.string("under_privacy_level")?.let(::PrivacyLevel), o.string("under_ai_usage")?.let(::AIUsage)),
            )
        }.getOrNull()
    }
}

/**
 * What a new entry's text was written under on this phone, by the [version] of its draft: the two settings and no text
 * (A.254, `docs/DRAFTS.md`).
 */
internal data class WrittenUnder(val version: String?, val under: ChosenSettings) {
    companion object {
        fun encode(notes: List<WrittenUnder>): String = buildJsonObject {
            putJsonArray("notes") {
                notes.forEach { note ->
                    addJsonObject {
                        note.version?.let { put("version", it) }
                        note.under.privacy?.let { put("privacy_level", it.raw) }
                        note.under.aiUsage?.let { put("ai_usage", it.raw) }
                    }
                }
            }
        }.toString()

        /** What can't be read is left out: such a text opens as one from elsewhere does. */
        fun decode(json: String): List<WrittenUnder> = runCatching {
            LooreJson.parseObject(json)["notes"]!!.jsonArray.filterIsInstance<JsonObject>().map { o ->
                WrittenUnder(
                    o.string("version"),
                    ChosenSettings(
                        o.string("privacy_level")?.let(::PrivacyLevel)?.takeIf { it.isKnown },
                        o.string("ai_usage")?.let(::AIUsage)?.takeIf { it.isKnown },
                    ),
                )
            }
        }.getOrDefault(emptyList())
    }
}

/**
 * What the writing forms have that Loore doesn't, on this phone (A.246), because Android may end the app at any time
 * and asks nobody. The iPhone's `UnsavedTextFiles`. One file for each text, in a folder for its account below [folder]
 * (in `noBackupFilesDir`, like recorded audio that waits). It is written with each change that isn't saved yet, and
 * goes once the server has the text or the person sends or discards it. For the rest it goes the way of that audio
 * (#763, #777): with the person's own sign-out, after a question; when the sign-in ended by itself it waits for the same
 * account, and a deleted account's for as long as that can be restored. Another account never sees it. In the same
 * folder, and for as long: what its texts for a new entry were written under ([WrittenUnder]).
 *
 * [scope] writes one file at a time, off the main thread. Of several changes it writes the last one.
 */
class UnsentTexts(private val folder: File, private val scope: CoroutineScope, private val now: () -> Instant = Instant::now) {
    /** To be written next, by the text's key; a null text: its file goes. Under [NOTES]: the [notes]. */
    private class Next(val account: Int, val text: UnsentText?, val notes: List<WrittenUnder>? = null)

    private val next = LinkedHashMap<String, Next>()
    private var isWriting = false

    /** Whose texts are kept: the account that is signed in. */
    private var account: Int? = null

    /** Held while files are read, written or removed; [next] has its own lock, so that nobody who types waits for a file. */
    private val files = Any()

    internal fun keep(text: UnsentText) = put(text.key, Next(text.account, text))

    internal fun remove(account: Int, key: String) = put(key, Next(account, null))

    internal fun keepNotes(account: Int, notes: List<WrittenUnder>) = put(NOTES, Next(account, null, notes))

    private fun put(key: String, what: Next) {
        synchronized(next) {
            if (what.account != account) return
            next[key] = what
            if (isWriting) return
            isWriting = true
        }
        scope.launch { while (writeNext()) Unit }
    }

    private fun writeNext(): Boolean = synchronized(files) {
        val (key, what) = synchronized(next) {
            val first = next.entries.firstOrNull()?.toPair()
            if (first == null) isWriting = false else next.remove(first.first)
            first
        } ?: return false
        val file = File(folder(what.account), if (key == NOTES) NOTES else "$key.json")
        try {
            val content = what.text?.encode() ?: what.notes?.takeIf { it.isNotEmpty() }?.let(WrittenUnder::encode)
            if (content == null) file.delete() else write(file, content)
        } catch (_: IOException) {
            // No room on the phone: the text is in the app, and on its way to the server.
        }
        true
    }

    private fun write(file: File, text: String) {
        file.parentFile?.mkdirs()
        val new = File(file.path + ".tmp")
        new.writeText(text)
        if (!new.renameTo(file)) throw IOException("rename failed")
    }

    /** What waits here of [account]'s texts. */
    internal suspend fun of(account: Int): List<UnsentText> = scope.async {
        synchronized(files) { textFiles(folder(account)).mapNotNull { UnsentText.decode(it.readText()) } }
    }.await()

    internal suspend fun notesOf(account: Int): List<WrittenUnder> = scope.async {
        synchronized(files) { runCatching { File(folder(account), NOTES).readText() }.getOrNull()?.let(WrittenUnder::decode).orEmpty() }
    }.await()

    /** Whether the phone has a text of [account] (of any account when null) that Loore doesn't. */
    fun holds(account: Int?): Boolean = synchronized(files) {
        val coming = synchronized(next) { next.toMap() }
        coming.values.any { it.text != null && (account == null || it.account == account) } ||
            folders(account).any { folder -> textFiles(folder).any { it.nameWithoutExtension !in coming } }
    }

    private fun folder(account: Int) = File(folder, "$account")
    private fun folders(account: Int?): List<File> =
        if (account != null) listOf(folder(account)) else folder.listFiles { file -> file.isDirectory }.orEmpty().toList()
    private fun textFiles(folder: File): List<File> = folder.listFiles { file -> file.extension == "json" }.orEmpty().toList()

    // Whose they are

    /** An account is signed in: its texts are kept here from now on. It isn't deleted (any more). */
    fun signedIn(account: Int) {
        synchronized(next) { this.account = account }
        synchronized(files) { File(folder(account), END).delete() }
    }

    /** The person signed out: the texts of [account] go, those of every account when it isn't known whose it was. */
    fun signedOutByPerson(account: Int?) {
        synchronized(next) {
            this.account = null
            next.values.removeAll { account == null || it.account == account }
        }
        synchronized(files) { folders(account).forEach { it.deleteRecursively() } }
    }

    /** A sign-out the person did not ask for: the texts wait for the same account, a [deleted] one's until its end. */
    fun signedOutBySystem(deleted: DeletedAccount?) {
        synchronized(next) { account = null }
        deleted?.let(::accountDeleted)
    }

    /**
     * The phone learned that [deleted]'s account is deleted, at a sign-out or while nobody is signed in: its texts leave
     * the phone when its audio does ([org.loore.core.audio.ChunkUploader.accountDeleted]).
     */
    fun accountDeleted(deleted: DeletedAccount) {
        val end = deleted.audioRemovedAt ?: return
        synchronized(files) {
            val isComing = synchronized(next) {
                if (account == deleted.account) return
                next.values.any { it.account == deleted.account && it.text != null }
            }
            val folder = folder(deleted.account)
            if (isComing) folder.mkdirs()
            if (folder.isDirectory) File(folder, END).writeText("${end.toEpochMilli()}")
        }
        removeEnded()
    }

    /** Removes the texts of deleted accounts that nothing brings back any more. */
    fun removeEnded() {
        val signedIn = synchronized(next) { account }
        synchronized(files) {
            folders(null).filter { it.name != "$signedIn" }.forEach { folder ->
                val end = File(folder, END).takeIf { it.exists() }?.readText()?.toLongOrNull() ?: return@forEach
                if (end > now().toEpochMilli()) return@forEach
                synchronized(next) { next.values.removeAll { "${it.account}" == folder.name } }
                folder.deleteRecursively()
            }
        }
    }

    private companion object {
        /** In a deleted account's folder: when its texts leave the phone. */
        const val END = "end"

        /** In an account's folder: what its texts for a new entry were written under. */
        const val NOTES = "written-under"
    }
}
