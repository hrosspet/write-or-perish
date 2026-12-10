package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.loore.core.model.isContentChanged
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.state.AppState
import org.loore.core.text.JsText

/**
 * One artifact's page (port of `ArtifactsPage.swift`): view, the edit form
 * (also for a new artifact), and its Save. The Save sends the text the form
 * was opened on (`base_content`, #799); when the artifact changed since, the
 * server refuses, nothing is saved and the form keeps the person's text with
 * a note and "Copy my text". [kind] is null while creating. Calls are
 * expected on one thread.
 */
class ArtifactPageModel(
    val kind: String?,
    private val app: AppState,
    val store: ArtifactsStore,
    private val scope: CoroutineScope,
) {
    val creating: Boolean get() = kind == null

    data class State(
        val editing: Boolean = false,
        val content: String = "",
        val description: String = "",
        val newKind: String = "",
        val saving: Boolean = false,
        val saveError: String? = null,
        val newerVersion: Boolean = false,
        /** The text the form opened on ("" for an artifact with no version yet; null while creating). */
        val editBase: String? = null,
        val versionNumber: Int? = null,
    )

    private val _state = MutableStateFlow(State(editing = kind == null))
    val state: StateFlow<State> = _state.asStateFlow()

    /** The open artifact: listed, an empty one under an unused name, or null when deleted or creating. */
    val active: ArtifactDoc? get() = kind?.let { store.resolve(it) }

    val deleted: Boolean get() = kind != null && store.isDeleted(kind)

    /** The form holds text that differs from what was opened. */
    val dirty: Boolean
        get() {
            val s = _state.value
            if (!s.editing) return false
            if (creating) return s.newKind.isNotEmpty() || JsText.trim(s.content).isNotEmpty() || JsText.trim(s.description).isNotEmpty()
            val a = active
            return s.content != (a?.content ?: "") || s.description != (a?.description ?: "")
        }

    val saveEnabled: Boolean
        get() {
            val s = _state.value
            return s.editing && !s.saving && !(creating && !ArtifactKinds.isValidKind(s.newKind)) && JsText.trim(s.description).isNotEmpty()
        }

    /** The list, the view ping (not for a deleted kind), then the version count. */
    suspend fun load() {
        loadList()
        fetchVersionCount()
    }

    /**
     * The list, then the view ping (not for a deleted kind, which would name
     * it again after the cleanup removed its views). An Edit chosen in the
     * menu is taken after this, so the form starts from the server's text.
     */
    suspend fun loadList() {
        store.refresh()
        if (kind != null && store.loaded && !store.isDeleted(kind)) {
            // Without waiting for it, as on the iPhone.
            scope.launch {
                try {
                    app.api.send(ApiRequest("POST", ApiPath.artifactViewed(kind)))
                } catch (e: ApiError) {
                    // Nothing to tell the person.
                }
            }
        }
    }

    fun startEditing() {
        val a = active ?: return
        _state.update {
            it.copy(editing = true, content = a.content, editBase = a.content, saveError = null, newerVersion = false, description = a.description ?: "")
        }
    }

    /** The empty artifact's "Write …". */
    fun startWriting() {
        val a = active ?: return
        _state.update { it.copy(editing = true, content = "", editBase = "", saveError = null, newerVersion = false, description = a.description ?: "") }
    }

    fun cancel() = _state.update { it.copy(editing = false) }

    fun setContent(text: String) = _state.update { it.copy(content = text) }
    fun setDescription(text: String) = _state.update { it.copy(description = text) }
    fun setNewKind(typed: String) = _state.update { it.copy(newKind = ArtifactKinds.sanitizeKindInput(typed)) }

    suspend fun fetchVersionCount() {
        val k = kind
        if (k == null || store.artifact(k)?.exists != true) {
            _state.update { it.copy(versionNumber = null) }
            return
        }
        val count = try {
            app.api.get(ApiPath.artifactVersions(k), read = VersionSummary::list).size
        } catch (e: ApiError) {
            null
        }
        _state.update { it.copy(versionNumber = count) }
    }

    /**
     * `PUT /api/artifacts/<kind>`, then the list again and `artifactsChanged`.
     * Returns the document to open when it is another one (a new artifact),
     * else null.
     */
    suspend fun save(): WorkspaceDocument? {
        val s = _state.value
        val target = if (creating) s.newKind else kind ?: ""
        if (!saveEnabled || target.isEmpty()) return null
        _state.update { it.copy(saving = true, saveError = null, newerVersion = false) }
        try {
            val body = ArtifactTexts.saveBody(s.content, s.description, if (creating) null else s.editBase)
            app.api.send(ApiRequest.json("PUT", ApiPath.artifact(target), body))
            store.refresh()
            app.signals.postArtifactsChanged()
            _state.update { it.copy(editing = false, saving = false) }
            if (creating || target != kind) return WorkspaceDocument.Artifact(target)
            fetchVersionCount()
        } catch (e: ApiError) {
            _state.update {
                if (e.isContentChanged) {
                    // Nothing saved: the artifact changed since the form opened (#799). The text stays.
                    it.copy(saving = false, newerVersion = true, saveError = ArtifactTexts.NEWER_ARTIFACT_EDIT_MESSAGE)
                } else {
                    it.copy(saving = false, saveError = e.serverMessage)
                }
            }
        }
        return null
    }
}
