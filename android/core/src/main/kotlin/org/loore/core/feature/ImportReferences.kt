package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.flexibleInt
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.intValue
import org.loore.core.json.list
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat
import java.io.File
import java.io.InputStream
import java.time.Instant
import java.time.ZoneId

/** `GET /api/external/twitter/status`. */
data class TwitterSyncStatus(
    val configured: Boolean = false,
    val connected: Boolean = false,
    val revoked: Boolean = false,
    val handle: String? = null,
    val lastSyncedAt: Instant? = null,
    val lastSyncCreated: Int? = null,
) {
    companion object {
        fun from(o: JsonObject) = TwitterSyncStatus(
            configured = o.bool("configured", false),
            connected = o.bool("connected", false),
            revoked = o.bool("revoked", false),
            handle = o.string("handle"),
            lastSyncedAt = o.instant("last_synced_at"),
            lastSyncCreated = o.flexibleInt("last_sync_created"),
        )
    }
}

/** A personal API token row (Chrome clipper); [token] only in the create answer. */
data class ApiTokenRow(
    val id: Int,
    val name: String = "",
    val prefix: String = "",
    val scope: String? = null,
    val createdAt: Instant? = null,
    val lastUsedAt: Instant? = null,
    val token: String? = null,
) {
    companion object {
        fun from(o: JsonObject) = ApiTokenRow(
            id = o.requireInt("id"),
            name = o.string("name", ""),
            prefix = o.string("prefix", ""),
            scope = o.string("scope"),
            createdAt = o.instant("created_at"),
            lastUsedAt = o.instant("last_used_at"),
            token = o.string("token"),
        )
    }
}

/**
 * "Import References" (port of `ExternalImportSection`, web `ExternalImport`):
 * Community Archive, X bookmarks (sync, connect, JSON import) and the Chrome
 * clipper's tokens. Kept for the sign-in session, so the typed handle and a
 * new token's one showing survive a rotation. Calls are expected on one thread.
 *
 * The cards are in "Save a reference" since 2026-12-16 (Peter: "Pls move
 * this menu into the dialog that opens after clicking the plus icon"), but
 * their state is the References screen's: closing the sheet stops no fetch,
 * sync or import, and a card's line that arrives while no card is on screen
 * ([cardsShown]) is also a toast; the line stays in its card.
 */
class ImportReferencesModel(private val app: AppState, private val scope: CoroutineScope, private val workRoot: File) {
    data class State(
        val counts: Map<String, Int> = emptyMap(),
        val xStatus: TwitterSyncStatus? = null,
        val caUsername: String = "",
        val caStatus: String? = null,
        val xSyncMessage: String? = null,
        val syncing: Boolean = false,
        val importingJSON: Boolean = false,
        val importMessage: String? = null,
        val busy: Boolean = false,
        val tokens: List<ApiTokenRow> = emptyList(),
        /** The one moment a clipper token's plaintext exists on screen. */
        val newToken: String? = null,
        val tokenMessage: String? = null,
        /** The handle typed is the person's own X account (A.184): "These are your own tweets" asks first. */
        val ownTweetsChoice: String? = null,
    ) {
        /** How many references the account holds; a change means new ones arrived (web `noteCounts`). */
        val total: Int get() = counts.values.sum()

        /** "12 archive tweets · 3 bookmarks · 1 clipped pages", or null with none. */
        val countsLine: String?
            get() {
                val parts = listOfNotNull(
                    counts["community_archive"]?.takeIf { it > 0 }?.let { "$it archive tweets" },
                    counts["twitter_bookmark"]?.takeIf { it > 0 }?.let { "$it bookmarks" },
                    counts["web_clip"]?.takeIf { it > 0 }?.let { "$it clipped pages" },
                )
                return if (parts.isEmpty()) null else parts.joinToString(" · ")
            }
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** The Community Archive's count refreshes and the X sync's status checks (tests shorten them). */
    var archivePollMillis: Long = 5_000
    var syncPollMillis: Long = 3_000
    private var archivePoll: Job? = null

    /** How many places show the cards now (the sheet's open "Add from other sources"). */
    private var shown = 0

    /** The cards are on screen; [cardsHidden] when they leave it. */
    fun cardsShown() {
        shown += 1
    }

    fun cardsHidden() {
        shown = (shown - 1).coerceAtLeast(0)
    }

    /**
     * A card's line, put in the state by [update]: it stays in its card, and
     * while no card is on screen (the sheet closed, or its sources closed) it
     * is also a toast, [toast] where the line's words would be false there.
     */
    private fun announce(line: String, toast: String = line, update: (State) -> State) {
        _state.update(update)
        if (shown == 0) app.toasts.show(toast, TOAST_SECONDS)
    }

    fun setCAUsername(text: String) = _state.update { it.copy(caUsername = text) }

    /** Counts (`GET /api/external/items?per_page=1`) and the X status, together; a failed one keeps what shows. */
    suspend fun refresh() = coroutineScope {
        val items = async {
            try {
                app.api.get(ApiPath.EXTERNAL_ITEMS, listOf("per_page" to "1")) { o -> counts(o.obj("counts")) }
            } catch (e: ApiError) {
                null
            }
        }
        val status = async {
            try {
                app.api.get(ApiPath.TWITTER_STATUS, read = TwitterSyncStatus::from)
            } catch (e: ApiError) {
                null
            }
        }
        val counts = items.await()
        val x = status.await()
        _state.update { it.copy(counts = counts ?: it.counts, xStatus = x ?: it.xStatus) }
    }

    /** [refresh] in the session's scope (back from Connect X). */
    fun launchRefresh(): Job = scope.launch { refresh() }

    private fun counts(o: JsonObject?): Map<String, Int> =
        o?.entries?.mapNotNull { (key, value) -> value.intValue?.let { key to it } }?.toMap() ?: emptyMap()

    suspend fun refreshTokens() {
        val tokens = try {
            app.api.get(ApiPath.API_TOKENS) { it.list("tokens", ApiTokenRow::from) }
        } catch (e: ApiError) {
            return
        }
        _state.update { it.copy(tokens = tokens) }
    }

    /**
     * "Fetch tweets": the person's own X account (`own_tweets_handle`, the
     * one Loore knows is theirs) gets the choice first ([ownTweetsChoice]),
     * references or entries; any other handle is saved as references at once.
     */
    fun fetchCommunityArchive() {
        val username = JsText.trim(_state.value.caUsername)
        if (username.isEmpty() || _state.value.busy) return
        val own = app.user.value?.ownTweetsHandle
        if (OwnTweets.sameHandle(username, own)) {
            _state.update { it.copy(ownTweetsChoice = own) }
            return
        }
        saveCommunityArchive()
    }

    /** "Save as references" (true) or "Import as entries" (false; the screen goes to the Import card); null: Cancel. */
    fun chooseOwnTweets(asReferences: Boolean?) {
        _state.update { it.copy(ownTweetsChoice = null) }
        if (asReferences == true) saveCommunityArchive()
    }

    /** `POST /api/external/community-archive/fetch {username}`, then the counts every 5 s, 12 times. */
    private fun saveCommunityArchive() {
        val username = JsText.trim(_state.value.caUsername)
        if (username.isEmpty() || _state.value.busy) return
        _state.update { it.copy(busy = true, caStatus = null) }
        scope.launch {
            try {
                app.api.send(ApiRequest.json("POST", ApiPath.COMMUNITY_ARCHIVE_FETCH, buildJsonObject { put("username", username) }))
                announce(FETCHING) { it.copy(caStatus = FETCHING) }
                archivePoll?.cancel()
                archivePoll = scope.launch {
                    repeat(12) {
                        delay(archivePollMillis)
                        refresh()
                    }
                    app.signals.postReferencesChanged()
                }
            } catch (e: ApiError) {
                val line = e.serverMessage ?: "Fetch failed."
                announce(line) { it.copy(caStatus = line) }
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    /** `POST /api/external/twitter/sync`, then the status and counts every 3 s, up to 20 times. */
    fun syncX() {
        if (_state.value.busy) return
        val baseline = _state.value.xStatus?.lastSyncedAt
        _state.update { it.copy(busy = true, syncing = true, xSyncMessage = null) }
        scope.launch {
            try {
                app.api.send(ApiRequest("POST", ApiPath.TWITTER_SYNC))
            } catch (e: ApiError) {
                val line = e.serverMessage ?: "Sync failed."
                announce(line) { it.copy(xSyncMessage = line, syncing = false, busy = false) }
                return@launch
            }
            try {
                for (i in 0 until 20) {
                    delay(syncPollMillis)
                    refresh()
                    val x = _state.value.xStatus
                    val synced = x?.lastSyncedAt
                    if (synced != null && synced != baseline) {
                        val created = x.lastSyncCreated ?: 0
                        val message = if (created > 0) "Synced — $created new bookmark${if (created == 1) "" else "s"}." else "Synced — no new bookmarks."
                        announce(message) { it.copy(xSyncMessage = message) }
                        app.signals.postReferencesChanged()
                        break
                    } else if (x?.revoked == true) {
                        announce(REVOKED, REVOKED_TOAST) { it.copy(xSyncMessage = REVOKED) }
                        break
                    }
                }
                // Timeout: the web shows nothing more.
            } finally {
                _state.update { it.copy(syncing = false, busy = false) }
            }
        }
    }

    /**
     * "Import bookmarks JSON" (craft mode, or without direct sync): the picked
     * file is copied to the cache in pieces, at most [ImportFiles.UPLOAD_LIMIT]
     * (200 MB, the archives' limit; the route takes a request of up to
     * `UPLOAD_MAX_BODY_BYTES`, 201 MB), and sent from disk as the form's
     * `file` part, which the server reads as the JSON body (a bare array or
     * `{bookmarks: […]}`). Neither the file nor its parse is held in memory
     * here (review 4, finding 7). A file that does not start as JSON is not
     * sent. The copy goes afterwards.
     */
    fun importBookmarks(open: () -> InputStream, displayName: String?, limit: Long = ImportFiles.UPLOAD_LIMIT) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, importingJSON = true, importMessage = null) }
        scope.launch {
            val directory = ImportFiles.workDirectory(workRoot)
            try {
                val copy = withContext(Dispatchers.IO) {
                    ImportFiles.copyPicked(open(), directory, ImportFiles.safeName(displayName, "bookmarks.json"), limit)
                }
                if (!withContext(Dispatchers.IO) { startsAsJson(copy) }) {
                    importAnswered(IMPORT_FAILED)
                    return@launch
                }
                val body = ImportFiles.multipartBody("file", "application/json", listOf(copy.name to copy))
                val response = app.api.upload(ApiRequest("POST", ApiPath.BOOKMARKS_IMPORT, timeoutSeconds = BOOKMARKS_TIMEOUT), body)
                val (created, skipped) = app.api.decode(response.body, ApiPath.BOOKMARKS_IMPORT) { o ->
                    (o.int("created") ?: 0) to (o.int("skipped") ?: 0)
                }
                importAnswered("Imported $created bookmark${if (created == 1) "" else "s"} ($skipped already known).")
                refresh()
                app.signals.postReferencesChanged()
            } catch (e: ApiError) {
                importAnswered(e.serverMessage ?: IMPORT_FAILED)
            } catch (e: ImportFiles.FailureException) {
                importAnswered(TOO_LARGE_MESSAGE)
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                importAnswered(IMPORT_FAILED)
            } finally {
                withContext(NonCancellable + Dispatchers.IO) { directory.deleteRecursively() }
                _state.update { it.copy(importingJSON = false, busy = false) }
            }
        }
    }

    private fun importAnswered(line: String) = announce(line) { it.copy(importMessage = line) }

    /** The file's first character after any byte-order mark and spaces is `[` or `{`. */
    private fun startsAsJson(file: java.io.File): Boolean = file.inputStream().buffered().use { input ->
        var b = input.read()
        if (b == 0xEF) { input.read(); input.read(); b = input.read() }
        while (b == ' '.code || b == '\n'.code || b == '\r'.code || b == '\t'.code) b = input.read()
        b == '['.code || b == '{'.code
    }

    /** "Create token": `POST /api/external/tokens {name: "Chrome clipper"}`; the token shows once. */
    fun createToken() {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, tokenMessage = null) }
        scope.launch {
            try {
                val created = app.api.post(ApiPath.API_TOKENS, buildJsonObject { put("name", "Chrome clipper") }, ApiTokenRow::from)
                _state.update { it.copy(newToken = created.token) }
                refreshTokens()
            } catch (e: ApiError) {
                val line = e.serverMessage ?: "Could not create a token."
                announce(line) { it.copy(tokenMessage = line) }
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    /** "Done, I've saved it": the token's plaintext leaves the app's memory. */
    fun closeNewToken() = _state.update { it.copy(newToken = null) }

    /** "Revoke": `DELETE /api/external/tokens/<id>`. */
    fun revoke(id: Int) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, tokenMessage = null) }
        scope.launch {
            try {
                app.api.send(ApiRequest("DELETE", ApiPath.apiToken(id)))
                _state.update { s -> s.copy(tokens = s.tokens.filterNot { it.id == id }) }
            } catch (e: ApiError) {
                val line = e.serverMessage ?: "Could not revoke the token."
                announce(line) { it.copy(tokenMessage = line) }
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    companion object {
        /** The Community Archive card's line after the fetch started ("below" left out on 2026-12-16: the list is not below the card). */
        const val FETCHING = "Fetching in the background. The tweets appear in your references as they arrive."

        /** The X card's line when a sync found the access revoked. */
        const val REVOKED = "X access was revoked — reconnect below."

        /** [REVOKED] as a toast, where "below" would be false (the web's and the iPhone's words). */
        const val REVOKED_TOAST = "X access was revoked. To reconnect, press the plus and open Add from other sources."

        /** How long a card's line stays as a toast. */
        const val TOAST_SECONDS = 6.0

        const val IMPORT_FAILED = "Import failed — is it valid JSON?"
        const val TOO_LARGE_MESSAGE = "This file is larger than 200 MB, the most Loore accepts in one upload."

        /** Seconds for the bookmarks upload (the archives' analyze waits as long). */
        const val BOOKMARKS_TIMEOUT: Long = 300

        /**
         * "Dec 14, 2026" in the person's own time, as the web's `formatDay`
         * (the web, and the app, showed the raw UTC "2026-12-14" before the
         * first-visit stories, 2026-12-14).
         */
        fun day(instant: Instant?, zone: ZoneId = ZoneId.systemDefault()): String? =
            instant?.let { LooreDateFormat.shortDay(it, zone) }

        /** The X card's line for a connected account. */
        fun connectedLine(x: TwitterSyncStatus, zone: ZoneId = ZoneId.systemDefault()): String =
            "Connected as @${x.handle ?: ""}" + (day(x.lastSyncedAt, zone)?.let { " · last synced $it" } ?: "")

        fun revokedLine(x: TwitterSyncStatus): String =
            "X disconnected ${x.handle?.let { "(@$it) " } ?: ""}— access was revoked or expired. Reconnect to resume nightly bookmark sync."

        /** The headline's help line, with what was imported so far. */
    }
}

/**
 * Copying a new clipper token (port of `ClipperTokenCopy`): what the line
 * under the token says, and how long the copy is meant to stay.
 */
object ClipperTokenCopy {
    /**
     * How long the copied token stays on the clipboard. Five minutes: the
     * token is pasted into the extension's options right after it is made
     * (the iPhone's choice, 2026-11-23: "a few minutes").
     */
    const val MINUTES_ON_CLIPBOARD = 5

    /** The clip's label, which also tells the app's own copy apart when it checks before removing it. */
    const val LABEL = "Loore clipper token"

    /** Shown under the token after the tap, and read out by TalkBack. */
    const val COPIED_TEXT = "Copied. Loore takes it off the clipboard after $MINUTES_ON_CLIPBOARD minutes."
    const val TAP_TO_COPY = "Tap the token to copy it."
}
