package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.double
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat
import java.time.Instant
import kotlin.math.floor
import kotlin.math.roundToInt

/** The dashboard's `latest_profile`. */
data class LatestProfile(
    val id: Int,
    val content: String,
    val generatedBy: String? = null,
    val tokensUsed: Int? = null,
    val createdAt: Instant? = null,
    val sourceTokensUsed: Int? = null,
    /** `{origin: {tokens}}`. */
    val sourceOriginStats: JsonObject? = null,
    val sourceDataCutoff: Instant? = null,
    val generationType: String? = null,
    val hasTTS: Boolean = false,
    val aiUsage: AIUsage? = null,
    /** An edit of the person's is not in this text yet and waits to be merged into it (#619); an older server doesn't say. */
    val editsWaiting: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject): LatestProfile? {
            val id = o.int("id") ?: return null
            return LatestProfile(
                id, o.string("content", ""), o.string("generated_by"), o.int("tokens_used"), o.instant("created_at"),
                o.int("source_tokens_used"), o.obj("source_origin_stats"), o.instant("source_data_cutoff"),
                o.string("generation_type"), o.bool("has_tts", false), o.string("ai_usage")?.let(::AIUsage),
                o.bool("edits_waiting", false),
            )
        }
    }
}

/** `GET /api/export/profile-progress`. */
data class ProfileProgress(
    val running: Boolean,
    val source: String? = null,
    val status: String,
    val progress: Double = 0.0,
    val message: String = "",
    val taskId: String? = null,
    /** A late pre-fill merge (#731, source "merge"): asked with once it has ended. */
    val mergeId: Int? = null,
    val error: String? = null,
    val latestProfileId: Int? = null,
    val batchStepFailed: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject) = ProfileProgress(
            running = o.bool("running", false), source = o.string("source"), status = o.string("status", "idle"),
            progress = o.double("progress") ?: 0.0, message = o.string("message", ""), taskId = o.string("task_id"),
            mergeId = o.int("merge_id"), error = o.string("error"), latestProfileId = o.obj("latest_profile")?.int("id"),
            batchStepFailed = o.bool("batch_step_failed", false),
        )
    }
}

/** The profile's imported-source share, e.g. " (96% public tweets)" (port of `SourceMix.swift`). */
object SourceMix {
    val originLabels = mapOf(
        "twitter" to "public tweets",
        "chatgpt" to "ChatGPT imports",
        "claude" to "Claude imports",
        "markdown" to "markdown imports",
    )

    /** Shares of all tokens (Loore included), rounded like JS `Math.round`; "loore" and 0 % left out; highest first, ties in input order. */
    fun format(stats: List<Pair<String, Int>>): String {
        val total = stats.sumOf { it.second }
        if (total == 0) return ""
        val parts = stats.filter { it.first != "loore" }
            .map { it.first to jsRound(it.second.toDouble() / total * 100) }
            .filter { it.second > 0 }
            .withIndex()
            .sortedWith(compareByDescending<IndexedValue<Pair<String, Int>>> { it.value.second }.thenBy { it.index })
            .map { "${it.value.second}% ${originLabels[it.value.first] ?: it.value.first}" }
        return if (parts.isEmpty()) "" else " (${parts.joinToString(", ")})"
    }

    /** The decoded `source_origin_stats`, keys in code-point order (as Flask sends them). */
    fun format(stats: Map<String, Int>?): String = stats?.let { m -> format(m.entries.sortedBy { it.key }.map { it.key to it.value }) } ?: ""

    /** JS `Math.round`: nearest integer, halves toward +∞. */
    fun jsRound(x: Double): Int {
        val f = floor(x)
        return (if (x - f >= 0.5) f + 1 else f).toInt()
    }
}

/** The Profile page's texts and save rules (port of `ProfilePage`'s statics). */
object ProfileTexts {
    /** "Built from ~N tokens of writing (96% public tweets) · model · Data through …". */
    fun metaLine(profile: LatestProfile): String {
        val source = profile.sourceTokensUsed
        var text = if (source != null && source != 0) {
            "Built from ~${JsText.localeNumber(source)} tokens of writing"
        } else {
            "Generated from ${profile.tokensUsed?.let(JsText::localeNumber) ?: "0"} tokens"
        }
        text += SourceMix.format(originStats(profile.sourceOriginStats))
        text += " · ${profile.generatedBy ?: ""}"
        profile.sourceDataCutoff?.let { text += " · Data through ${LooreDateFormat.date(it, relative = false)}" }
        return text
    }

    /** Below the meta line while an edit waits to be merged into the text on the page (#619); null: no line. */
    fun waitingLine(profile: LatestProfile): String? =
        "Some of your edits are not in this version yet. The next update adds them.".takeIf { profile.editsWaiting }

    fun originStats(o: JsonObject?): Map<String, Int> = o?.entries?.associate { (key, value) ->
        val tokens = (value as? JsonObject)?.get("tokens") as? JsonPrimitive
        key to (tokens?.doubleOrNull?.toInt() ?: 0)
    } ?: emptyMap()

    /** No message yet → "Starting generation..."; sync → "{message} · {n}%"; batch and a late merge → the message. */
    fun progressLabel(progress: ProfileGenerationWatcher.Progress?): String {
        if (progress == null || !progress.running || progress.message.isEmpty()) return "Starting generation..."
        if (progress.source != "sync") return progress.message
        return "${progress.message} · ${progress.progress.roundToInt()}%"
    }

    /** Where Save sends the editor's text. */
    sealed interface SaveTarget {
        /** `PUT /api/profile/<id>`: a new version with the version the edit started from as its predecessor (#183). */
        data class Update(val id: Int) : SaveTarget
        /** `POST /api/profile/`: the first profile. */
        data object Create : SaveTarget
        /** A version was generated while the editor was open: ask first. */
        data object NewerVersionArrived : SaveTarget
    }

    fun saveTarget(editingBaseId: Int?, latestId: Int?): SaveTarget {
        if (latestId != editingBaseId) return SaveTarget.NewerVersionArrived
        return latestId?.let { SaveTarget.Update(it) } ?: SaveTarget.Create
    }

    /** "Save mine as a new version": a `PUT` to the version the edit started from (#183 review), or the first `POST`. */
    fun saveAsNewTarget(editingBaseId: Int?): SaveTarget = editingBaseId?.let { SaveTarget.Update(it) } ?: SaveTarget.Create
}

/**
 * App-wide watcher for profile generation (port of `ProfileGenerationWatcher`,
 * the web's): polls `/api/export/profile-progress` while a build runs (60 s
 * for the batch pipeline, 5 s for the synchronous task, no duration cap, stops
 * after 10 errors in a row), publishes progress for the Profile page and
 * toasts the outcome. It follows a late pre-fill merge too (#731).
 */
class ProfileGenerationWatcher(private val scope: CoroutineScope) {
    data class Progress(
        val running: Boolean,
        val status: String,
        val progress: Double,
        val message: String,
        val source: String? = null,
        val latestProfileId: Int? = null,
    )

    enum class Outcome(val wire: String) { COMPLETED("completed"), FAILED("failed"), STALLED("stalled") }

    var active = false
        private set
    private val _progress = MutableStateFlow<Progress?>(null)
    val progress: StateFlow<Progress?> = _progress.asStateFlow()

    /** Bumped on every end of a watch. */
    private val _doneCount = MutableStateFlow(0)
    val doneCount: StateFlow<Int> = _doneCount.asStateFlow()

    private var source: String? = null
    private var syncTaskId: String? = null
    var mergeId: Int? = null
        private set

    /** Never seen running → not set; seen running → the latest profile id then (null: no profile yet). */
    private var startVersionSet = false
    private var startVersion: Int? = null
    private var sawBuild = false
    private var batchPendingHint = false
    private var loop: Job? = null

    var showToast: (String, Double) -> Unit = { _, _ -> }
    var clearUserFlags: () -> Unit = {}
    var fetch: suspend (taskId: String?, mergeId: Int?) -> ProfileProgress = { _, _ -> throw CancellationException() }

    /** The user payload says a build is running. */
    fun userLoaded(user: CurrentUser) {
        if (user.profileGenerationTaskId == null && !user.profileBatchPending && !user.profileMergePending) return
        batchPendingHint = user.profileBatchPending
        start()
    }

    /** A build started (an import returned a profile task). */
    fun start() {
        if (active) return
        active = true
        loop?.cancel()
        loop = scope.launch { run() }
    }

    /** Polling right now (not paused, not ended). */
    val polling: Boolean get() = loop?.isActive == true

    /** The app went to the background: no polling until [resume] (review 3, finding 5). The watch stays. */
    fun pause() {
        loop?.cancel()
        loop = null
    }

    /** Back in the foreground: a watch still on polls again, at once. */
    fun resume() {
        if (active && loop?.isActive != true) loop = scope.launch { run() }
    }

    fun stop() {
        loop?.cancel()
        loop = null
        active = false
        source = null
        syncTaskId = null
        mergeId = null
        startVersionSet = false
        startVersion = null
        sawBuild = false
        _progress.value = null
    }

    private val intervalMs: Long
        get() = if ((source ?: if (batchPendingHint) "batch" else "sync") == "batch") BATCH_INTERVAL_MS else SYNC_INTERVAL_MS

    private suspend fun run() {
        var errors = 0
        var lastStatus: String? = null
        while (active && scope.isActive) {
            try {
                val data = fetch(syncTaskId, mergeId)
                if (!active) return
                errors = 0
                lastStatus = data.status
                handle(data)
                if (!active) return
            } catch (e: ApiError) {
                if (e.isCancelled) return
                errors += 1
                if (errors >= MAX_CONSECUTIVE_ERRORS) {
                    if (lastStatus != "failed") gaveUp()
                    return
                }
            }
            delay(intervalMs)
        }
    }

    /** One poll answer. Returns the terminal outcome, if any. */
    fun handle(data: ProfileProgress): Outcome? {
        if (!active) return null
        if (data.running) {
            source = data.source
            if (data.source == "batch" || data.source == "sync") sawBuild = true
            if (data.source == "sync" && data.taskId != null && data.taskId != syncTaskId) syncTaskId = data.taskId
            if (data.source == "merge" && data.mergeId != null && data.mergeId != mergeId) mergeId = data.mergeId
            if (!startVersionSet) {
                startVersionSet = true
                startVersion = data.latestProfileId
            }
            _progress.value = Progress(true, data.status, data.progress, data.message, data.source, data.latestProfileId)
            return null
        }
        val sawRunning = startVersionSet
        val newVersion = sawRunning && data.latestProfileId != startVersion
        // `unchanged`: the late merge ended without a version; a build seen during this watch keeps its own outcome.
        val status = if (data.status == "unchanged" && sawBuild) "idle" else data.status
        val outcome = when {
            status == "unchanged" -> null
            status == "failed" -> Outcome.FAILED
            status == "stalled" || (status == "idle" && sawRunning && data.batchStepFailed) -> Outcome.STALLED
            status == "completed" || (status == "idle" && newVersion) -> Outcome.COMPLETED
            status == "idle" && sawRunning -> Outcome.STALLED
            else -> null
        }
        reset()
        if (outcome != null) _progress.value = Progress(false, outcome.wire, 0.0, "")
        _doneCount.update { it + 1 }
        when (outcome) {
            Outcome.COMPLETED -> showToast("Your profile has been updated ✓", 6.0)
            Outcome.FAILED -> showToast("Profile generation failed", 3.0)
            Outcome.STALLED -> showToast("Profile generation stopped before finishing — it will be retried in the background", 3.0)
            null -> {}
        }
        return outcome
    }

    /** Polling gave up on errors: stop quietly, still signal done. */
    fun gaveUp() {
        if (!active) return
        reset()
        _doneCount.update { it + 1 }
    }

    private fun reset() {
        active = false
        source = null
        syncTaskId = null
        mergeId = null
        startVersionSet = false
        startVersion = null
        sawBuild = false
        batchPendingHint = false
        clearUserFlags()
    }

    companion object {
        const val BATCH_INTERVAL_MS = 60_000L
        const val SYNC_INTERVAL_MS = 5_000L
        const val MAX_CONSECUTIVE_ERRORS = 10

        /** The poll's query: `task_id` and `merge_id` when known. */
        fun query(taskId: String?, mergeId: Int?): List<Pair<String, String>> =
            listOfNotNull(taskId?.let { "task_id" to it }, mergeId?.let { "merge_id" to "$it" })
    }
}

/**
 * The Profile page's data (port of `ProfilePage`'s loading and saving): the
 * dashboard's `latest_profile`, the version count, and Save with its two
 * questions (a newer version arrived while editing; the audio no longer
 * matches). Calls are expected on one thread.
 */
class ProfileModel(private val app: AppState) {
    data class State(
        val loading: Boolean = true,
        val profile: LatestProfile? = null,
        val versionNumber: Int? = null,
        val editing: Boolean = false,
        val content: String = "",
        val saving: Boolean = false,
        /** The version the editor's text started from (null: "Write Profile" with no profile). */
        val editingBaseId: Int? = null,
        val question: Question? = null,
    )

    enum class Question { REGENERATE_TTS, NEWER_VERSION }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** The dashboard is the web page's source of truth (`latest_profile` carries `has_tts`). */
    suspend fun fetchProfile() {
        try {
            val latest = app.api.get(ApiPath.DASHBOARD) { o -> o.obj("latest_profile")?.let(LatestProfile::from) }
            _state.update { s ->
                s.copy(profile = latest, content = if (!s.editing && latest != null) latest.content else s.content)
            }
        } catch (e: ApiError) {
            // The page then shows what it had, or the empty state.
        }
        _state.update { it.copy(loading = false) }
        fetchVersionCount()
    }

    suspend fun fetchVersionCount() {
        if (_state.value.profile == null) return
        try {
            val count = app.api.get(ApiPath.PROFILE_VERSIONS, read = VersionSummary::list).size
            _state.update { it.copy(versionNumber = count) }
        } catch (e: ApiError) {
            // The chip shows no number.
        }
    }

    fun startEditing() = _state.update { it.copy(editing = true, content = it.profile?.content ?: "", editingBaseId = it.profile?.id) }
    fun cancel() = _state.update { it.copy(editing = false) }
    fun setContent(text: String) = _state.update { it.copy(content = text) }
    fun dismissQuestion() = _state.update { it.copy(question = null) }

    /** Save: asks first when a newer version arrived, or when the audio would no longer match. */
    suspend fun save(regenerateTts: Boolean? = null) {
        val s = _state.value
        if (s.saving || JsText.trim(s.content).isEmpty()) return
        val target = ProfileTexts.saveTarget(s.editingBaseId, s.profile?.id)
        if (target == ProfileTexts.SaveTarget.NewerVersionArrived) {
            _state.update { it.copy(question = Question.NEWER_VERSION) }
            return
        }
        val profile = s.profile
        if (target is ProfileTexts.SaveTarget.Update && profile != null && profile.hasTTS && regenerateTts == null && s.content != profile.content) {
            _state.update { it.copy(question = Question.REGENERATE_TTS) }
            return
        }
        send(target, regenerateTts)
    }

    /** "Save mine as a new version": the new version starts without audio, as on the iPhone. */
    suspend fun saveAsNew() {
        _state.update { it.copy(question = null) }
        send(ProfileTexts.saveAsNewTarget(_state.value.editingBaseId), regenerateTts = true)
    }

    /** "Discard my edit": shows the new version. */
    fun discardEdit() = _state.update { it.copy(question = null, editing = false, content = it.profile?.content ?: "") }

    private suspend fun send(target: ProfileTexts.SaveTarget, regenerateTts: Boolean?) {
        val s = _state.value
        if (s.saving || JsText.trim(s.content).isEmpty()) return
        _state.update { it.copy(saving = true, question = null) }
        try {
            when (target) {
                is ProfileTexts.SaveTarget.Update -> app.api.send(
                    ApiRequest.json(
                        "PUT", ApiPath.profileItem(target.id),
                        buildJsonObject {
                            put("content", s.content)
                            if (regenerateTts == true) put("regenerate_tts", true)
                        },
                    ),
                )
                ProfileTexts.SaveTarget.Create -> app.api.send(ApiRequest.json("POST", ApiPath.PROFILE, buildJsonObject { put("content", s.content) }))
                ProfileTexts.SaveTarget.NewerVersionArrived -> {
                    _state.update { it.copy(saving = false) }
                    return
                }
            }
            _state.update { it.copy(editing = false, saving = false) }
            fetchProfile()
        } catch (e: ApiError) {
            // The web logs save errors only; the editor keeps the text.
            _state.update { it.copy(saving = false) }
        }
    }

    companion object {
        fun historySource(app: AppState) = VersionHistorySource(
            "Profile History",
            "profile",
            loadVersions = { app.api.get(ApiPath.PROFILE_VERSIONS, read = VersionSummary::list) },
            loadContent = { v -> v.id.rowId?.let { app.api.get(ApiPath.profileVersion(it), read = VersionSummary::content) } ?: "" },
            revert = { v -> v.id.rowId?.let { app.api.send(ApiRequest("POST", ApiPath.profileRevert(it))) } },
        )
    }
}
