package org.loore.app.feature.thread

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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.app.state.SessionModels
import org.loore.core.feature.ProposalModel
import org.loore.core.feature.ProposalParser
import org.loore.core.feature.ThreadModel
import org.loore.core.model.NodeDetail
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/**
 * The proposal card under an AI reply (port of `ProposalCard.swift`,
 * compact): Todo changes with ticks, the priority order and the note; a
 * GitHub issue; feedback; shares. One accept button each, no reject; only
 * the owner sees the buttons and ticks. Reordering the priority order and
 * the row "+" are not built yet.
 */
@Composable
fun ProposalCard(thread: ThreadModel, node: NodeDetail, app: AppState, models: SessionModels, onLink: (String) -> Unit) {
    val host = ProposalCardHost(
        canAct = thread.isOwner,
        shareOnly = !thread.isLLMNode,
        applyContentEdit = thread::applyContentEdit,
        toolMetaUpdated = { name, updates -> thread.updateToolMeta(name, updates) },
    )
    ProposalCard(node.id, node.content, node.toolCallsMeta, host, app, models, onLink)
}

/** What the card needs from the page it sits on: the thread page or the Voice screen. */
class ProposalCardHost(
    /** The owner sees the buttons and ticks. */
    val canAct: Boolean,
    /** A person's own entry: only its shares are offered. */
    val shareOnly: Boolean,
    /** A tick or an added task: shown at once, saved over the text on screen (#795). */
    val applyContentEdit: (edit: (String) -> String, failure: (String) -> String) -> Unit,
    /** An accepted proposal's status, kept with the reply. */
    val toolMetaUpdated: (String, kotlinx.serialization.json.JsonObject) -> Unit,
)

@Composable
fun ProposalCard(
    nodeId: Int,
    content: String,
    toolCallsMeta: List<org.loore.core.model.ToolCallMeta>?,
    host: ProposalCardHost,
    app: AppState,
    models: SessionModels,
    onLink: (String) -> Unit,
) {
    val c = Loore.colors
    val canAct = host.canAct
    val model = remember(nodeId) {
        ProposalModel(app, nodeId, models.scope, onApplied = { name, updates -> host.toolMetaUpdated(name, updates) }, inFlight = models.llmInFlight)
    }
    DisposableEffect(model) { onDispose { model.stop() } }
    LaunchedEffect(toolCallsMeta) { model.readMeta(toolCallsMeta) }
    val state by model.state.collectAsState()
    val shareOnly = host.shareOnly
    if (!ProposalModel.shows(content, toolCallsMeta, shareOnly)) return
    val parsed = ProposalParser.parseOrientResponse(content)
    val shares = ProposalParser.parseShareBlocks(content)
    fun has(name: String) = toolCallsMeta?.any { it.name == name } == true
    val hasTodo = parsed.completed != null || parsed.newTasks != null || parsed.priority != null
    Column(Modifier.padding(top = 8.dp).fillMaxWidth().testTag("proposal"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (!shareOnly && hasTodo) {
            val toggleable = canAct && model.toggleable
            val insert: (String, String) -> Unit = { item, newText ->
                host.applyContentEdit({ text -> org.loore.core.markdown.MarkdownEdits.insertItemAfter(text, item, newText) }) {
                    "Couldn't add task — reverted ($it)"
                }
            }
            parsed.completed?.let {
                TodoList("Completed", ProposalParser.parseTodoItems(it), true, toggleable, onToggle = { item ->
                    host.applyContentEdit({ text -> ProposalParser.moveProposalItem(text, item, "completed", "new task", prepend = true) }) {
                        "Couldn't save change — reverted ($it)"
                    }
                }, onInsertAfter = insert)
            }
            parsed.newTasks?.let {
                TodoList("New Tasks", ProposalParser.parseTodoItems(it), false, toggleable, onToggle = { item ->
                    host.applyContentEdit({ text -> ProposalParser.moveProposalItem(text, item, "new task", "completed") }) {
                        "Couldn't save change — reverted ($it)"
                    }
                }, onInsertAfter = insert)
            }
            parsed.priority?.let { priority ->
                SectionLabel("Suggested priority order")
                ProposalParser.parsePriorityItems(priority).forEachIndexed { index, item ->
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("${index + 1}", style = LooreType.sans(13f, FontWeight.Normal), color = c.accent)
                        Column {
                            Text(item.text, style = LooreType.sans(14f), color = c.textPrimary)
                            if (item.hint.isNotEmpty()) Text(item.hint, style = LooreType.sans(12.5f), color = c.textMuted)
                        }
                    }
                }
            }
            parsed.note?.takeIf { it.isNotEmpty() }?.let { Text("A note: $it", style = LooreType.sans(13.6f), color = c.textSecondary) }
        }
        if (!shareOnly && (hasTodo || has("propose_todo")) && canAct) {
            when (state.applyStatus) {
                null -> LooreButton("Apply changes to my Todo", model::applyTodo, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("proposal.applyTodo"))
                "started" -> Status("Todo update started…", c.textMuted)
                "completed" -> Status("Todo updated", c.success)
                else -> {
                    Status(state.applyError ?: "Todo update failed", c.accent)
                    if (state.canApplyAgain) LooreButton("Apply again", model::applyTodo, kind = ButtonKind.PRIMARY)
                }
            }
        }
        val issueTitle = parsed.issueTitle
        if (!shareOnly && issueTitle != null && parsed.issueDescription != null) {
            SectionLabel("GitHub Issue")
            ProposalBox {
                Text(issueTitle, style = LooreType.serif(16f, FontWeight.Normal), color = c.textPrimary)
                MarkdownView(parsed.issueDescription ?: "", MarkdownStyle.focal, onLink = onLink)
                parsed.issueCategory?.let { Text(it, style = LooreType.tag, color = c.accent) }
            }
            if (canAct) {
                when (state.issueStatus) {
                    null -> LooreButton("Create issue", model::createIssue, kind = ButtonKind.PRIMARY)
                    "started" -> Status("Creating issue…", c.textMuted)
                    "completed" -> Row {
                        Status("Issue created", c.success)
                        val url = state.issueUrl
                        if (url != null) {
                            Status(" — ", c.success)
                            Text("#${state.issueNumber ?: ""}", style = LooreType.sans(12f), color = c.accent,
                                modifier = Modifier.clickable(role = Role.Button) { app.open(AppRoute.External(url)) })
                        }
                    }
                    else -> Status(state.issueError ?: "Issue creation failed", c.accent)
                }
            }
        }
        val feedback = parsed.feedback
        if (!shareOnly && feedback != null) {
            SectionLabel("Feedback")
            ProposalBox { MarkdownView(feedback, MarkdownStyle.focal, onLink = onLink) }
            if (canAct) {
                when (state.feedbackStatus) {
                    null -> LooreButton("Send feedback", model::sendFeedback, kind = ButtonKind.PRIMARY)
                    "started" -> Status("Sending…", c.textMuted)
                    "completed" -> Status("Feedback sent — thank you", c.success)
                    else -> Status(state.feedbackError ?: "Feedback send failed", c.accent)
                }
            }
        }
        if (shares.isNotEmpty()) {
            SectionLabel(if (shares.size > 1) "Shares" else "Share")
            shares.forEachIndexed { index, share ->
                ProposalBox { MarkdownView(share.content, MarkdownStyle.focal, onLink = onLink) }
                if (canAct) {
                    when (state.shareState(index)) {
                        null -> LooreButton("Save to shares", { model.saveShare(index) }, kind = ButtonKind.PRIMARY)
                        "started" -> Status("Saving…", c.textMuted)
                        "completed" -> Text(
                            "Saved as a private draft — publish from your Share page",
                            style = LooreType.sans(11.5f, FontWeight.Normal),
                            color = c.success,
                            modifier = Modifier.clickable(role = Role.Button) { app.open(AppRoute.Share) },
                        )
                        else -> Status(state.shareErrors[index] ?: "Saving the share failed", c.accent)
                    }
                }
            }
        }
        if (!shareOnly && toolCallsMeta?.any { it.name == "update_ai_preferences" && it.status == "success" } == true) {
            Status("Preferences updated", c.success)
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(text.uppercase(), style = LooreType.eyebrow, color = Loore.colors.accent)
}

@Composable
private fun Status(text: String, color: androidx.compose.ui.graphics.Color) {
    Text(text, style = LooreType.sans(12f, FontWeight.Normal), color = color)
}

@Composable
private fun ProposalBox(content: @Composable () -> Unit) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxWidth().background(c.bgSurface, RoundedCornerShape(LooreRadius.small))
            .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) { content() }
}

/**
 * Completed or New Tasks: a tick moves an item between them; the row's "+"
 * adds an item below it (owner, before the changes are applied).
 */
@Composable
private fun TodoList(
    title: String,
    items: List<String>,
    completed: Boolean,
    toggleable: Boolean,
    onToggle: (String) -> Unit,
    onInsertAfter: (String, String) -> Unit,
) {
    val c = Loore.colors
    var addingKey by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf<String?>(null) }
    var addText by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf("") }
    SectionLabel(title)
    items.forEach { item ->
        Row(verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier.weight(1f)
                    .then(if (toggleable) Modifier.clickable(role = Role.Checkbox) { onToggle(item) } else Modifier)
                    .semantics { stateDescription = if (completed) "Done" else "Not done" }
                    .padding(vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Box(
                    Modifier.size(16.dp).background(if (completed) c.accent else c.bgCard, RoundedCornerShape(3.dp))
                        .border(1.dp, if (completed) c.accent else c.border, RoundedCornerShape(3.dp)),
                    contentAlignment = Alignment.Center,
                ) { if (completed) Text("✓", style = LooreType.sans(9f, FontWeight.Bold), color = c.bgDeep) }
                Text(item, style = LooreType.sans(14f), color = if (completed) c.textMuted else c.textPrimary)
            }
            if (toggleable) {
                Text(
                    "+", style = LooreType.sans(17f), color = c.accent.copy(alpha = 0.7f),
                    modifier = Modifier.clickable(role = Role.Button) {
                        addText = ""
                        addingKey = item
                    }.semantics { contentDescription = "Add an item below" }
                        .padding(horizontal = 8.dp, vertical = 4.dp),
                )
            }
        }
        if (addingKey == item) {
            org.loore.app.designsystem.LooreTextField(
                addText, { addText = it }, placeholder = "New item…",
                keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Done),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = {
                    val text = org.loore.core.text.JsText.trim(addText)
                    if (text.isNotEmpty()) onInsertAfter(item, text)
                    addingKey = null
                    addText = ""
                }),
                modifier = Modifier.padding(start = 26.dp, bottom = 4.dp).testTag("proposal.newItem"),
            )
        }
    }
}
