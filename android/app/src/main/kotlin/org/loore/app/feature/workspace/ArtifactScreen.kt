package org.loore.app.feature.workspace

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.write.rememberCopier
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.feature.ArtifactKinds
import org.loore.core.feature.ArtifactPageModel
import org.loore.core.feature.ArtifactTexts
import org.loore.core.feature.ArtifactsStore
import org.loore.core.feature.IntentionsParser
import org.loore.core.feature.VersionHistorySource
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/**
 * One artifact, or the new-artifact form when [kind] is null (port of
 * `ArtifactsPage.swift`): built-in, custom and unknown kinds, Intentions as
 * entries, the edit form whose Save is refused when the artifact changed since
 * the form opened (#799, the text stays), and the deleted-link page.
 */
@Composable
fun ArtifactScreen(
    app: AppState,
    store: ArtifactsStore,
    scope: CoroutineScope,
    kind: String?,
    nav: WorkspaceNav,
    editRequested: Boolean,
    onEditTaken: () -> Unit,
    onDirty: (Boolean) -> Unit,
    onLink: (String) -> Unit,
) {
    val c = Loore.colors
    // Kept for the session: the form's text, its base and the new-artifact form survive a
    // tab switch and a rotation (review 3, finding 1); dropped when a new artifact is saved
    // or its form cancelled, so the next "+" starts empty.
    val keyName = "artifact/${kind ?: "+create"}"
    val session = org.loore.app.state.LocalSessionModels.current
    val model = org.loore.app.state.rememberKept(keyName) { s -> ArtifactPageModel(kind, app, store, s) }
    val s by model.state.collectAsState()
    val list by store.state.collectAsState()
    var listed by remember(model) { mutableStateOf(false) }
    var showHistory by rememberSaveable(keyName) { mutableStateOf(false) }
    val copy = rememberCopier()
    LaunchedEffect(model) {
        model.loadList()
        listed = true
        model.fetchVersionCount()
    }
    // Edit from a bubble's menu waits for the list, so the form starts from the server's current text.
    LaunchedEffect(editRequested, listed) {
        if (editRequested && listed && kind != null) {
            onEditTaken()
            if (!model.state.value.editing) {
                if (model.active?.exists == true) model.startEditing() else model.startWriting()
            }
        }
    }
    val dirty = model.dirty
    LaunchedEffect(dirty) { onDirty(dirty) }
    val active = if (list.loaded || model.creating) model.active else null
    val deleted = list.loaded && model.deleted
    fun save() {
        scope.launch {
            model.save()?.let { next ->
                // Saved: nothing is unsaved any more, so the switch does not ask.
                onDirty(false)
                if (model.creating) session?.drop(keyName)
                nav.onSelect(next)
            }
        }
    }
    WorkspaceScroll(nav, tag = "artifact") {
        if (!list.loaded && !model.creating) return@WorkspaceScroll
        DocTitleRow(if (model.creating) "New artifact" else active?.title ?: "Artifacts") {
            if (active != null && active.exists) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    VersionChip("v${s.versionNumber ?: 1}", textColor = if (s.editing) c.accent else c.textMuted, tag = "artifact.version") {
                        if (!s.editing) model.startEditing()
                    }
                    Text(LooreDateFormat.date(active.createdAt), style = LooreType.sans(12f), color = c.textMuted.copy(alpha = 0.7f))
                    HistoryLink { showHistory = true }
                }
            }
        }
        if (active != null) DocMetaLine(ArtifactTexts.subtitle(active))
        DocDivider()
        when {
            s.editing -> {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (model.creating) {
                        LooreTextField(
                            s.newKind, model::setNewKind, placeholder = "artifact-name (lowercase, dashes)",
                            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false),
                            modifier = Modifier.testTag("artifact.kind"),
                        )
                        if (s.newKind.isNotEmpty() && !ArtifactKinds.isValidKind(s.newKind)) {
                            Text("Invalid kind: use a short lowercase slug (letters, digits, dashes).", style = LooreType.meta, color = c.accent)
                        }
                    }
                    LooreTextField(
                        s.description, model::setDescription, placeholder = "One-line description — what this artifact is for",
                        modifier = Modifier.testTag("artifact.description"),
                    )
                    DocEditor(
                        s.content, model::setContent,
                        placeholder = if (kind == "memory") "Facts the AI should remember about you..." else "Artifact content (markdown)...",
                        tag = "artifact.editor", minHeight = 300,
                    )
                    s.saveError?.let { error ->
                        Text(error, style = LooreType.meta, color = c.accent)
                        if (s.newerVersion) {
                            LooreButton("Copy my text", {
                                copy(s.content)
                                app.toasts.show("Copied your text")
                            }, modifier = Modifier.testTag("artifact.copyMine"))
                        }
                    }
                    DocEditButtons(s.saving, onSave = { save() }, onCancel = {
                        model.cancel()
                        onDirty(false)
                        if (model.creating) {
                            session?.drop(keyName)
                            nav.onSelect(WorkspaceDocument.Artifact("memory"))
                        }
                    }, saveDisabled = !model.saveEnabled)
                }
            }
            deleted -> Text(
                "This artifact was deleted.", style = LooreType.sans(14.4f), color = c.textMuted, textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(vertical = 40.dp).testTag("artifact.deleted"),
            )
            active != null && active.content.isNotEmpty() -> Box(Modifier.testTag("artifact.content")) {
                if (active.kind == "intentions") IntentionsView(active.content, onLink) else MarkdownView(active.content, MarkdownStyle.profile, onLink)
            }
            active != null -> Column(
                Modifier.fillMaxWidth().padding(vertical = 40.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                ArtifactTexts.kindEmptyIntros[active.kind]?.let {
                    Text(it, style = LooreType.sans(14.4f), color = c.textSecondary, textAlign = TextAlign.Center)
                }
                Text(
                    "Nothing here yet. The AI fills this in during Voice and Text sessions,\nor write your own.",
                    style = LooreType.sans(14.4f), color = c.textMuted, textAlign = TextAlign.Center,
                )
                LooreButton("Write ${active.title}", model::startWriting, kind = ButtonKind.FILLED, modifier = Modifier.testTag("artifact.write"))
            }
        }
    }
    if (showHistory && active != null) {
        val source = remember(active.kind) { VersionHistorySource.artifact(app.api, active, store, app.signals) }
        VersionHistorySheet(app, source, onClose = { showHistory = false }, onReverted = { scope.launch { model.fetchVersionCount() } })
    }
}

/** The intentions artifact as entries (web `IntentionsView`); plain markdown when it has no `## ` entries. */
@Composable
private fun IntentionsView(content: String, onLink: (String) -> Unit) {
    val c = Loore.colors
    val sections = remember(content) { IntentionsParser.parse(content) }
    if (sections.none { it.entries.isNotEmpty() }) {
        MarkdownView(content, MarkdownStyle.profile, onLink)
        return
    }
    Column {
        sections.forEach { section ->
            Column(Modifier.padding(bottom = 40.dp)) {
                if (section.title.isNotEmpty()) {
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.padding(bottom = 17.dp)) {
                        Text(section.title.uppercase(), style = LooreType.sans(13.8f, FontWeight.SemiBold), color = c.accent.copy(alpha = 0.82f))
                        Text("${section.entries.size}", style = LooreType.sans(11.8f), color = c.textMuted)
                    }
                }
                section.entries.forEach { IntentionEntryRow(it) }
            }
        }
    }
}

@Composable
private fun IntentionEntryRow(entry: IntentionsParser.Entry) {
    val c = Loore.colors
    val state = IntentionsParser.statusState(entry.status)
    Row(Modifier.fillMaxWidth().padding(vertical = 14.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        StatusDot(state)
        Column(Modifier.weight(1f)) {
            Text(
                entry.name, style = LooreType.serif(18.6f, FontWeight.SemiBold), color = c.textPrimary,
                modifier = Modifier.alpha(if (state == IntentionsParser.Status.RELEASED) 0.6f else 1f),
            )
            if (entry.status.isNotEmpty()) Text(entry.status, style = LooreType.sans(11.5f), color = c.textMuted, modifier = Modifier.padding(top = 3.dp))
            if (entry.body.isNotEmpty()) {
                Text(entry.body.joinToString(" "), style = LooreType.sans(14.4f), color = c.textSecondary, modifier = Modifier.padding(top = 7.dp))
            }
            if (entry.notes.isNotEmpty()) {
                Row(Modifier.padding(top = 8.dp).height(IntrinsicSize.Min)) {
                    Box(Modifier.width(1.dp).fillMaxHeight().background(c.border))
                    Column(Modifier.padding(start = 12.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        entry.notes.forEach { Text(it, style = LooreType.sans(12.5f), color = c.textMuted) }
                    }
                }
            }
        }
    }
}

@Composable
private fun StatusDot(state: IntentionsParser.Status) {
    val c = Loore.colors
    val modifier = Modifier.padding(top = 4.dp).size(15.dp).semantics { contentDescription = state.name.lowercase() }
    when (state) {
        IntentionsParser.Status.FULFILLED -> Box(modifier.background(c.accent, CircleShape), contentAlignment = Alignment.Center) {
            Text("✓", style = LooreType.sans(8.8f, FontWeight.Bold), color = c.bgDeep)
        }
        IntentionsParser.Status.RELEASED -> Box(modifier.alpha(0.5f).border(1.5.dp, c.borderHover, CircleShape))
        IntentionsParser.Status.INFERRED -> Box(modifier.border(1.5.dp, c.borderHover.copy(alpha = 0.6f), CircleShape))
        IntentionsParser.Status.ACTIVE -> Box(modifier.background(c.accentDim, CircleShape))
    }
}
