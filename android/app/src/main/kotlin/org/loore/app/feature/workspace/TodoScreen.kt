package org.loore.app.feature.workspace

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ProcessLifecycleOwner
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.markdown.InlineMarkdown
import org.loore.core.feature.TodoDoc
import org.loore.core.feature.TodoModel
import org.loore.core.feature.TodoSections
import org.loore.core.feature.VersionHistorySource
import org.loore.core.state.AppState
import org.loore.core.text.JsText
import org.loore.core.text.LooreDateFormat

/**
 * The Todo (port of `TodoPage.swift`): sections from `##` headings with
 * their items, ticks saved over the shown list (#795), quick add to Today,
 * and the editor whose Save sends the revision it was opened on (#476): a
 * refusal asks "Save mine anyway" / "Show the newest list" / "Keep editing",
 * and texts set aside stay below.
 */
@Composable
fun TodoScreen(
    app: AppState,
    scope: CoroutineScope,
    nav: WorkspaceNav,
    editRequested: Boolean,
    onEditTaken: () -> Unit,
    onLink: (String) -> Unit,
) {
    val c = Loore.colors
    // The session's scope: a save in flight finishes after the page is left (the iPhone's Task does too).
    val model = remember(app) { TodoModel(app, scope) }
    OnReturnToForeground(model) { scope.launch { model.fetch() } }
    val todo by model.todo.collectAsState()
    val loading by model.loading.collectAsState()
    val kept by model.keptTexts.collectAsState()
    var editing by remember { mutableStateOf<String?>(null) }
    var openedOn by remember { mutableStateOf<TodoDoc?>(null) }
    var conflict by remember { mutableStateOf<TodoDoc?>(null) }
    var saving by remember { mutableStateOf(false) }
    var showHistory by remember { mutableStateOf(false) }
    var quick by remember { mutableStateOf("") }
    var quickOpen by remember { mutableStateOf(false) }
    var addingKey by remember { mutableStateOf<String?>(null) }
    fun openEditor(on: TodoDoc?) {
        openedOn = on
        editing = on?.content ?: ""
    }
    LaunchedEffect(model) {
        model.fetch()
        // Reloads when the list changes elsewhere in the app (an approved change, an applied proposal).
        app.signals.todoChanged.drop(1).collect { model.fetch() }
    }
    // Edit chosen in the Todo bubble's menu (#603): the editor, once the list is loaded.
    LaunchedEffect(editRequested, loading) {
        if (editRequested && !loading) {
            onEditTaken()
            if (editing == null) openEditor(model.todo.value)
        }
    }
    fun save(text: String, base: TodoDoc?) {
        if (saving) return
        saving = true
        scope.launch {
            when (val result = model.save(text, base)) {
                TodoModel.SaveResult.Saved -> editing = null
                is TodoModel.SaveResult.Changed -> conflict = result.newest
                TodoModel.SaveResult.Failed -> {}
            }
            saving = false
        }
    }
    WorkspaceScroll(nav, tag = "todo") {
        val text = editing
        val doc = todo
        DocTitleRow("Todo") {
            if (doc != null) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    // The version chip opens the editor (and saves while editing), as on the iPhone.
                    VersionChip("v${doc.versionNumber ?: ""} · ${LooreDateFormat.date(doc.createdAt)}", tag = "todo.version") {
                        if (text != null) save(text, openedOn) else openEditor(doc)
                    }
                    HistoryLink { showHistory = true }
                    if (text == null) {
                        Text(
                            if (quickOpen) "×" else "+",
                            style = LooreType.sans(16f),
                            color = if (quickOpen) c.accent else c.textMuted,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.size(36.dp)
                                .clickable(role = Role.Button) {
                                    quickOpen = !quickOpen
                                    if (!quickOpen) quick = ""
                                }
                                .semantics { contentDescription = if (quickOpen) "Close quick-add" else "Quick-add task" }
                                .padding(top = 6.dp)
                                .testTag("todo.quickAdd"),
                        )
                    }
                }
            }
        }
        if (doc != null && quickOpen && text == null) {
            LooreTextField(
                quick, { quick = it }, placeholder = "Add a task to Today and press Enter",
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    val task = quick
                    quick = ""
                    scope.launch { if (!model.quickAdd(task)) quick = task }
                }),
                modifier = Modifier.padding(bottom = 8.dp).testTag("todo.quickAddField"),
            )
        }
        if (doc != null) DocMetaLine("Last updated by ${TodoSections.updatedByLabel(doc.generatedBy)} · ${LooreDateFormat.date(doc.createdAt)}")
        DocDivider()
        when {
            loading && doc == null && text == null -> LoadingLine()
            text != null -> {
                DocEditor(text, { editing = it }, placeholder = "Todo list", tag = "todo.editor")
                DocEditButtons(saving, onSave = { save(text, openedOn) }, onCancel = { editing = null }, saveDisabled = JsText.trim(text).isEmpty())
            }
            doc == null -> Column(
                Modifier.fillMaxWidth().padding(vertical = 40.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                Text(
                    "Your todo list is the concrete counterpart to intentions — specific, finishable tasks; as you write and talk, the AI notices completions, new items, and priorities, and proposes updates that apply only when you confirm.",
                    style = LooreType.sans(14.4f), color = c.textSecondary, textAlign = TextAlign.Center,
                )
                Text(
                    "No todo list yet. Create one to track your tasks.", style = LooreType.sans(14.4f, FontWeight.Normal),
                    color = c.textMuted, textAlign = TextAlign.Center,
                )
                LooreButton("Create Todo", { openEditor(null) }, kind = ButtonKind.FILLED, modifier = Modifier.testTag("todo.create"))
            }
            else -> TodoSections.parse(doc.content).forEach { section ->
                Column(Modifier.padding(bottom = 28.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 12.dp)) {
                        Text(section.title.uppercase(), style = LooreType.sans(10.9f, FontWeight.Medium), color = c.accent.copy(alpha = 0.6f))
                        Text("${TodoSections.countAll(section.items)}", style = LooreType.sans(10.4f), color = c.textMuted)
                    }
                    section.items.forEach {
                        TodoRow(
                            it, 0, addingKey, { key -> addingKey = key }, { item -> scope.launch { model.toggle(item) } },
                            { item, newText -> scope.launch { model.insertAfter(item, newText) } }, onLink,
                        )
                    }
                    if (section.items.isEmpty()) Text("No items", style = LooreType.sans(12.8f, italic = true), color = c.textMuted)
                }
            }
        }
        // The user's texts kept by "Show the newest list" (#476): under the editor, and still here after it closes.
        kept.forEachIndexed { index, keptText ->
            Column(
                Modifier.fillMaxWidth().padding(top = 12.dp).border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)).padding(12.dp)
                    .testTag("todo.keptText"),
            ) {
                Text(
                    if (kept.size > 1) "Your text, not saved (${index + 1} of ${kept.size})" else "Your text, not saved",
                    style = LooreType.eyebrow, color = c.accent,
                )
                Text(keptText, style = LooreType.sans(13.6f), color = c.textSecondary, maxLines = 12)
                LooreButton("Discard", { model.discardKept(index) }, kind = ButtonKind.QUIET)
            }
        }
    }
    conflict?.let { newest ->
        LooreDialog("Your todo list changed after you opened the editor", { conflict = null }) {
            DialogBodyText("Your text wasn't saved. Saving it anyway replaces those changes; the newer version stays in history.")
            ChoiceButton("Save mine anyway") {
                conflict = null
                editing?.let { save(it, newest) }
            }
            ChoiceButton("Show the newest list") {
                conflict = null
                editing?.let(model::keep)
                openEditor(newest)
            }
            ChoiceButton("Keep editing") { conflict = null }
        }
    }
    if (showHistory) {
        val source = remember(model) {
            VersionHistorySource.todo(app.api) { reverted ->
                model.adopt(reverted)
                if (reverted != null && editing != null) editing = reverted.content
            }
        }
        VersionHistorySheet(app, source, onClose = { showHistory = false })
    }
}

/** Runs [onReturn] when the app comes back to the foreground while this screen is shown. */
@Composable
internal fun OnReturnToForeground(key: Any, onReturn: () -> Unit) {
    val current by rememberUpdatedState(onReturn)
    DisposableEffect(key) {
        var backgrounded = false
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_STOP -> backgrounded = true
                Lifecycle.Event.ON_START -> if (backgrounded) {
                    backgrounded = false
                    current()
                }
                else -> {}
            }
        }
        val process = ProcessLifecycleOwner.get().lifecycle
        process.addObserver(observer)
        onDispose { process.removeObserver(observer) }
    }
}

/** One checklist row (web `TodoItem`): round check, inline markdown, "▶ n" for children (collapsed at first), "+" to add a row below. */
@Composable
private fun TodoRow(
    item: TodoSections.Item,
    depth: Int,
    addingKey: String?,
    setAdding: (String?) -> Unit,
    onToggle: (TodoSections.Item) -> Unit,
    onInsertAfter: (TodoSections.Item, String) -> Unit,
    onLink: (String) -> Unit,
) {
    val c = Loore.colors
    val checked = item.checked
    var collapsed by remember { mutableStateOf(true) }
    var addText by remember { mutableStateOf("") }
    Column(Modifier.fillMaxWidth().padding(start = (depth * 22).dp)) {
        Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (checked != null) {
                Box(
                    Modifier.size(32.dp).clickable(role = Role.Checkbox) { onToggle(item) }
                        .semantics { contentDescription = if (checked) "Mark as not done" else "Mark as done" }
                        .testTag("todo.check.${item.text}"),
                    contentAlignment = Alignment.Center,
                ) {
                    Box(
                        Modifier.size(18.dp).background(if (checked) c.accentDim else Color.Transparent, CircleShape)
                            .border(1.5.dp, if (checked) c.accentDim else c.borderHover, CircleShape),
                        contentAlignment = Alignment.Center,
                    ) { if (checked) Text("✓", style = LooreType.sans(9.6f, FontWeight.SemiBold), color = c.bgDeep) }
                }
            } else {
                Box(Modifier.size(width = 18.dp, height = 1.dp))
            }
            InlineMarkdown(
                item.text,
                style = LooreType.sans(14.7f, if (checked == null) FontWeight.Normal else FontWeight.Light).copy(
                    textDecoration = if (checked == true) TextDecoration.LineThrough else null,
                ),
                onLink = onLink,
                color = if (checked == null) c.textPrimary else c.textSecondary,
                modifier = Modifier.weight(1f).padding(top = 6.dp).alpha(if (checked == true) 0.4f else 1f),
            )
            if (item.children.isNotEmpty()) {
                Text(
                    "${if (collapsed) "▶" else "▼"} ${TodoSections.countAll(item.children)}",
                    style = LooreType.sans(11f), color = c.textMuted,
                    modifier = Modifier.clickable(role = Role.Button) { collapsed = !collapsed }
                        .semantics { contentDescription = if (collapsed) "Show ${item.children.size} sub-items" else "Hide sub-items" }
                        .padding(8.dp),
                )
            }
            if (checked != null) {
                Text(
                    "+", style = LooreType.sans(16f), color = c.textMuted.copy(alpha = 0.55f),
                    modifier = Modifier.clickable(role = Role.Button) {
                        addText = ""
                        setAdding(item.text)
                    }.semantics { contentDescription = "Add an item below" }.padding(horizontal = 8.dp, vertical = 4.dp),
                )
            }
        }
        if (addingKey == item.text) {
            LooreTextField(
                addText, { addText = it }, placeholder = "New item…",
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    val text = JsText.trim(addText)
                    if (text.isNotEmpty()) onInsertAfter(item, text)
                    addText = ""
                    setAdding(null)
                }),
                modifier = Modifier.padding(start = 44.dp, bottom = 6.dp).testTag("todo.newItem"),
            )
        }
        if (item.children.isNotEmpty() && !collapsed) {
            item.children.forEach { TodoRow(it, depth + 1, addingKey, setAdding, onToggle, onInsertAfter, onLink) }
        }
    }
}
