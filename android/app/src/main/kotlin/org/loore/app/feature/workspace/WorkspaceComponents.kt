package org.loore.app.feature.workspace

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.ArtifactDoc
import org.loore.core.feature.WorkspaceBubble
import org.loore.core.feature.WorkspaceMenu
import org.loore.core.feature.WorkspaceMenuItem
import org.loore.core.nav.WorkspaceDocument

// Pieces shared by Profile, Todo, Artifacts and Prompts (port of
// `WorkspaceComponents.swift`): the bubble row, the "● vN · date" chip, the
// "history" link, the meta line, the accent divider and the raw-markdown editor.

/** What the workspace does for the bubble row: selection, a bubble's Edit and Delete. */
class WorkspaceNav(
    val active: WorkspaceDocument,
    val bubbles: List<WorkspaceBubble>,
    val onSelect: (WorkspaceDocument) -> Unit,
    val onEdit: (WorkspaceBubble) -> Unit,
    val onDelete: (ArtifactDoc) -> Unit,
)

/** Page scaffold for workspace documents: the bubble row, then the page, with the web's gutters and reading width. */
@Composable
fun WorkspaceScroll(nav: WorkspaceNav, tag: String, content: @Composable ColumnScope.() -> Unit) {
    val c = Loore.colors
    Box(Modifier.fillMaxSize().background(c.bgDeep), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier.widthIn(max = 800.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                .padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp).testTag(tag),
        ) {
            ArtifactsNavRow(nav)
            content()
        }
    }
}

/** The wrapped bubble row (web `ArtifactsNav`); a long press opens a bubble's menu (#603), a tap selects. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun ArtifactsNavRow(nav: WorkspaceNav) {
    val c = Loore.colors
    FlowRow(Modifier.fillMaxWidth().padding(bottom = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        nav.bubbles.forEach { bubble ->
            val document = bubble.document
            val isActive = nav.active == document
            val items = WorkspaceMenu.items(bubble)
            var menu by remember { mutableStateOf(false) }
            Box {
                Text(
                    bubble.title,
                    style = LooreType.sans(12.8f),
                    color = if (isActive) c.textPrimary else c.textMuted,
                    modifier = Modifier
                        .background(if (isActive) c.bgCard else c.bgDeep, CircleShape)
                        .border(1.dp, if (isActive) c.accent else c.border, CircleShape)
                        .combinedClickable(
                            role = Role.Button,
                            onLongClick = if (items.isEmpty()) null else ({ menu = true }),
                            onClick = { if (!isActive || document == WorkspaceDocument.Create) nav.onSelect(document) },
                        )
                        .semantics {
                            selected = isActive
                            contentDescription = if (document == WorkspaceDocument.Create) "Create a new artifact" else bubble.title
                            if (items.isNotEmpty()) {
                                customActions = buildList {
                                    add(CustomAccessibilityAction("Edit") { nav.onEdit(bubble); true })
                                    if (WorkspaceMenuItem.DELETE in items) bubble.artifact?.let { a -> add(CustomAccessibilityAction("Delete") { nav.onDelete(a); true }) }
                                }
                            }
                        }
                        .padding(vertical = 8.dp, horizontal = 14.dp)
                        .testTag("artifactsNav.${bubble.title}"),
                )
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text("Edit") }, onClick = {
                        menu = false
                        nav.onEdit(bubble)
                    })
                    if (WorkspaceMenuItem.DELETE in items) {
                        bubble.artifact?.let { a ->
                            DropdownMenuItem(text = { Text("Delete", color = c.accent) }, onClick = {
                                menu = false
                                nav.onDelete(a)
                            })
                        }
                    }
                }
            }
        }
    }
}

/** The page title plus the header extras, wrapping like the web's flex row. */
@Composable
fun DocTitleRow(title: String, extras: @Composable () -> Unit = {}) {
    FlowRow(
        Modifier.fillMaxWidth().padding(bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(16.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        Text(title, style = LooreType.pageTitle, color = Loore.colors.textPrimary, modifier = Modifier.semantics { heading() })
        extras()
    }
}

/** "● v{N} · {date}" (green dot): a tap enters edit mode, or saves while editing. */
@Composable
fun VersionChip(text: String, textColor: Color = Loore.colors.textMuted, dotColor: Color = Loore.colors.success, tag: String = "doc.version", onClick: () -> Unit) {
    Row(
        Modifier.heightIn(min = 32.dp).clickable(role = Role.Button, onClick = onClick).testTag(tag),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Box(Modifier.size(6.dp).background(dotColor, CircleShape))
        Text(text, style = LooreType.sans(12.8f), color = textColor)
    }
}

/** The underlined "history" link. */
@Composable
fun HistoryLink(onClick: () -> Unit) {
    Text(
        "history",
        style = LooreType.sans(12f).copy(textDecoration = TextDecoration.Underline),
        color = Loore.colors.textMuted.copy(alpha = 0.7f),
        modifier = Modifier.heightIn(min = 32.dp).clickable(role = Role.Button, onClick = onClick).padding(vertical = 8.dp).testTag("doc.history"),
    )
}

/** The muted meta line under the header. */
@Composable
fun DocMetaLine(text: String) {
    Text(text, style = LooreType.meta, color = Loore.colors.textMuted.copy(alpha = 0.7f), modifier = Modifier.padding(bottom = 16.dp))
}

/** What a person should know about the text below, under the meta line (web `role="status"`: sans 0.8rem, accent). */
@Composable
fun DocStatusLine(text: String, tag: String) {
    Text(text, style = LooreType.sans(12.8f), color = Loore.colors.accent,
        modifier = Modifier.padding(bottom = 16.dp).semantics { liveRegion = LiveRegionMode.Polite }.testTag(tag))
}

/** The 1 dp accent divider under a document header. */
@Composable
fun DocDivider() {
    Box(Modifier.fillMaxWidth().padding(bottom = 24.dp).heightIn(min = 1.dp, max = 1.dp).background(Loore.colors.accentDim.copy(alpha = 0.3f)))
}

/** The raw-markdown editor. */
@Composable
fun DocEditor(text: String, onChange: (String) -> Unit, placeholder: String, tag: String, minHeight: Int = 400) {
    LooreTextField(text, onChange, placeholder = placeholder, singleLine = false, maxLines = Int.MAX_VALUE,
        modifier = Modifier.heightIn(min = minHeight.dp).testTag(tag))
}

/** Save (filled, "Saving...") and Cancel (outline). */
@Composable
fun DocEditButtons(saving: Boolean, onSave: () -> Unit, onCancel: () -> Unit, saveDisabled: Boolean = false) {
    Row(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        LooreButton(if (saving) "Saving..." else "Save", onSave, kind = ButtonKind.FILLED, enabled = !saving && !saveDisabled,
            modifier = Modifier.testTag("doc.save"))
        LooreButton("Cancel", onCancel)
    }
}
