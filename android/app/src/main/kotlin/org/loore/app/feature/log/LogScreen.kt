package org.loore.app.feature.log

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.isCtrlPressed
import androidx.compose.ui.input.key.isMetaPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import kotlinx.coroutines.launch
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.HeaderPlus
import org.loore.app.feature.write.WriteNewEntrySheet
import org.loore.app.state.SessionModels
import org.loore.core.feature.DeleteWords
import org.loore.core.feature.LogModel
import org.loore.core.feature.WriteNewEntry
import org.loore.core.state.AppState

/**
 * The Log (`LogView.swift`; web `Log.js`): the person's threads, newest
 * first, paged as the last card appears, pull to refresh. A card opens the
 * thread's newest node. The header names the Log and References side by
 * side ([RecordsHeader]) and holds Search and the plus that opens Write New
 * Entry ([WriteNewEntry]).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LogScreen(app: AppState, model: LogModel, models: SessionModels, onOpenNode: (Int) -> Unit) {
    val state by model.state.collectAsState()
    val c = Loore.colors
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var searching by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf(false) }
    // The plus (Peter, 2026-12-11): Write New Entry for everyone, the full form with craft mode on.
    var writing by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf(false) }
    val user by app.user.collectAsState()
    val craftMode = user != null && app.capabilities.craftMode
    // Kept for the session: an open dialog and the search survive a rotation (review 3, finding 1).
    var renameTarget by org.loore.app.state.rememberKeptState<org.loore.core.model.LogCard?>("log/rename") { null }
    var deleteTarget by org.loore.app.state.rememberKeptState<org.loore.core.model.LogCard?>("log/delete") { null }
    LaunchedEffect(Unit) { model.appear() }

    if (searching) {
        val search = org.loore.app.state.rememberKept("log/search") { s -> org.loore.core.feature.SearchModel(app, s, external = false) }
        org.loore.app.feature.search.SearchSheet(app, search, onOpenNode) { searching = false }
    }
    if (writing) WriteNewEntrySheet(app, models, craftMode = craftMode) { writing = false }
    renameTarget?.let { card ->
        RenameThreadDialog(card.threadName ?: "", BubblePreviewTitle(card)) { name ->
            if (name == null) {
                renameTarget = null
            } else {
                scope.launch {
                    val error = model.renameThread(card.threadRootId, name)
                    if (error != null) app.toasts.show(error, 4.0) else renameTarget = null
                }
            }
        }
    }
    deleteTarget?.let { card ->
        val isThread = card.canRename
        val title = if (isThread) DeleteWords.THREAD_TITLE else DeleteWords.title(isReply = true)
        org.loore.app.designsystem.LooreDialog(title, { deleteTarget = null }) {
            org.loore.app.designsystem.DialogBodyText(
                if (isThread) DeleteWords.threadBody(DeleteWords.othersReadThread(card, state.cards)) else DeleteWords.PINNED_BODY,
            )
            org.loore.app.designsystem.ChoiceButton(if (isThread) "Delete thread" else "Delete", accent = true) {
                deleteTarget = null
                scope.launch { app.toasts.show(model.deleteThread(card.threadRootId, isThread), 4.0) }
            }
            org.loore.app.designsystem.ChoiceButton("Cancel") { deleteTarget = null }
        }
    }

    PullToRefreshBox(
        isRefreshing = state.refreshing,
        onRefresh = { model.refresh(pulled = true) },
        modifier = Modifier.fillMaxSize().background(c.bgDeep).testTag("log")
            .onPreviewKeyEvent { event ->
                // ⌘K / ctrl+K with a hardware keyboard opens Search.
                val open = event.type == androidx.compose.ui.input.key.KeyEventType.KeyDown &&
                    event.key == androidx.compose.ui.input.key.Key.K && (event.isCtrlPressed || event.isMetaPressed)
                if (open) searching = true
                open
            },
    ) {
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            item(key = "header") {
                // "Log | References" (web `RecordsHeader`), in every state of the page.
                RecordsHeader(app, Records.LOG, Modifier.widthIn(max = 720.dp).fillMaxWidth().padding(bottom = 24.dp), trailing = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            "⌕",
                            style = LooreType.sans(22f),
                            color = c.textMuted,
                            modifier = Modifier.clickable(role = Role.Button) { searching = true }.padding(8.dp)
                                .semantics { contentDescription = "Search" }.testTag("log.search"),
                        )
                        HeaderPlus(WriteNewEntry.ACTION_LABEL, "log.write") { writing = true }
                    }
                })
            }
            when {
                state.loading -> item(key = "loading") { LoadingLine("Loading log...") }
                state.error != null -> item(key = "error") {
                    Text(state.error ?: "", style = LooreType.body, color = c.accent, modifier = Modifier.widthIn(max = 720.dp).fillMaxWidth())
                }
                state.cards.isEmpty() -> item(key = "empty") {
                    Text(
                        "Your private entries will appear here as you share thoughts with Loore.",
                        style = LooreType.sans(15.2f).copy(lineHeight = 25.sp),
                        color = c.textMuted,
                        modifier = Modifier.widthIn(max = 720.dp).fillMaxWidth(),
                    )
                }
                else -> {
                    items(state.cards, key = { it.id }) { card ->
                        Box(Modifier.widthIn(max = 720.dp).fillMaxWidth()) {
                            BubbleCard(
                                BubbleData.of(card),
                                onOpen = { onOpenNode(card.newestNodeId ?: card.id) },
                                actions = buildList {
                                    if (card.canRename) add(BubbleAction("Rename thread") { renameTarget = card })
                                    add(BubbleAction(if (card.canRename) "Delete thread" else "Delete reply", destructive = true) {
                                        deleteTarget = card
                                    })
                                },
                                severalGleanSources = app.capabilities.choosesGleanSource,
                            )
                        }
                        LaunchedEffect(card.id) { model.cardAppeared(card.id) }
                    }
                    item(key = "footer") { Footer(state, model) }
                }
            }
        }
    }
}

/** The card's own title, the rename field's placeholder (`RenameThreadDialog`'s fallback). */
private fun BubblePreviewTitle(card: org.loore.core.model.LogCard): String =
    org.loore.core.text.BubblePreview.cardHeading(org.loore.core.text.BubblePreview.display(card.preview, null).heading)

/** "Rename thread" (`RenameThreadDialog`): 120 characters; empty shows the entry's own title. [onDone] null = Cancel. */
@Composable
private fun RenameThreadDialog(current: String, fallbackTitle: String, onDone: (String?) -> Unit) {
    var value by androidx.compose.runtime.saveable.rememberSaveable(current) { androidx.compose.runtime.mutableStateOf(current) }
    org.loore.app.designsystem.LooreDialog("Rename thread", { onDone(null) }) {
        org.loore.app.designsystem.LooreTextField(
            value = value,
            onValueChange = { value = org.loore.core.text.JsText.prefix(it, LogModel.MAX_THREAD_NAME) },
            placeholder = fallbackTitle.ifEmpty { "Thread name" },
            modifier = Modifier.testTag("log.renameField"),
        )
        Text(
            "Shown on this thread's Log card. Leave it empty to show the entry's own title.",
            style = LooreType.sans(12.5f), color = Loore.colors.textMuted,
        )
        org.loore.app.designsystem.DialogButtons {
            org.loore.app.designsystem.LooreButton("Cancel", { onDone(null) })
            org.loore.app.designsystem.LooreButton("Save", { onDone(value.trim()) }, kind = org.loore.app.designsystem.ButtonKind.PRIMARY)
        }
    }
}

@Composable
private fun Footer(state: LogModel.State, model: LogModel) {
    val c = Loore.colors
    val m = Modifier.fillMaxWidth().padding(20.dp)
    when {
        state.loadingMore -> Text("Loading more...", style = LooreType.body, color = c.textMuted, textAlign = TextAlign.Center, modifier = m)
        state.loadMoreError -> Row(m, horizontalArrangement = Arrangement.Center) {
            Text("Couldn't load more entries. ", style = LooreType.body, color = c.textMuted)
            Text("Retry", style = LooreType.body, color = c.accent, modifier = Modifier.clickable(role = Role.Button) { model.loadMore() })
        }
        state.hasMore -> Text(
            "Load more...",
            style = LooreType.body,
            color = c.textMuted,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().clickable(role = Role.Button) { model.loadMore() }.padding(20.dp),
        )
    }
}
