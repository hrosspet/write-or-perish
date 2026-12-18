package org.loore.app.feature.search

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.SearchAccess
import org.loore.core.feature.SearchModel
import org.loore.core.feature.SearchResult
import org.loore.core.feature.SearchSnippet
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset

/**
 * Search (port of `SearchView.swift`, the web's `SearchModal`), a sheet from
 * the Log's magnifier: the words, the admins' Semantic / Keyword switch, a
 * date range; results open their thread or reference. An account whose AI
 * usage is None gets "Search needs AI" instead (#684).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SearchSheet(app: AppState, model: SearchModel, onOpenNode: (Int) -> Unit, onClose: () -> Unit) {
    val c = Loore.colors
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheetState, containerColor = c.bgCard) {
        Column(
            Modifier.fillMaxWidth().navigationBarsPadding().imePadding().padding(start = 20.dp, end = 20.dp, bottom = 24.dp)
                .testTag("search"),
        ) {
            val user by app.user.collectAsState()
            val access = model.access
            val state by model.state.collectAsState()
            when {
                access == SearchAccess.NeedsAI || state.refused -> Notice(SearchAccess.TITLE, SearchAccess.BODY, "search.needsAI") {
                    if (user?.isAdmin != true) {
                        LooreButton("Account settings", {
                            onClose()
                            app.open(AppRoute.Account("ai-usage"))
                        }, kind = ButtonKind.PRIMARY)
                    }
                }
                access is SearchAccess.OneProvider ->
                    Notice(SearchAccess.ONE_PROVIDER_TITLE, SearchAccess.oneProviderBody(access.provider), "search.oneProvider") {}
                else -> SearchBody(model, state) { result ->
                    onClose()
                    if (result.isReference) app.open(AppRoute.Reference(result.rawId)) else onOpenNode(result.rawId)
                }
            }
        }
    }
}

@Composable
private fun Notice(title: String, body: String, tag: String, actions: @Composable () -> Unit) {
    val c = Loore.colors
    Column(Modifier.fillMaxWidth().padding(vertical = 12.dp).testTag(tag), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(title, style = LooreType.dialogTitle, color = c.textPrimary)
        Text(body, style = LooreType.sans(14.4f), color = c.textSecondary)
        actions()
    }
}

@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun SearchBody(model: SearchModel, state: SearchModel.State, open: (SearchResult) -> Unit) {
    val c = Loore.colors
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    var picking by remember { mutableStateOf<String?>(null) }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("⌕", style = LooreType.sans(18f), color = c.textMuted)
        val placeholder = if (model.external) "Search your references..." else "Search your entries..."
        BasicTextField(
            value = state.query,
            onValueChange = model::setQuery,
            singleLine = true,
            textStyle = LooreType.sans(16f).copy(color = c.textPrimary),
            cursorBrush = SolidColor(c.accent),
            modifier = Modifier.weight(1f).focusRequester(focus).semantics { contentDescription = placeholder }.testTag("search.field"),
            decorationBox = { inner ->
                Box(Modifier.padding(vertical = 10.dp)) {
                    if (state.query.isEmpty()) Text(placeholder, style = LooreType.sans(16f), color = c.textMuted)
                    inner()
                }
            },
        )
        if (model.showsKindSwitch) Chip(if (model.semantic) "Semantic" else "Keyword", model.semantic, model::toggleKind)
        Chip("Dates", state.showDates, model::toggleDates)
    }
    if (state.showDates) {
        Row(Modifier.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("From", style = LooreType.sans(13.6f), color = c.textMuted)
            DateChip(state.from, "From date") { picking = "from" }
            Text("to", style = LooreType.sans(13.6f), color = c.textMuted)
            DateChip(state.to, "To date") { picking = "to" }
            if (state.from != null || state.to != null) LooreButton("Clear", { model.setDates(null, null) }, kind = ButtonKind.QUIET)
        }
    }
    picking?.let { which ->
        val initial = (if (which == "from") state.from else state.to)?.atStartOfDay(ZoneOffset.UTC)?.toInstant()?.toEpochMilli()
        val picker = rememberDatePickerState(initialSelectedDateMillis = initial ?: Instant.now().toEpochMilli())
        DatePickerDialog(
            onDismissRequest = { picking = null },
            confirmButton = {
                TextButton(onClick = {
                    val day = picker.selectedDateMillis?.let { Instant.ofEpochMilli(it).atZone(ZoneOffset.UTC).toLocalDate() }
                    if (which == "from") model.setDates(day, state.to) else model.setDates(state.from, day)
                    picking = null
                }) { Text("OK") }
            },
            dismissButton = { TextButton(onClick = { picking = null }) { Text("Cancel") } },
        ) { DatePicker(picker) }
    }
    LazyColumn(Modifier.fillMaxWidth().heightIn(min = 200.dp, max = 640.dp).padding(top = 8.dp)) {
        when {
            state.loading -> item { Message("Searching...") }
            state.hasSearched && state.results.isEmpty() -> item { Message("No results found") }
            !state.hasSearched -> item { Message(if (model.external) "Type to search your references" else "Type to search your entries") }
            else -> {
                items(state.results, key = { it.id }) { result -> ResultRow(result, model.semantic) { open(result) } }
                if (!model.semantic && state.results.size < state.total) {
                    item {
                        LooreButton(
                            if (state.loadingMore) "Loading..." else "Show more (${state.results.size} of ${state.total})",
                            model::loadMore, enabled = !state.loadingMore, modifier = Modifier.padding(vertical = 12.dp),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun Chip(title: String, on: Boolean, onClick: () -> Unit) {
    val c = Loore.colors
    Text(
        title,
        style = LooreType.sans(12.5f, FontWeight.Normal),
        color = if (on) c.accent else c.textMuted,
        modifier = Modifier
            .border(1.dp, if (on) c.accent else c.border, RoundedCornerShape(LooreRadius.control))
            .clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 6.dp),
    )
}

@Composable
private fun DateChip(date: LocalDate?, label: String, onClick: () -> Unit) {
    val c = Loore.colors
    Text(
        date?.toString() ?: "yyyy-mm-dd",
        style = LooreType.sans(13.6f),
        color = if (date == null) c.textMuted else c.textPrimary,
        modifier = Modifier
            .background(c.bgInput, RoundedCornerShape(4.dp))
            .border(1.dp, c.border, RoundedCornerShape(4.dp))
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label }
            .padding(horizontal = 8.dp, vertical = 4.dp),
    )
}

@Composable
private fun Message(text: String) {
    Text(text, style = LooreType.body, color = Loore.colors.textMuted, modifier = Modifier.fillMaxWidth().padding(20.dp))
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ResultRow(r: SearchResult, semantic: Boolean, onOpen: () -> Unit) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onOpen).padding(vertical = 10.dp).testTag("search.result"),
    ) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val meta = LooreType.meta
            Text((if (r.isReference) r.sourceLabel else r.nodeType ?: "").uppercase(), style = LooreType.tag, color = c.accent)
            if (r.isReference) r.authorLabel?.let { Text(it, style = meta, color = c.textMuted) }
            r.createdAt?.let { Text(LooreDateFormat.date(it), style = meta, color = c.textMuted) }
            if (r.childCount > 0) Text("${r.childCount} ${if (r.childCount == 1) "reply" else "replies"}", style = meta, color = c.textMuted)
            if (semantic) r.score?.let { Text("${Math.round(it * 100)}%", style = meta, color = c.textMuted) }
        }
        if (r.isReference && !r.title.isNullOrEmpty()) {
            Text(r.title ?: "", style = LooreType.sans(15f, FontWeight.Normal), color = c.textPrimary, modifier = Modifier.padding(top = 4.dp))
        }
        val runs = SearchSnippet.runs(r.snippet ?: r.preview ?: "")
        Text(
            buildAnnotatedString {
                runs.forEach { run ->
                    if (run.marked) {
                        withStyle(SpanStyle(color = c.accent, background = c.accentSubtle)) { append(run.text) }
                    } else {
                        append(run.text)
                    }
                }
            },
            style = LooreType.sans(14.4f),
            color = c.textSecondary,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 4.dp),
        )
    }
}
