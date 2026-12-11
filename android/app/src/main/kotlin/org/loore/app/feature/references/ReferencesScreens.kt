package org.loore.app.feature.references

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.ErrorLine
import org.loore.app.designsystem.HeaderPlus
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.PageHeader
import org.loore.app.feature.log.BubbleAction
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.state.rememberKept
import org.loore.core.feature.ExternalItem
import org.loore.core.feature.ReferenceModel
import org.loore.core.feature.ReferencesModel
import org.loore.core.feature.SaveFollowUp
import org.loore.core.feature.SaveLinkCopy
import org.loore.core.feature.SaveReferenceModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/**
 * References (port of `ReferencesView.swift`): saved references as cards,
 * paged; a card opens its page. The header's plus opens "Save a reference"
 * (Peter, 2026-12-11), as on the web and the iPhone; a save puts its card on
 * top, or scrolls to or opens one saved before. The list and the sheet are
 * kept for the sign-in session, so a rotation keeps a typed link and a save
 * answers into the same list.
 */
@Composable
fun ReferencesScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val model = rememberKept("references/list") { s -> ReferencesModel(app, s) }
    val workRoot = remember(context) { org.loore.app.feature.importdata.importWorkRoot(context) }
    val save = rememberKept("references/save") { s -> SaveReferenceModel(app, s, model, workRoot) }
    val state by model.state.collectAsState()
    val saving by save.state.collectAsState()
    val list = rememberLazyListState()
    var deleteTarget by remember { mutableStateOf<ExternalItem?>(null) }
    LaunchedEffect(model) { model.fetch(1) }
    // After a save: the new card on top, a card saved before scrolled to, or its page opened.
    LaunchedEffect(saving.followUp) {
        when (val f = saving.followUp) {
            is SaveFollowUp.Reveal -> list.animateScrollToItem(0)
            is SaveFollowUp.ScrollTo -> {
                val index = model.state.value.items.indexOfFirst { it.id == f.id }
                if (index >= 0) list.animateScrollToItem(index + 1)
            }
            is SaveFollowUp.Open -> app.open(AppRoute.Reference(f.id))
            null -> return@LaunchedEffect
        }
        save.followUpTaken()
    }
    if (saving.sheet != null) {
        SaveReferenceSheet(save, onImportPage = {
            save.close()
            app.open(AppRoute.ImportData())
        })
    }
    deleteTarget?.let { target ->
        LooreDialog(ReferencesModel.DELETE_TITLE, { deleteTarget = null }) {
            DialogBodyText(ReferencesModel.DELETE_BODY)
            ChoiceButton("Delete", accent = true) {
                deleteTarget = null
                scope.launch { app.toasts.show(model.delete(target), 3.0) }
            }
            ChoiceButton("Cancel") { deleteTarget = null }
        }
    }
    LazyColumn(
        Modifier.fillMaxSize().background(c.bgDeep).testTag("references"),
        state = list,
        contentPadding = PaddingValues(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        item(key = "header") {
            PageHeader("References", Modifier.widthIn(max = 720.dp).fillMaxWidth().padding(bottom = 16.dp), trailing = {
                // The same plus as the Log's, in the same place; it works in every state of the list.
                HeaderPlus(SaveLinkCopy.TITLE, "references.add") { save.open() }
            })
        }
        when {
            state.loading -> item { LoadingLine("Loading references...") }
            state.error != null -> item { Text(state.error ?: "", style = LooreType.body, color = c.accent) }
            state.items.isEmpty() -> item {
                EmptyReferences(
                    onSave = { save.open() },
                    onImportPage = { app.open(AppRoute.ImportData()) },
                    modifier = Modifier.widthIn(max = 720.dp).fillMaxWidth(),
                )
            }
            else -> {
                items(state.items, key = { it.id }) { item ->
                    Box(Modifier.widthIn(max = 720.dp).fillMaxWidth()) {
                        BubbleCard(
                            BubbleData(id = item.id, content = item.title?.let { "$it\n${item.preview}" } ?: item.preview,
                                username = item.authorName ?: item.authorHandle ?: "", createdAt = item.postedAt ?: item.fetchedAt),
                            onOpen = { app.open(AppRoute.Reference(item.id)) },
                            actions = buildList {
                                item.url?.let { url -> add(BubbleAction("Open source") { app.open(AppRoute.External(url)) }) }
                                add(BubbleAction("Delete", destructive = true) { deleteTarget = item })
                            },
                        )
                    }
                    LaunchedEffect(item.id) { if (item.id == state.items.lastOrNull()?.id) model.loadMore() }
                }
                if (state.loadingMore) item { Text("Loading more...", style = LooreType.body, color = c.textMuted) }
            }
        }
    }
}

/** A reference's page (port of `ReferenceDetailView`): the stored text, the link out, ⊕/⊖ and the read toggle. */
@Composable
fun ReferenceScreen(app: AppState, id: Int, fromNode: Int?) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val model = remember(id) { ReferenceModel(app, id, fromNode, scope) }
    val state by model.state.collectAsState()
    LaunchedEffect(model) { model.load() }
    Box(Modifier.fillMaxSize().background(c.bgDeep).testTag("reference")) {
        val item = state.item
        when {
            state.error != null -> ErrorLine(state.error ?: "")
            item == null -> LoadingLine("Loading reference...")
            else -> Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(LooreSpacing.gutter),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(item.sourceLabel.uppercase(), style = LooreType.eyebrow, color = c.accent)
                val byline = listOfNotNull(item.authorName, item.authorHandle?.let { if (item.isTweet) "@$it" else it }).joinToString(" ")
                androidx.compose.foundation.layout.Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    if (byline.isNotEmpty()) {
                        Text(byline, style = LooreType.sans(13.6f), color = c.textMuted, modifier = Modifier.weight(1f))
                    } else {
                        androidx.compose.foundation.layout.Spacer(Modifier.weight(1f))
                    }
                    // Listen (§3.20): the title as a heading, then the text, as the iPhone reads it.
                    val spoken = item.title?.takeIf { it.isNotEmpty() }?.let { "# $it\n${item.content ?: ""}" } ?: (item.content ?: "")
                    org.loore.app.feature.listen.SpeakerButton(
                        org.loore.core.audio.ListenTarget.Item(item.id), spoken, voiceMode = app.user.collectAsState().value?.voiceModeEnabled == true,
                    )
                }
                item.title?.takeIf { it.isNotEmpty() }?.let { Text(it, style = LooreType.serif(24f, FontWeight.Normal), color = c.textPrimary) }
                Text(item.content ?: item.preview, style = LooreType.serif(18f), color = c.textPrimary)
                item.url?.let { url ->
                    Text(
                        if (item.isTweet) "Twitter ↗" else "Open original ↗",
                        style = LooreType.sans(14f), color = c.accent,
                        modifier = Modifier.clickable(role = Role.Button) { app.open(AppRoute.External(url)) },
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    LooreButton("⊕", { model.setFeedback("good") }, kind = if (item.feedback == "good") ButtonKind.PRIMARY else ButtonKind.OUTLINE)
                    LooreButton("⊖", { model.setFeedback("bad") }, kind = if (item.feedback == "bad") ButtonKind.PRIMARY else ButtonKind.OUTLINE)
                    LooreButton(if (item.readAt != null) "Mark as unread" else "Mark as read", model::toggleRead, enabled = !state.busy)
                }
                Text(item.surfacedLine { LooreDateFormat.date(it) }, style = LooreType.meta, color = c.textMuted)
            }
        }
    }
}
