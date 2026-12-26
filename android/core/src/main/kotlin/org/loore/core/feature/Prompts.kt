package org.loore.core.feature

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.objects
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import java.time.Instant

/** A row of `GET /api/prompts/`. */
data class PromptSummary(
    val promptKey: String,
    val title: String,
    val preview: String = "",
    val versionNumber: Int = 0,
    val generatedBy: String? = null,
    val createdAt: Instant? = null,
    val defaultUpdated: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject): PromptSummary? {
            val key = o.string("prompt_key") ?: return null
            return PromptSummary(
                key, o.string("title") ?: key, o.string("preview", ""), o.int("version_number") ?: 0,
                o.string("generated_by"), o.instant("created_at"), o.bool("default_updated", false),
            )
        }

        fun list(o: JsonObject) = o.objects("prompts").mapNotNull(::from)
    }
}

/**
 * `{prompt}` from `GET`/`PUT /api/prompts/<key>` and the revert and acknowledge routes. [editable] false:
 * read only (the web's `editable`; the first letters' reflection prompt for the founder, who reads its
 * template); absent: editable.
 */
data class PromptDoc(
    val rowId: Int? = null,
    val promptKey: String,
    val title: String,
    val content: String,
    val generatedBy: String? = null,
    val createdAt: Instant? = null,
    val versionNumber: Int = 0,
    val defaultUpdated: Boolean = false,
    val editable: Boolean = true,
) {
    companion object {
        fun from(o: JsonObject) = PromptDoc(
            o.int("id"), o.string("prompt_key", ""), o.string("title", ""), o.string("content", ""), o.string("generated_by"),
            o.instant("created_at"), o.int("version_number") ?: 0, o.bool("default_updated", false),
            o.bool("editable", true),
        )

        fun envelope(o: JsonObject): PromptDoc = from(o.obj("prompt") ?: throw IllegalArgumentException("missing prompt"))
    }
}

/**
 * One prompt (port of `PromptDetailView`, the web's `PromptDetailPage`):
 * view, edit, the "default updated" banner, and the history with the file
 * default as v0. Calls are expected on one thread.
 */
class PromptDetailModel(private val app: AppState, val key: String) {
    data class State(
        val loading: Boolean = true,
        val prompt: PromptDoc? = null,
        val editing: Boolean = false,
        val content: String = "",
        val saving: Boolean = false,
        val newDefaultContent: String? = null,
        val dismissing: Boolean = false,
    )

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** A 404 ("Unknown prompt key") leaves no prompt: "Prompt not found." */
    suspend fun load() {
        try {
            val doc = app.api.get(ApiPath.prompt(key), read = PromptDoc::envelope)
            // An edit in progress keeps its text when the page loads again.
            _state.update { it.copy(prompt = doc, content = if (it.editing) it.content else doc.content) }
        } catch (e: ApiError) {
            // "Prompt not found."
        }
        _state.update { it.copy(loading = false) }
    }

    fun adopt(doc: PromptDoc) = _state.update { it.copy(prompt = doc, content = doc.content) }

    /** A prompt the server marks as not editable opens no editor. */
    fun startEditing() = _state.update {
        if (it.prompt?.editable == false) it else it.copy(editing = true, content = it.prompt?.content ?: "")
    }
    fun cancel() = _state.update { it.copy(editing = false, content = it.prompt?.content ?: "") }
    fun setContent(text: String) = _state.update { it.copy(content = text) }

    /** `PUT /api/prompts/<key> {content}`; a failure says why for 10 s. */
    suspend fun save() {
        val s = _state.value
        if (s.saving || JsText.trim(s.content).isEmpty()) return
        _state.update { it.copy(saving = true) }
        try {
            val doc = app.api.put(ApiPath.prompt(key), buildJsonObject { put("content", s.content) }, PromptDoc::envelope)
            adopt(doc)
            _state.update { it.copy(editing = false) }
        } catch (e: ApiError) {
            app.toasts.show(e.serverMessage ?: "Failed to save prompt.", 10.0)
        }
        _state.update { it.copy(saving = false) }
    }

    suspend fun viewNewDefault() {
        try {
            val text = app.api.get(ApiPath.promptDefault(key), read = VersionSummary::content)
            _state.update { it.copy(newDefaultContent = text) }
        } catch (e: ApiError) {
            // Nothing shows.
        }
    }

    suspend fun acceptNewDefault() {
        try {
            adopt(app.api.post(ApiPath.promptRevertToDefault(key), read = PromptDoc::envelope))
            _state.update { it.copy(newDefaultContent = null) }
        } catch (e: ApiError) {
            // The banner stays.
        }
    }

    suspend fun dismissDefault() {
        _state.update { it.copy(dismissing = true) }
        try {
            val doc = app.api.post(ApiPath.promptAcknowledgeDefault(key), read = PromptDoc::envelope)
            _state.update { it.copy(prompt = doc, newDefaultContent = null) }
        } catch (e: ApiError) {
            // The banner stays.
        }
        _state.update { it.copy(dismissing = false) }
    }

    /**
     * The history: the file default is v0 and reverts with `revert-to-default`. A prompt the server marks
     * as not editable has no "Revert to this version".
     */
    fun historySource(title: String, editable: Boolean = true) = VersionHistorySource(
        "$title History",
        "prompt",
        loadVersions = { app.api.get(ApiPath.promptVersions(key), read = VersionSummary::list) },
        loadContent = { v ->
            when (val id = v.id) {
                VersionId.FileDefault -> app.api.get(ApiPath.promptDefault(key), read = VersionSummary::content)
                is VersionId.Row -> app.api.get(ApiPath.promptVersion(key, id.id), read = VersionSummary::content)
            }
        },
        revert = if (editable) this::revertTo else null,
    )

    /** "Revert to this version" in the history: the file default (v0) with `revert-to-default`. */
    private suspend fun revertTo(v: VersionSummary) {
        val path = when (val id = v.id) {
            VersionId.FileDefault -> ApiPath.promptRevertToDefault(key)
            is VersionId.Row -> ApiPath.promptRevert(key, id.id)
        }
        adopt(app.api.post(path, read = PromptDoc::envelope))
    }

    companion object {
        // "cohort": the first letters' reflection prompt as Loore made it for the person (their letter and
        // question filled in), their default.
        fun label(generatedBy: String?) = when (generatedBy) {
            "default", "cohort" -> "default"
            "user" -> "edited manually"
            "revert" -> "reverted"
            else -> generatedBy ?: ""
        }
    }
}
