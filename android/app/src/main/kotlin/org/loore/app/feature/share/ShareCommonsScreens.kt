package org.loore.app.feature.share

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.DialogButtons
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.workspace.DocEditButtons
import org.loore.app.feature.workspace.DocEditor
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.feature.CommonsItem
import org.loore.core.feature.CommonsModel
import org.loore.core.feature.ShareItem
import org.loore.core.feature.ShareModel
import org.loore.core.model.QuotesNotPublic
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

private val SHARE_STYLE = MarkdownStyle(fontSize = 14.7f, weight = androidx.compose.ui.text.font.FontWeight.Light, secondary = true, lineHeight = 1.7f)

/** The page frame, with pull to refresh. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Page(tag: String, onRefresh: suspend () -> Unit, content: @Composable () -> Unit) {
    val scope = rememberCoroutineScope()
    var refreshing by remember { mutableStateOf(false) }
    PullToRefreshBox(
        isRefreshing = refreshing,
        onRefresh = {
            refreshing = true
            scope.launch {
                onRefresh()
                refreshing = false
            }
        },
        modifier = Modifier.fillMaxSize().background(Loore.colors.bgDeep),
    ) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
            Column(
                Modifier.widthIn(max = 800.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                    .padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp).testTag(tag),
            ) { content() }
        }
    }
}

@Composable
private fun QuietAction(title: String, color: Color = Loore.colors.textMuted, tag: String? = null, onClick: () -> Unit) {
    var m = Modifier.clickable(role = Role.Button, onClick = onClick).padding(vertical = 6.dp)
    if (tag != null) m = m.testTag(tag)
    Text(title, style = LooreType.sans(12.8f).copy(textDecoration = TextDecoration.Underline), color = color, modifier = m)
}

/**
 * Share (port of `ShareView`, the web's `SharePage`): drafts of writing to
 * give outward. Nothing is public until "Publish to Loore" in the inline
 * confirmation; publishing can be revoked. A published card opens its
 * public thread.
 */
@Composable
fun ShareScreen(app: AppState, openNode: (Int) -> Unit, onLink: (String) -> Unit) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val model = org.loore.app.state.rememberKept("share") { ShareModel(app.api) }
    val s by model.state.collectAsState()
    // Kept for the session (review 3, finding 1): the form's text and type and the open
    // question survive a tab switch and a rotation.
    // null: no form; NEW_ID: a new share; else the share being edited.
    var editingId by org.loore.app.state.rememberKeptState<Int?>("share/editingId") { null }
    var editContent by org.loore.app.state.rememberKeptState("share/editContent") { "" }
    var editType by org.loore.app.state.rememberKeptState("share/editType") { "other" }
    var confirmPublishId by org.loore.app.state.rememberKeptState<Int?>("share/confirmPublish") { null }
    var confirmDeleteId by org.loore.app.state.rememberKeptState<Int?>("share/confirmDelete") { null }
    var refusal by org.loore.app.state.rememberKeptState<QuotesNotPublic?>("share/refusal") { null }
    val user by app.user.collectAsState()
    val enabled = user?.let { it.approved && it.shareV1Enabled } == true
    LaunchedEffect(enabled) { if (enabled) model.fetch() }
    fun openNew() {
        editingId = NEW_ID
        editContent = ""
        editType = "other"
        confirmPublishId = null
        confirmDeleteId = null
    }
    fun openEdit(share: ShareItem) {
        editingId = share.id
        editContent = share.content
        editType = share.shareType
        confirmPublishId = null
        confirmDeleteId = null
    }
    Page("share", onRefresh = { if (enabled) model.fetch() }) {
        if (!enabled) {
            Text("Not available.", style = LooreType.body, color = c.textMuted)
            return@Page
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("Share", style = LooreType.pageTitle, color = c.textPrimary, modifier = Modifier.semantics { heading() })
            if (editingId == null) LooreButton("+", ::openNew, modifier = Modifier.testTag("share.new"))
            Spacer(Modifier.weight(1f))
            LooreButton("Commons →", { app.open(AppRoute.Commons) }, kind = ButtonKind.LINK)
        }
        Text(
            "Pieces of your writing worth giving outward — nothing is visible to anyone until you publish it, and you can take anything back.",
            style = LooreType.sans(14.4f), color = c.textSecondary, modifier = Modifier.padding(top = 8.dp),
        )
        Box(Modifier.fillMaxWidth().padding(vertical = 24.dp).heightIn(min = 1.dp, max = 1.dp).background(c.accentDim.copy(alpha = 0.3f)))
        val form: @Composable () -> Unit = {
            Column(Modifier.padding(bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                DocEditor(editContent, { editContent = it }, placeholder = "What would you like to give outward? (markdown)", tag = "share.editor", minHeight = 160)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    var typeMenu by remember { mutableStateOf(false) }
                    Box {
                        LooreButton("$editType ▾", { typeMenu = true }, modifier = Modifier.testTag("share.type"))
                        DropdownMenu(expanded = typeMenu, onDismissRequest = { typeMenu = false }) {
                            ShareModel.SHARE_TYPES.forEach { type ->
                                DropdownMenuItem(text = { Text(if (type == editType) "✓ $type" else type) }, onClick = {
                                    editType = type
                                    typeMenu = false
                                })
                            }
                        }
                    }
                    DocEditButtons(s.saving, onSave = {
                        val id = editingId
                        scope.launch {
                            if (model.save(id.takeIf { it != NEW_ID }, editContent, editType)) {
                                editingId = null
                                editContent = ""
                            }
                        }
                    }, onCancel = {
                        editingId = null
                        editContent = ""
                    }, saveDisabled = editContent.isBlank())
                }
            }
        }
        if (editingId == NEW_ID) form()
        if (!s.loading && s.shares.isEmpty() && editingId == null) {
            Column(Modifier.fillMaxWidth().padding(vertical = 40.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                Text("Shares the AI proposes in conversation land here as private drafts — or start one yourself.", style = LooreType.sans(14.4f), color = c.textMuted)
                LooreButton("+ new share", ::openNew)
            }
        }
        model.groups.forEach { (title, items) ->
            if (items.isEmpty()) return@forEach
            Text(title.uppercase(), style = LooreType.eyebrow, color = c.accent.copy(alpha = 0.7f), modifier = Modifier.padding(top = 8.dp, bottom = 12.dp))
            items.forEach { share ->
                if (editingId == share.id) {
                    form()
                    return@forEach
                }
                Column(
                    Modifier.fillMaxWidth().padding(bottom = 16.dp).alpha(if (share.status == "revoked") 0.7f else 1f)
                        .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small))
                        .then(share.threadId?.let { id -> Modifier.clickable { openNode(id) } } ?: Modifier)
                        .padding(16.dp).testTag("share.card.${share.id}"),
                ) {
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(share.shareType.uppercase(), style = LooreType.eyebrow, color = c.accent)
                        Text(share.dateLabel, style = LooreType.sans(12f), color = c.textMuted)
                    }
                    MarkdownView(share.content, SHARE_STYLE, onLink, Modifier.padding(vertical = 8.dp))
                    when {
                        confirmPublishId == share.id -> Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            val username = user?.username ?: ""
                            Text(
                                buildAnnotatedString {
                                    append("Where should this go? Publishing to Loore puts it in the Commons and on ")
                                    withLink(
                                        LinkAnnotation.Clickable("public", TextLinkStyles(SpanStyle(color = c.accent, textDecoration = TextDecoration.Underline))) {
                                            app.open(AppRoute.WebPage("/@$username"))
                                        },
                                    ) { append("your public page") }
                                    append(".")
                                },
                                style = LooreType.sans(13.6f).copy(lineHeight = 21.sp), color = c.textSecondary,
                            )
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
                                itemVerticalAlignment = Alignment.CenterVertically) {
                                LooreButton("Publish to Loore", {
                                    confirmPublishId = null
                                    scope.launch { refusal = model.publish(share.id) }
                                }, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("share.publishToLoore"))
                                listOf("Twitter / X", "Substack").forEach { channel ->
                                    Text("$channel · coming soon", style = LooreType.sans(12f), color = c.textMuted,
                                        modifier = Modifier.border(1.dp, c.border, RoundedCornerShape(LooreRadius.control)).padding(horizontal = 10.dp, vertical = 6.dp))
                                }
                                QuietAction("Cancel") { confirmPublishId = null }
                            }
                        }
                        confirmDeleteId == share.id -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            Text("Delete this share?", style = LooreType.sans(13.6f), color = c.textSecondary)
                            QuietAction("Delete", c.error, "share.confirmDelete") {
                                confirmDeleteId = null
                                scope.launch { model.delete(share.id) }
                            }
                            QuietAction("Cancel") { confirmDeleteId = null }
                        }
                        else -> Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                            if (share.status != "published") {
                                QuietAction("Edit") { openEdit(share) }
                                QuietAction("Publish", tag = "share.publish.${share.id}") {
                                    confirmDeleteId = null
                                    confirmPublishId = share.id
                                }
                            }
                            if (share.status == "published") QuietAction("Revoke") { scope.launch { model.revoke(share.id) } }
                            QuietAction("Delete") {
                                confirmPublishId = null
                                confirmDeleteId = share.id
                            }
                        }
                    }
                }
            }
        }
    }
    refusal?.let { r ->
        LooreDialog("Not public yet", { refusal = null }) {
            DialogBodyText(r.message)
            r.quoted.forEach { quoted ->
                Text(
                    quoted.rowText, style = LooreType.sans(14f), color = if (quoted.canOpen) c.accent else c.textMuted,
                    modifier = Modifier.fillMaxWidth().then(if (quoted.canOpen) Modifier.clickable {
                        refusal = null
                        openNode(quoted.id)
                    } else Modifier).padding(vertical = 6.dp),
                )
            }
            DialogButtons { LooreButton("OK", { refusal = null }, kind = ButtonKind.PRIMARY) }
        }
    }
}

private const val NEW_ID = -1

/** The public forum feed (port of `CommonsView`): public roots, newest first, no vanity metrics. */
@Composable
fun CommonsScreen(app: AppState, openNode: (Int) -> Unit, onLink: (String) -> Unit) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val model = org.loore.app.state.rememberKept("commons") { CommonsModel(app.api) }
    val s by model.state.collectAsState()
    val user by app.user.collectAsState()
    val enabled = user?.let { it.approved && it.shareV1Enabled } == true
    LaunchedEffect(enabled) { if (enabled && model.state.value.items.isEmpty()) model.fetch(1) }
    Page("commons", onRefresh = { if (enabled) model.fetch(1) }) {
        when {
            !enabled -> Text("Not available.", style = LooreType.body, color = c.textMuted)
            s.loading -> LoadingLine()
            s.error != null -> Text(s.error ?: "", style = LooreType.body, color = c.accent)
            else -> {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Commons", style = LooreType.pageTitle, color = c.textPrimary, modifier = Modifier.weight(1f).semantics { heading() })
                    LooreButton("Share →", { app.open(AppRoute.Share) }, kind = ButtonKind.LINK)
                }
                Text("What people here have chosen to make public.", style = LooreType.sans(14.4f), color = c.textSecondary,
                    modifier = Modifier.padding(top = 6.dp, bottom = 24.dp))
                if (s.items.isEmpty()) Text("Nothing public yet.", style = LooreType.body, color = c.textMuted)
                s.items.forEach { CommonsCard(it, onLink) { openNode(it.id) } }
                when {
                    s.loadingMore -> Text("Loading more...", style = LooreType.sans(13.6f), color = c.textMuted, modifier = Modifier.padding(20.dp))
                    s.hasMore -> LooreButton("Load more...", { scope.launch { model.fetch(s.page + 1) } }, kind = ButtonKind.QUIET)
                }
            }
        }
    }
}

@Composable
private fun CommonsCard(item: CommonsItem, onLink: (String) -> Unit, onOpen: () -> Unit) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxWidth().padding(bottom = 16.dp).border(1.dp, c.border, RoundedCornerShape(LooreRadius.small))
            .clickable(role = Role.Button, onClick = onOpen).padding(16.dp).testTag("commons.card.${item.id}"),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(item.username, style = LooreType.sans(13.6f), color = c.textPrimary, modifier = Modifier.weight(1f))
            Text(LooreDateFormat.date(item.createdAt), style = LooreType.sans(12f), color = c.textMuted)
        }
        MarkdownView(item.content, SHARE_STYLE, onLink, Modifier.padding(vertical = 8.dp))
        item.responsesLabel?.let { Text(it, style = LooreType.sans(12f), color = c.textMuted) }
    }
}
