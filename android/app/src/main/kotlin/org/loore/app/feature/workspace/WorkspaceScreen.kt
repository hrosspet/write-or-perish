package org.loore.app.feature.workspace

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreType
import org.loore.app.state.SessionModels
import org.loore.core.feature.ArtifactDoc
import org.loore.core.feature.ArtifactsStore
import org.loore.core.feature.WorkspaceMenu
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.state.AppState

/**
 * The Artifacts tab root (port of `WorkspaceView`): one workspace whose
 * document switches in place (Profile, Todo, an artifact, the new-artifact
 * form), with the bubbles' menus (#603): Edit opens a document's edit form,
 * Delete asks, deletes and opens the next bubble. Leaving an artifact with
 * unsaved edits asks first. [pinned] shows that document instead of the
 * router's (a workspace route pushed on another tab).
 */
@Composable
fun WorkspaceScreen(app: AppState, models: SessionModels, onLink: (String) -> Unit, pinned: WorkspaceDocument? = null) {
    val store = models.artifacts
    val routed by app.router.workspace.collectAsState()
    // Kept for the session (review 3, finding 1): the open question, the edit asked for and
    // which document holds unsaved text survive a tab switch and a rotation.
    val ws = "workspace/${pinned ?: "tab"}"
    var local by org.loore.app.state.rememberKeptState<WorkspaceDocument?>("$ws/local") { null }
    val document = local ?: pinned ?: routed
    val list by store.state.collectAsState()
    var editRequest by org.loore.app.state.rememberKeptState<WorkspaceDocument?>("$ws/editRequest") { null }
    var deleteTarget by org.loore.app.state.rememberKeptState<ArtifactDoc?>("$ws/deleteTarget") { null }
    var unsavedKind by org.loore.app.state.rememberKeptState<String?>("$ws/unsavedKind") { null }
    var createDirty by org.loore.app.state.rememberKeptState("$ws/createDirty") { false }
    var pendingNav by org.loore.app.state.rememberKeptState<WorkspaceDocument?>("$ws/pendingNav") { null }
    LaunchedEffect(store) {
        store.refresh()
        app.signals.artifactsChanged.drop(1).collect { store.refresh() }
    }
    fun select(next: WorkspaceDocument) {
        // An edit chosen for another document does not outlive this switch.
        if (editRequest != next) editRequest = null
        unsavedKind = null
        createDirty = false
        if (pinned != null) local = next else app.router.workspace.value = next
    }
    /** Through the unsaved-changes guard of the open artifact or new-artifact form. */
    fun guardedSelect(next: WorkspaceDocument) {
        val dirty = when (val open = document) {
            is WorkspaceDocument.Artifact -> unsavedKind == open.kind
            WorkspaceDocument.Create -> createDirty
            else -> false
        }
        if (dirty && next != document) pendingNav = next else select(next)
    }
    fun delete(target: ArtifactDoc) {
        deleteTarget = null
        val title = WorkspaceMenu.label(target)
        models.scope.launch {
            when (val result = store.delete(target.kind)) {
                is ArtifactsStore.DeleteResult.Failed -> app.toasts.show(result.message, 4.0)
                ArtifactsStore.DeleteResult.Deleted -> {
                    val row = WorkspaceMenu.bubbles(store.artifacts)
                    val next = WorkspaceMenu.selectionAfterDeleting(target.kind, document, row)
                    store.markDeleted(target.kind)
                    next?.let(::select)
                    app.toasts.show("$title deleted", 3.0)
                    app.signals.postArtifactsChanged()
                }
            }
        }
    }
    val nav = WorkspaceNav(
        active = document,
        bubbles = WorkspaceMenu.bubbles(list.artifacts),
        onSelect = ::guardedSelect,
        onEdit = { bubble ->
            editRequest = bubble.document
            if (bubble.document != document) guardedSelect(bubble.document)
        },
        onDelete = { deleteTarget = it },
    )
    val requested = editRequest == document
    val taken = { if (editRequest == document) editRequest = null }
    when (val d = document) {
        WorkspaceDocument.Profile -> ProfileScreen(app, models.scope, nav, requested, taken, onLink)
        WorkspaceDocument.Todo -> TodoScreen(app, models.scope, nav, requested, taken, onLink)
        is WorkspaceDocument.Artifact -> key(d.kind) {
            ArtifactScreen(app, store, models.scope, d.kind, nav, requested, taken, onDirty = { dirty ->
                if (dirty) unsavedKind = d.kind else if (unsavedKind == d.kind) unsavedKind = null
            }, onLink = onLink)
        }
        WorkspaceDocument.Create -> key("create") {
            ArtifactScreen(app, store, models.scope, null, nav, false, {}, onDirty = { createDirty = it }, onLink = onLink)
        }
    }
    pendingNav?.let { target ->
        LooreDialog("Unsaved changes", { pendingNav = null; editRequest = null }) {
            Text("You have unsaved edits to this artifact. Leave without saving?", style = LooreType.sans(14.4f), color = Loore.colors.textSecondary)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Spacer(Modifier.weight(1f))
                LooreButton("Cancel", {
                    pendingNav = null
                    // Edit chosen for another bubble waits on this answer: it is dropped too.
                    editRequest = null
                })
                LooreButton("Leave", {
                    pendingNav = null
                    select(target)
                }, kind = ButtonKind.PRIMARY)
            }
        }
    }
    deleteTarget?.let { target ->
        val title = WorkspaceMenu.label(target)
        LooreDialog("Delete artifact?", { deleteTarget = null }) {
            val unsaved = unsavedKind == target.kind
            Text(
                buildAnnotatedString {
                    withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(title) }
                    append(" and its version history will be removed. The AI will no longer see it.")
                    if (unsaved) append(" Your unsaved edits go with it.")
                },
                style = LooreType.sans(14.4f), color = Loore.colors.textSecondary,
            )
            ChoiceButton("Delete", accent = true) { delete(target) }
            ChoiceButton("Cancel") { deleteTarget = null }
        }
    }
}
