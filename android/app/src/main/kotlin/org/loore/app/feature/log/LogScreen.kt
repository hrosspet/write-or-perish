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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.PageHeader
import org.loore.core.feature.LogModel
import org.loore.core.state.AppState

/**
 * The Log (`LogView.swift`; web `Log.js`): the person's threads, newest
 * first, paged as the last card appears, pull to refresh. A card opens the
 * thread's newest node.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LogScreen(app: AppState, model: LogModel, onOpenNode: (Int) -> Unit) {
    val state by model.state.collectAsState()
    val c = Loore.colors
    LaunchedEffect(Unit) { model.appear() }

    PullToRefreshBox(
        isRefreshing = state.refreshing,
        onRefresh = { model.refresh(pulled = true) },
        modifier = Modifier.fillMaxSize().background(c.bgDeep).testTag("log"),
    ) {
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            item(key = "header") {
                PageHeader("Log", Modifier.widthIn(max = 720.dp).fillMaxWidth().padding(bottom = 24.dp))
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
