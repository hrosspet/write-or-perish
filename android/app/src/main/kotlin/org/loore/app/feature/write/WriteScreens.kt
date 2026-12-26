package org.loore.app.feature.write

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.readableWidth
import org.loore.app.state.SessionModels
import org.loore.core.feature.NodeFormConfig
import org.loore.core.feature.NodeFormResult
import org.loore.core.feature.TextMode
import org.loore.core.feature.WriteNewEntry
import org.loore.core.model.GleanSources
import org.loore.core.state.AppState

/**
 * Text mode (port of `TextModeView.swift`, §3.14): "What's on your mind?"
 * (from the Glean card, Glean's own question and its line) above the writing
 * form, typed or dictated; the entry opens with its reply pending.
 */
@Composable
fun TextModeScreen(app: AppState, models: SessionModels, glean: Boolean) {
    val c = Loore.colors
    var token by rememberSaveable { mutableIntStateOf(0) }
    val craft = app.capabilities.craftMode
    val key = "${SessionModels.TEXT_MODE_FORM}$token/$craft/$glean"
    val pinHost = remember { PinnedFormActions() }
    // The scrolling part ends at the keyboard; while the text has focus, the row with Send is pinned
    // under it, above the keyboard (PinnedFormActions).
    PinnedFormActionsHost(
        pinHost, Modifier.fillMaxSize().background(c.bgDeep), background = c.bgDeep,
        rowPadding = PaddingValues(horizontal = LooreSpacing.gutter), rowMaxWidth = 1170.dp, centered = true,
    ) {
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Column(
                Modifier.readableWidth(1170.dp)
                    .padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 60.dp, bottom = 40.dp)
                    .testTag("textMode"),
            ) {
            val fromGleanCard = glean && app.capabilities.gleanEnabled
            Text(
                if (fromGleanCard) GleanSources.QUESTION else TextMode.TITLE,
                style = LooreType.serif(25.6f), color = c.textPrimary, textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(bottom = if (fromGleanCard) 12.dp else 32.dp).semantics { heading() },
            )
            if (fromGleanCard) {
                GleanLine(
                    GleanSources.line(app.capabilities.gleanSource),
                    Modifier.align(Alignment.CenterHorizontally).padding(bottom = 32.dp),
                )
            }
                NodeForm(key, TextMode.config(craft, glean, app), app, models, onSuccess = { result ->
                    models.dropForm(key)
                    token += 1
                    TextMode.destination(result)?.let { models.openThread(it.id, it.awaitLLM) }
                })
            }
        }
    }
}

/** The small, quiet line under Glean's question, on Text and Voice: what a glean looks through and when to press Glean. */
@Composable
fun GleanLine(text: String, modifier: Modifier = Modifier) {
    Text(
        text, style = LooreType.sans(13.6f, FontWeight.Light), color = Loore.colors.textMuted, textAlign = TextAlign.Center,
        modifier = modifier.widthIn(max = 340.dp).testTag("glean.line"),
    )
}

/**
 * A writing form in a sheet (web `NodeFormModal`): serif title, Close, swipe
 * down to dismiss. Unsaved text survives in the server draft.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NodeFormSheet(
    title: String,
    key: String,
    config: NodeFormConfig,
    app: AppState,
    models: SessionModels,
    onSuccess: (NodeFormResult) -> Unit,
    onClose: () -> Unit,
    /** The entry is saved, and the sheet stays open with what was changed since (#1014). */
    onSavedMeanwhile: (NodeFormResult) -> Unit = {},
) {
    val c = Loore.colors
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val sheetConfig = config.copy(leaveForNode = {
        models.dropForm(key)
        onClose()
    })
    ModalBottomSheet(
        onDismissRequest = {
            models.dropForm(key)
            onClose()
        },
        sheetState = sheetState,
        containerColor = c.bgCard,
    ) {
        val pinHost = remember { PinnedFormActions() }
        // The sheet's scrolling part ends at the keyboard; while the text has focus, the row with Send is
        // pinned under it, above the keyboard (PinnedFormActions).
        PinnedFormActionsHost(
            pinHost, Modifier.fillMaxWidth().navigationBarsPadding(), background = c.bgCard,
            rowPadding = PaddingValues(horizontal = 20.dp), fillHeight = false,
        ) {
            Column(
                Modifier.fillMaxWidth().verticalScroll(rememberScrollState())
                    .padding(start = 20.dp, end = 20.dp, bottom = 24.dp)
                    .testTag("sheet.$title"),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(title, style = LooreType.serif(24f), color = c.textPrimary, modifier = Modifier.weight(1f).semantics { heading() })
                    LooreButton("Close", {
                        models.dropForm(key)
                        onClose()
                    }, kind = ButtonKind.QUIET)
                }
                NodeForm(key, sheetConfig, app, models, onSuccess = { result ->
                    models.dropForm(key)
                    onSuccess(result)
                }, onSavedMeanwhile = onSavedMeanwhile)
            }
        }
    }
}

/**
 * "Write New Entry" (the Log's plus; Welcome): the form with Agentic Reply and
 * Auto-generate. With [craftMode] false (the Log's plus for someone without
 * craft mode) the selectors and toggles are left out and their prefilled
 * values are sent ([WriteNewEntry]).
 */
@Composable
fun WriteNewEntrySheet(app: AppState, models: SessionModels, craftMode: Boolean = true, onClose: () -> Unit) {
    NodeFormSheet(
        title = WriteNewEntry.TITLE,
        key = WriteNewEntry.formKey(craftMode),
        config = WriteNewEntry.config(craftMode),
        app = app,
        models = models,
        onSuccess = { result ->
            onClose()
            val id = result.id ?: return@NodeFormSheet
            app.signals.postNodeCreated(id)
            models.openThread(id, result.awaitLLM)
        },
        onClose = onClose,
        onSavedMeanwhile = { result -> result.entryId?.let(app.signals::postNodeCreated) },
    )
}
