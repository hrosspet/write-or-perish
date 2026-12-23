package org.loore.app.feature.workspace

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.feature.PromptDetailModel
import org.loore.core.feature.PromptSummary
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/** The page frame of Prompts: the web's gutters and reading width. */
@Composable
private fun PromptPage(tag: String, content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize().background(Loore.colors.bgDeep), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier.widthIn(max = 800.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                .padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp).testTag(tag),
        ) { content() }
    }
}

/** The person's copies of the system prompts (port of `PromptsView`; craft mode). */
@Composable
fun PromptsScreen(app: AppState) {
    val c = Loore.colors
    var prompts by remember { mutableStateOf<List<PromptSummary>>(emptyList()) }
    var loading by remember { mutableStateOf(true) }
    LaunchedEffect(app) {
        try {
            prompts = app.api.get(ApiPath.PROMPTS, read = PromptSummary::list)
        } catch (e: ApiError) {
            // The list stays empty.
        }
        loading = false
    }
    PromptPage("prompts") {
        if (loading) {
            Text("Loading...", style = LooreType.body, color = c.textMuted)
            return@PromptPage
        }
        DocTitleRow("Prompts")
        DocMetaLine("System prompts that power Loore's AI features")
        DocDivider()
        prompts.forEach { prompt ->
            Column(
                Modifier.fillMaxWidth().clickable(role = Role.Button) { app.open(AppRoute.Prompt(prompt.promptKey)) }
                    .padding(vertical = 12.dp).testTag("prompts.${prompt.promptKey}"),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(prompt.title, style = LooreType.sans(15f), color = c.textPrimary)
                        if (prompt.defaultUpdated) Box(Modifier.size(6.dp).background(c.accent, CircleShape))
                    }
                    Text(
                        "v${prompt.versionNumber} · ${PromptDetailModel.label(prompt.generatedBy)} · ${LooreDateFormat.date(prompt.createdAt, fallback = "default")}",
                        style = LooreType.sans(12f), color = c.textMuted,
                    )
                }
                Text(prompt.preview, style = LooreType.sans(13f), color = c.textSecondary, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            Box(Modifier.fillMaxWidth().heightIn(min = 1.dp, max = 1.dp).background(c.border))
        }
    }
}

/** One prompt: view, edit, the "default updated" banner and the history with the file default as v0 (port of `PromptDetailView`). */
@Composable
fun PromptDetailScreen(app: AppState, key: String, onLink: (String) -> Unit) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    // Kept for the session: an edit survives a tab switch and a rotation.
    val model = org.loore.app.state.rememberKept("prompt/$key") { PromptDetailModel(app, key) }
    val s by model.state.collectAsState()
    var showHistory by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(model) { model.load() }
    PromptPage("prompt") {
        val prompt = s.prompt
        when {
            s.loading -> Text("Loading...", style = LooreType.body, color = c.textMuted)
            prompt == null -> Text("Prompt not found.", style = LooreType.body, color = c.textMuted)
            else -> {
                LooreButton("← All prompts", {
                    if (app.router.previousRoute == AppRoute.Prompts) app.router.pop() else app.open(AppRoute.Prompts)
                }, kind = ButtonKind.LINK)
                DocTitleRow(prompt.title) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        VersionChip("v${prompt.versionNumber} · ${LooreDateFormat.date(prompt.createdAt, fallback = "default")}", tag = "prompt.version") {
                            if (s.editing) scope.launch { model.save() } else model.startEditing()
                        }
                        HistoryLink { showHistory = true }
                    }
                }
                DocMetaLine(
                    PromptDetailModel.label(prompt.generatedBy) +
                        (if (prompt.createdAt != null) " · ${LooreDateFormat.date(prompt.createdAt, fallback = "default")}" else ""),
                )
                DocDivider()
                if (prompt.defaultUpdated) {
                    Column(
                        Modifier.fillMaxWidth().padding(bottom = 16.dp)
                            .border(1.dp, c.accent.copy(alpha = 0.4f), RoundedCornerShape(LooreRadius.small)).padding(14.dp)
                            .testTag("prompt.defaultBanner"),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text("The default prompt has been updated.", style = LooreType.sans(13.6f), color = c.textPrimary)
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            BannerButton("View new default", c.accent) { scope.launch { model.viewNewDefault() } }
                            BannerButton("Accept new default", c.accent) { scope.launch { model.acceptNewDefault() } }
                            BannerButton("Dismiss", c.textMuted, enabled = !s.dismissing) { scope.launch { model.dismissDefault() } }
                        }
                        s.newDefaultContent?.let {
                            SelectionContainer {
                                Text(it, style = LooreType.sans(12.8f).copy(fontFamily = FontFamily.Monospace), color = c.textSecondary,
                                    modifier = Modifier.heightIn(max = 320.dp).verticalScroll(rememberScrollState()))
                            }
                        }
                    }
                }
                if (s.editing) {
                    DocEditor(s.content, model::setContent, placeholder = "", tag = "prompt.editor", minHeight = 500)
                    DocEditButtons(s.saving, onSave = { scope.launch { model.save() } }, onCancel = model::cancel)
                } else {
                    MarkdownView(prompt.content, PROMPT_STYLE, onLink)
                }
            }
        }
    }
    val prompt = s.prompt
    if (showHistory && prompt != null) {
        val source = remember(key, prompt.editable) { model.historySource(prompt.title, prompt.editable) }
        VersionHistorySheet(app, source, onClose = { showHistory = false })
    }
}

/** Prompt text (sans .85rem, secondary). */
private val PROMPT_STYLE = MarkdownStyle(fontSize = 13.6f, weight = androidx.compose.ui.text.font.FontWeight.Light, secondary = true, lineHeight = 1.6f)

@Composable
private fun BannerButton(title: String, color: Color, enabled: Boolean = true, onClick: () -> Unit) {
    Text(
        title, style = LooreType.sans(12.8f).copy(textDecoration = TextDecoration.Underline), color = color,
        modifier = Modifier.clickable(enabled = enabled, role = Role.Button, onClick = onClick).padding(vertical = 6.dp),
    )
}
