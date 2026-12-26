package org.loore.app.feature.write

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withLink
import kotlinx.coroutines.CoroutineScope
import org.loore.core.audio.DictationPermissions
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.runtime.Stable
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import kotlinx.coroutines.delay
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ProcessLifecycleOwner
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.DialogButtons
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.state.SessionModels
import org.loore.core.audio.RecordingOffer
import org.loore.core.feature.DraftAutosaver
import org.loore.core.feature.NodeFormConfig
import org.loore.core.feature.NodeFormModel
import org.loore.core.feature.NodeFormResult
import org.loore.core.model.AIUsage
import org.loore.core.model.AccountAI
import org.loore.core.model.ChosenSettings
import org.loore.core.model.CirclesWording
import org.loore.core.model.NODE_CHAR_CAP
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.SharedThread
import org.loore.core.state.AppState
import org.loore.core.text.JsText

/**
 * The writing form (port of `NodeFormView.swift`): the editor, an older draft
 * on offer, the privacy and AI usage selectors
 * ([NodeFormModel.showsSelectors]), Write New
 * Entry's toggles, the status lines, Send and Discard draft, the dictation
 * microphone (new entries and replies), and the dialogs of the send order.
 * Its model lives in [SessionModels] under [key], so a rotation keeps the
 * text; the draft is saved when the form leaves the screen and when the app
 * goes to the background.
 */
@Composable
fun NodeForm(
    key: String,
    config: NodeFormConfig,
    app: AppState,
    models: SessionModels,
    onSuccess: (NodeFormResult) -> Unit,
    modifier: Modifier = Modifier,
    /** The entry is saved, and a form at the place stays open with what was changed since (#1014): the page stays, too. */
    onSavedMeanwhile: (NodeFormResult) -> Unit = {},
) {
    val model = models.form(key) {
        NodeFormModel(
            config, app, models.scope, openNode = models::openThread, makeDictation = models.makeDictation,
            unsavedDrafts = models.unsavedDrafts,
        )
    }
    SideEffect {
        model.onSuccess = onSuccess
        model.onSavedMeanwhile = onSavedMeanwhile
    }
    DisposableEffect(model) {
        // Not tied to the composition: leaving the screen must not cancel the draft load.
        models.scope.launch { model.start() }
        model.formAppeared()
        // A new entry starts with the account's defaults, which can have changed on another device.
        if (config.edit == null && config.parentId == null) models.scope.launch { app.refreshAccountDefaults() }
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) model.drafts.saveSoon()
        }
        val process = ProcessLifecycleOwner.get().lifecycle
        process.addObserver(observer)
        onDispose {
            process.removeObserver(observer)
            model.formDisappeared()
        }
    }
    // The parent was edited above the form: the reply follows, keeping its text.
    val parentPrivacy = config.parentPrivacy
    val parentAudience = config.parentAudience
    DisposableEffect(parentPrivacy, parentAudience) {
        if (parentPrivacy != null) model.parentPrivacyChanged(parentPrivacy, parentAudience)
        onDispose {}
    }
    val replyAIUsage = config.replyAIUsage
    DisposableEffect(replyAIUsage) {
        if (replyAIUsage != null) model.replyAIUsageChanged(replyAIUsage)
        onDispose {}
    }
    NodeFormBody(model, app, modifier)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NodeFormBody(model: NodeFormModel, app: AppState, modifier: Modifier) {
    val c = Loore.colors
    val s by model.state.collectAsState()
    val drafts by model.drafts.state.collectAsState()
    val online by app.online.collectAsState()
    val config = model.config
    val clipboard = rememberCopier()
    val tag = if (config.isEdit) "edit" else if (config.compact) "inline" else "new"
    val sendInView = remember(model) { SendInView() }
    // The row above the keyboard (PinnedFormActions.kt): decided on every change of what it depends on,
    // read here only when it flips.
    val host = LocalPinnedFormActions.current
    val density = LocalDensity.current
    val keyboardOpen = rememberUpdatedState(WindowInsets.isImeVisible)
    val touchExploration = rememberUpdatedState(rememberTouchExploration())
    val pinned by remember(sendInView, host, density) {
        derivedStateOf {
            host != null && with(density) {
                SendInView.pinned(
                    focused = sendInView.focused, keyboardOpen = keyboardOpen.value, touchExploration = touchExploration.value,
                    space = host.spacePx.toFloat(),
                    formHeight = sendInView.formHeight.toFloat() + if (sendInView.rowPinned) sendInView.blockHeight else 0,
                    blockHeight = sendInView.blockHeight.toFloat(), lineHeight = sendInView.lineHeightPx,
                    marginPx = SendInView.MARGIN.toPx(), barExtraPx = (SendInView.HAIRLINE + SendInView.BAR_BOTTOM_PADDING).toPx(),
                    textPaddingPx = SendInView.TEXT_PADDING.toPx(),
                )
            }
        }
    }
    // The record tap's questions and "Save audio" belong to the form, not to the button, which moves
    // between the form and the pinned row (the iPhone's DictationSlot): a question open while the
    // keyboard closes keeps its answer.
    val permissions = rememberDictationPermissions()
    val formScope = rememberCoroutineScope()
    val actions: @Composable () -> Unit = remember(model, sendInView) {
        { FormActions(model, app, tag, permissions, formScope, sendInView) }
    }
    DisposableEffect(host, pinned) {
        sendInView.rowPinned = pinned
        if (pinned) host?.pin(sendInView, actions)
        onDispose { host?.unpin(sendInView) }
    }
    KeepSendInView(sendInView, host, pinned, saidAbove = s.savedMeanwhile != null)
    Column(
        modifier.fillMaxWidth().bringIntoViewRequester(sendInView.requester)
            .onGloballyPositioned {
                sendInView.form = it
                sendInView.formHeight = it.size.height
            },
    ) {
        s.recordingNote?.let { note ->
            Text(
                note, style = LooreType.sans(13.6f), color = c.textSecondary,
                modifier = Modifier.padding(bottom = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }
                    .testTag("nodeForm.recordingNote"),
            )
        }
        Editor(model, s.content, s.ready, s.isRecoveringAudio, tag, sendInView)
        if (drafts.notChecked) FormLine(AnnotatedString(NodeFormModel.DRAFT_NOT_CHECKED), "nodeForm.notChecked")
        s.olderDraft?.let { older ->
            Column(
                Modifier.padding(top = 10.dp).fillMaxWidth()
                    .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)).padding(12.dp)
                    .semantics { contentDescription = if (config.isEdit) "Your unsaved edit" else "Older draft" },
            ) {
                Text(
                    NodeFormModel.olderDraftNotice(
                        older, s.entryChangedAt, config.isEdit, formShowsNewerText = s.content != s.base,
                        shown = ChosenSettings(s.privacy, s.aiUsage),
                    ),
                    style = LooreType.sans(13f), color = c.textMuted,
                )
                Text(older.content, style = LooreType.sans(14f), color = c.textSecondary, maxLines = 8, modifier = Modifier.padding(top = 6.dp))
                Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (model.canUseOlderDraft) LooreButton("Use my edit", model::useOlderDraft, kind = ButtonKind.PRIMARY)
                    LooreButton("Copy", {
                        clipboard(older.content)
                        app.toasts.show("Copied your text")
                    })
                    LooreButton("Discard", model::discardOlderDraft)
                }
            }
        }
        if (model.showsSelectors) {
            PrivacySelector(
                privacy = s.privacy,
                aiUsage = s.aiUsage,
                onPrivacy = model::choosePrivacy,
                onAIUsage = model::chooseAIUsage,
                enabled = !s.loading,
                lockPrivacy = model.lockPrivacy,
                sharedThreadNote = if (model.repliesInSharedThread) model.circlesNote else null,
                circlesNote = model.circlesNote,
                trainRefused = config.edit?.trainRefused ?: false,
                accountAIOff = model.accountAIOff,
            )
        }
        if (model.showsAgenticToggles) {
            PillToggle(
                "Agentic Reply", s.useAgenticPrompt, { model.useAgenticPrompt = it },
                onText = "AI will include your profile, recent entries, todos and preferences as context.",
                offText = "No agentic context. AI replies only see this entry.",
                enabled = !s.loading,
            )
            // A public or circles entry: shown off and locked; the stored choice is kept.
            PillToggle(
                "Auto-generate", model.autoGenerateOn, { model.useAutoGenerate = it },
                onText = "AI will reply automatically after you submit.",
                offText = if (model.autoGenerateLocked) SharedThread.AUTO_GENERATE_LOCKED_FORM_TEXT
                else "No AI reply. You can click LLM Response on the created node later.",
                enabled = !s.loading && !model.autoGenerateLocked,
            )
        }
        // Status lines.
        Column(Modifier.padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            s.offer?.let { RecordingOfferBox(it, model, enabled = !s.isDiscardingRecording) }
            if (s.isRecoveringAudio) {
                Text(NodeFormModel.RECOVERING, style = LooreType.sans(13.6f), color = c.textSecondary, modifier = Modifier.statusBox())
            }
            s.offerProblem?.let {
                Text(it, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.testTag("nodeForm.recording.problem"))
            }
            if (!online) Text("You're offline", style = LooreType.sans(13.6f), color = c.textMuted)
            s.error?.let { error ->
                Text(error, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.testTag("nodeForm.error"))
                if (s.newerVersion) {
                    LooreButton("Copy my text", {
                        clipboard(s.content)
                        app.toasts.show("Copied your text")
                    })
                }
            }
            // "Saving..." / "Draft saved …" keep one line whether or not they show: while saves fail they
            // come and go every few seconds, and a form whose height changed with them moved its row in
            // and out of the pin above the keyboard (review of the pinned row, PR 876).
            val draftStatus = when {
                drafts.isSaving -> "Saving..." to c.accent
                s.hasDraft && drafts.lastSaved != null -> "Draft saved ${DraftAutosaver.timeAgo(drafts.lastSaved!!)}" to c.textMuted
                else -> null
            }
            Text(
                draftStatus?.first ?: "", style = LooreType.sans(12.5f), color = draftStatus?.second ?: c.textMuted,
                minLines = 1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.testTag("nodeForm.draftStatus")
                    .then(if (draftStatus == null) Modifier.clearAndSetSemantics {} else Modifier),
            )
        }
        // While the text has focus and the keyboard is open, these are drawn above the keyboard instead.
        if (!pinned) actions()
    }
    FormDialogs(model, s)
}

/** A line about the text's draft (below it) or about what was sent (above Send). */
@Composable
private fun FormLine(text: AnnotatedString, tag: String) {
    Text(
        text, style = LooreType.sans(13.6f), color = Loore.colors.textPrimary,
        modifier = Modifier.padding(top = 10.dp).semantics { liveRegion = LiveRegionMode.Polite }.testTag(tag),
    )
}

/** What was sent is saved, and the form stays open with what was changed since. "an entry" leads to it. */
@Composable
private fun savedMeanwhile(saved: NodeFormModel.SavedMeanwhile, model: NodeFormModel): AnnotatedString {
    if (model.config.isEdit) return AnnotatedString(NodeFormModel.EDIT_SAVED)
    val link = TextLinkStyles(SpanStyle(color = Loore.colors.accent))
    return buildAnnotatedString {
        append(NodeFormModel.SAVED_AS)
        withLink(LinkAnnotation.Clickable("entry", link) { saved.entryId?.let(model::open) }) { append(NodeFormModel.AN_ENTRY) }
        append(NodeFormModel.SENDS_A_NEW_ONE)
    }
}

/** A box of its own among the form's status lines. */
@Composable
private fun Modifier.statusBox(): Modifier {
    val c = Loore.colors
    return fillMaxWidth().background(c.bgSurface, RoundedCornerShape(6.dp)).border(1.dp, c.border, RoundedCornerShape(6.dp))
        .padding(vertical = 8.dp, horizontal = 12.dp)
}

/** A recording that waits in this place (#389, A.247): the person is asked before its text comes into the box. */
@Composable
private fun RecordingOfferBox(offer: RecordingOffer, model: NodeFormModel, enabled: Boolean) {
    val c = Loore.colors
    Column(Modifier.statusBox(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(offer.title, style = LooreType.serif(16f, FontWeight.Light, italic = true), color = c.textSecondary,
            modifier = Modifier.testTag("nodeForm.recording"))
        offer.note?.let { Text(it, style = LooreType.sans(13.6f), color = c.textMuted, modifier = Modifier.testTag("nodeForm.recording.note")) }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LooreButton(offer.goOn, model::takeRecording, enabled = enabled, modifier = Modifier.testTag("nodeForm.recording.take"))
            LooreButton(offer.dismiss, model::dismissRecording, enabled = enabled, modifier = Modifier.testTag("nodeForm.recording.dismiss"))
        }
    }
}

/**
 * What became of the text sent before (A.246), the notice above Send, a
 * recording's notices and the row with Send, in the form or pinned above the
 * keyboard ([PinnedFormActions]); its height goes to
 * [SendInView.blockHeight] wherever it is drawn.
 */
@Composable
private fun FormActions(
    model: NodeFormModel,
    app: AppState,
    tag: String,
    permissions: DictationPermissions,
    scope: CoroutineScope,
    sendInView: SendInView,
) {
    val c = Loore.colors
    val s by model.state.collectAsState()
    val online by app.online.collectAsState()
    Column(Modifier.fillMaxWidth().onSizeChanged { sendInView.blockHeight = it.height }) {
        // The person is typing when it comes: under the text the keyboard's row would cover it.
        s.savedMeanwhile?.let { FormLine(savedMeanwhile(it, model), "nodeForm.savedMeanwhile") }
        // Without the selectors a new entry that will be public says so (Peter, 2026-12-11), also when that
        // changes while the form is on screen (its draft arrives, or is discarded).
        remember(s) { model.hiddenPrivacyNotice }?.let { notice ->
            Text(
                notice, style = LooreType.sans(13.6f), color = c.textSecondary,
                modifier = Modifier.padding(top = 8.dp).testTag("nodeForm.privacyNotice"),
            )
        }
        val dictation = model.dictation
        if (dictation != null) DictationNotices(dictation, online)
        // Send keeps its words; when the row does not fit (a recording's extra buttons), it wraps.
        FlowRow(
            Modifier.padding(top = 8.dp).onGloballyPositioned { sendInView.row = it },
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            LooreButton(
                model.sendLabel,
                model::launchSubmit,
                kind = ButtonKind.FILLED,
                // `online` is part of `canSubmit`, but only a value read here redraws the row (an edit has no microphone that reads it).
                enabled = online && model.canSubmit && s.ready,
                modifier = Modifier.testTag("nodeForm.send.$tag"),
            )
            if (dictation != null) DictationButtons(model, dictation, online, permissions, scope)
            // Last in the row, so that its appearing moves no other button:
            // a press aimed at Record must not land on it (A.241).
            if (s.hasDraft) {
                Box(
                    Modifier
                        .size(width = 44.dp, height = 40.dp)
                        .border(1.dp, c.border, RoundedCornerShape(LooreRadius.control))
                        .clickable(enabled = !s.loading && !s.isRecoveringAudio, role = Role.Button, onClick = model::discardPressed)
                        .semantics { contentDescription = "Discard draft" }
                        .testTag("nodeForm.discard.$tag"),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(LooreGlyphs.trash, contentDescription = null, tint = c.textSecondary, modifier = Modifier.size(18.dp))
                }
            }
        }
    }
}

/**
 * Send stays in view while typing (the Beta walk of 2026-12-12: on the
 * iPhone the keyboard covered Send, #899; on Android it covered a thread's
 * reply form and a long entry in Text mode). The forms' scrolling containers
 * end at the keyboard ([PinnedFormActionsHost]). While the text has focus and
 * the keyboard is open, the row with Send is pinned above the keyboard
 * ([pinned]) unless the whole form fits above it or TalkBack runs.
 *
 * When the keyboard opens or changes, the text gains focus or its height
 * changes, the row is pinned or unpinned, what was sent is said above Send, or
 * the caret moves to the end (never when only a status line comes or goes),
 * the form asks its container to show ([keepInView]): the whole form when it
 * fits (the row is then in view with it); with the row pinned, the caret's line (with the caret at the end, the
 * text's last [KEPT_LINES] lines); otherwise, with the caret at the end, the
 * last lines down to the row with Send. Moving the caret within the text,
 * typing within a line and the person's own scrolling ask nothing, so a
 * scroll of their own stays.
 */
@Stable
internal class SendInView {
    val requester = BringIntoViewRequester()
    var form: LayoutCoordinates? = null
    var editor: LayoutCoordinates? = null
    var row: LayoutCoordinates? = null
    /** The text's layout and the caret, read only when deciding what to show. */
    var layout: TextLayoutResult? = null
    var caret = 0
    var lineHeightPx by mutableFloatStateOf(0f)
    var focused by mutableStateOf(false)
    var caretAtEnd by mutableStateOf(true)
    var editorHeight by mutableIntStateOf(0)
    /** The form's height, without the row while it is pinned. */
    var formHeight by mutableIntStateOf(0)
    /** The row with Send and the notices above it ([FormActions]), where it is drawn. */
    var blockHeight by mutableIntStateOf(0)
    var rowPinned by mutableStateOf(false)

    /** What to show, in the form's coordinates; null for nothing or before the form is laid out. */
    fun target(pinned: Boolean, spacePx: Int, textPaddingPx: Float, marginPx: Float, barExtraPx: Float): Rect? {
        val f = form?.takeIf { it.isAttached } ?: return null
        val e = editor?.takeIf { it.isAttached } ?: return null
        val editorRect = f.localBoundingBoxOf(e, clipBounds = false)
        val rowRect = if (pinned) null else row?.takeIf { it.isAttached }?.let { f.localBoundingBoxOf(it, clipBounds = false) }
        val height = f.size.height.toFloat() + if (pinned) blockHeight else 0
        val viewport = spacePx - if (pinned) blockHeight + barExtraPx else 0f
        return keepInView(
            pinned = pinned, fits = fits(height, spacePx.toFloat(), marginPx), caretAtEnd = caretAtEnd,
            editor = editorRect, row = rowRect, formHeight = height, width = f.size.width.toFloat(),
            caret = caretLine(editorRect, textPaddingPx), viewport = viewport,
            textPaddingPx = textPaddingPx, lineHeightPx = lineHeightPx, marginPx = marginPx,
        )
    }

    /** The caret's line in the form's coordinates; null when the text scrolls inside itself (its own scroll keeps the caret). */
    private fun caretLine(editorRect: Rect, textPaddingPx: Float): Rect? {
        val l = layout ?: return null
        if (l.size.height > editorRect.height - 2 * textPaddingPx + 1f) return null
        val cursor = l.getCursorRect(caret.coerceIn(0, l.layoutInput.text.length))
        val top = editorRect.top + textPaddingPx + cursor.top
        return Rect(editorRect.left, top, editorRect.right, top + cursor.height)
    }

    companion object {
        /**
         * Heuristic: the text's lines kept in view above the row with Send,
         * and the least a pinned row must leave in view (the iPhone's
         * `minimumVisibleLines`, 2).
         */
        const val KEPT_LINES = 2

        /**
         * Heuristic: how long the keyboard's size must stay put before the
         * form asks (its opening animation moves it every frame).
         */
        const val SETTLE_MILLIS = 150L

        /** The text's padding inside its border (existing layout, named for the count). */
        val TEXT_PADDING = 14.dp

        /** Heuristic: room kept free around what is shown, above the keyboard (the iPhone's `viewportMargin`, 8 points). */
        val MARGIN = 8.dp

        /** The pinned row's hairline above it and its room under it (the iPhone's bar: 8 points under the row). */
        val HAIRLINE = 1.dp
        val BAR_BOTTOM_PADDING = 8.dp

        /** The whole form, with its row, fits above the keyboard with [marginPx] above and under it. */
        fun fits(formHeight: Float, space: Float, marginPx: Float): Boolean = space > 0f && formHeight + 2 * marginPx <= space

        /**
         * The row is pinned above the keyboard: the text has focus, the
         * keyboard is open, TalkBack does not run (the row would move in the
         * reading order), the form with its row does not fit above the
         * keyboard ([fits]; [formHeight] with the row), and the pinned row
         * leaves at least [KEPT_LINES] lines of the text in view ([space]: the
         * height above the keyboard for the scrolling part and the row;
         * [blockHeight]: the row's own; [barExtraPx]: the bar's hairline and
         * room). Not before the sizes are measured.
         */
        fun pinned(
            focused: Boolean,
            keyboardOpen: Boolean,
            touchExploration: Boolean,
            space: Float,
            formHeight: Float,
            blockHeight: Float,
            lineHeight: Float,
            marginPx: Float,
            barExtraPx: Float,
            textPaddingPx: Float,
        ): Boolean {
            if (!focused || !keyboardOpen || touchExploration) return false
            if (space <= 0f || formHeight <= 0f || blockHeight <= 0f || lineHeight <= 0f) return false
            if (fits(formHeight, space, marginPx)) return false
            val room = space - (blockHeight + barExtraPx) - 2 * marginPx - 2 * textPaddingPx
            return room >= KEPT_LINES * lineHeight
        }

        /**
         * What the form asks its container to show, in the form's coordinates
         * (the text's top is the form's top), or null for nothing:
         * - the whole form when it [fits] and the row is in it;
         * - the row in the form, the form too tall: with the caret at the end,
         *   the text's last lines down to the row with Send ([area]);
         * - the row pinned: with the caret at the end, the text's last lines;
         *   else the caret's line ([caret], null when the text scrolls inside
         *   itself); else the whole text when it fits in the [viewport] (its
         *   own scroll keeps the caret in it).
         */
        fun keepInView(
            pinned: Boolean,
            fits: Boolean,
            caretAtEnd: Boolean,
            editor: Rect,
            row: Rect?,
            formHeight: Float,
            width: Float,
            caret: Rect?,
            viewport: Float,
            textPaddingPx: Float,
            lineHeightPx: Float,
            marginPx: Float,
        ): Rect? = when {
            !pinned && fits -> Rect(0f, -marginPx, width, formHeight + marginPx)
            !pinned -> if (caretAtEnd && row != null) area(editor, row, width, textPaddingPx, lineHeightPx, marginPx) else null
            caretAtEnd -> area(editor, editor, width, textPaddingPx, lineHeightPx, marginPx)
            caret != null -> Rect(0f, caret.top - marginPx, width, caret.bottom + marginPx)
            editor.height + 2 * marginPx <= viewport -> Rect(0f, editor.top - marginPx, width, editor.bottom + marginPx)
            else -> null
        }

        /**
         * From the top of the text's last [KEPT_LINES] lines (never above the
         * text's border) to [marginPx] under the row with Send, full width.
         */
        fun area(editor: Rect, row: Rect, width: Float, textPaddingPx: Float, lineHeightPx: Float, marginPx: Float = 0f): Rect {
            val top = (editor.bottom - textPaddingPx - KEPT_LINES * lineHeightPx).coerceAtLeast(editor.top)
            return Rect(0f, top, width, maxOf(row.bottom + marginPx, top))
        }
    }
}

/** Asks for [SendInView]'s target once the keyboard has settled (a small scope: the keyboard's size changes every frame). */
@Composable
private fun KeepSendInView(sendInView: SendInView, host: PinnedFormActions?, pinned: Boolean, saidAbove: Boolean) {
    val density = LocalDensity.current
    val imeBottom = WindowInsets.ime.getBottom(density)
    // Not the form's height: a status line that comes or goes must not undo the person's own scrolling
    // (the iPhone's rule: the keyboard, focus, the text's height). [saidAbove]: the sentence about the text
    // sent makes the pinned row higher, over the line that is being typed.
    LaunchedEffect(sendInView, sendInView.focused, sendInView.caretAtEnd, sendInView.editorHeight, imeBottom, pinned, saidAbove) {
        if (!sendInView.focused || imeBottom == 0) return@LaunchedEffect
        delay(SendInView.SETTLE_MILLIS)
        val target = with(density) {
            sendInView.target(
                pinned, host?.spacePx ?: 0, SendInView.TEXT_PADDING.toPx(), SendInView.MARGIN.toPx(),
                (SendInView.HAIRLINE + SendInView.BAR_BOTTOM_PADDING).toPx(),
            )
        }
        target?.let { sendInView.requester.bringIntoView(it) }
    }
}

/** Copies plain text to the clipboard (the person's own words; nothing is logged). */
@Composable
fun rememberCopier(): (String) -> Unit {
    val context = LocalContext.current
    return remember(context) {
        { text: String ->
            context.getSystemService(android.content.ClipboardManager::class.java)
                ?.setPrimaryClip(android.content.ClipData.newPlainText("Loore", text))
            Unit
        }
    }
}

@Composable
private fun Editor(model: NodeFormModel, content: String, ready: Boolean, recovering: Boolean, tag: String, sendInView: SendInView) {
    val c = Loore.colors
    val config = model.config
    val placeholder = config.placeholder ?: "What's present for you right now..."
    val shape = RoundedCornerShape(LooreRadius.small)
    var focused by remember { mutableStateOf(false) }
    // The field owns its text (review B3): typing never waits for the model's flow to come back,
    // so fast or composing keyboards lose nothing. The model's own changes (a loaded draft,
    // Discard, a refused paste) come in when they are the model's current text.
    var field by remember(model) { mutableStateOf(TextFieldValue(content, TextRange(content.length))) }
    LaunchedEffect(content) {
        if (content != field.text && content == model.content) {
            field = TextFieldValue(content, caretIn(content, field))
            sendInView.caret = field.selection.end
            sendInView.caretAtEnd = field.selection.collapsed && field.selection.end == content.length
        }
    }
    BasicTextField(
        value = field,
        onValueChange = { typed ->
            val old = model.content
            val next = typedInto(field, typed, old)
            if (next.text != old) model.contentChanged(old, next.text)
            val now = model.content
            field = if (now == next.text) next else TextFieldValue(now, TextRange(now.length))
            sendInView.caret = field.selection.end
            sendInView.caretAtEnd = field.selection.collapsed && field.selection.end == field.text.length
        },
        onTextLayout = { layout ->
            sendInView.layout = layout
            if (layout.lineCount > 0) sendInView.lineHeightPx = layout.getLineBottom(0) - layout.getLineTop(0)
        },
        // An edit form waits until it has read the entry (#799 review).
        enabled = ready,
        // A recording's words are the person's own once all of them are here, with its settings (A.247).
        readOnly = recovering,
        minLines = if (config.compact) 3 else 6,
        maxLines = if (config.compact) 12 else 18,
        textStyle = LooreType.sans(16.8f).copy(color = c.textPrimary),
        cursorBrush = SolidColor(c.accent),
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = if (config.compact) 90.dp else 160.dp)
            .background(c.bgInput, shape)
            .border(1.dp, if (focused) c.accent else c.border, shape)
            .onFocusChanged {
                focused = it.isFocused
                sendInView.focused = it.isFocused
            }
            .onGloballyPositioned {
                sendInView.editor = it
                sendInView.editorHeight = it.size.height
            }
            .semantics { contentDescription = placeholder }
            .testTag("nodeForm.text.$tag"),
        decorationBox = { inner ->
            Box(Modifier.padding(vertical = SendInView.TEXT_PADDING, horizontal = 16.dp)) {
                if (field.text.isEmpty()) Text(placeholder, style = LooreType.sans(16.8f), color = c.textMuted)
                inner()
            }
        },
    )
}

/**
 * Where the caret goes in a [text] that comes into the [field] from the model: to its end, but it stays at its letter
 * where the person is writing further up, while a recording's words come in around it (A.247).
 */
internal fun caretIn(text: String, field: TextFieldValue): TextRange {
    if (field.selection.max < field.text.length) {
        val start = placeIn(text, field.text, field.selection.start)
        val end = placeIn(text, field.text, field.selection.end)
        if (start != null && end != null) return TextRange(start, end)
    }
    return TextRange(text.length)
}

/**
 * What the person has [typed] into a [field] that doesn't show yet which words of a recording have come into the form's
 * [text]: with those, so that neither is lost.
 */
internal fun typedInto(field: TextFieldValue, typed: TextFieldValue, text: String): TextFieldValue {
    val old = field.text
    if (text == old) return typed
    // One piece of the old text was replaced, maybe an empty one.
    val before = old.commonPrefixWith(typed.text).length
    val after = old.substring(before).commonSuffixWith(typed.text.substring(before)).length
    val start = placeIn(text, old, before) ?: return typed
    val end = placeIn(text, old, old.length - after) ?: return typed
    if (start > end || text.substring(start, end) != old.substring(before, old.length - after)) return typed
    val longer = typed.text.length - old.length
    fun place(at: Int): Int = when {
        at < before -> placeIn(text, old, at) ?: start
        at <= typed.text.length - after -> start + at - before
        else -> (placeIn(text, old, at - longer) ?: end) + longer
    }
    fun places(range: TextRange) = TextRange(place(range.start), place(range.end))
    return typed.copy(
        text = text.substring(0, start) + typed.text.substring(before, typed.text.length - after) + text.substring(end),
        selection = places(typed.selection), composition = typed.composition?.let(::places),
    )
}

/**
 * Where a [place] in the [old] text is in [text], which has more before it, after it or both; null: another text.
 * Words of a recording come in between paragraphs, so the paragraph around the place is in both.
 */
private fun placeIn(text: String, old: String, place: Int): Int? {
    // HEURISTIC (as the web's NEXT_TO_IT): 40 letters to each side tell it from others, if they stand in the text once.
    val from = maxOf(place - 40, old.lastIndexOf("\n\n", place - 2).let { if (it < 0) 0 else it + 2 })
    val to = minOf(place + 40, old.indexOf("\n\n", maxOf(from, place - 1)).let { if (it < 0) old.length else maxOf(it, place) })
    val paragraph = old.substring(from, to)
    val found = text.indexOf(paragraph)
    return when {
        paragraph.isNotEmpty() && found >= 0 && text.indexOf(paragraph, found + 1) < 0 -> found + place - from
        text.startsWith(old.substring(0, place)) && (place > 0 || text.startsWith(paragraph)) -> place
        text.endsWith(old.substring(place)) && (place < old.length || text.endsWith(paragraph)) -> text.length - (old.length - place)
        else -> null
    }
}

/** "PRIVACY LEVEL" and "AI USAGE" selects (port of `PrivacySelectorView`). */
@Composable
fun PrivacySelector(
    privacy: PrivacyLevel,
    aiUsage: AIUsage,
    onPrivacy: (PrivacyLevel) -> Unit,
    onAIUsage: (AIUsage) -> Unit,
    enabled: Boolean = true,
    lockPrivacy: Boolean = false,
    /** A reply in a shared thread (Circles): who will see it, in place of the level. */
    sharedThreadNote: String? = null,
    /** Circles is on: who can read an entry at that level, in place of "coming soon". */
    circlesNote: String? = null,
    trainRefused: Boolean = false,
    /**
     * The account's Default AI usage is None (Peter, 2026-12-14): Chat and Train are not offered (an
     * entry already marked so keeps and shows its mark; nothing is sent), and the sentence says why.
     */
    accountAIOff: Boolean = false,
    /** Imports are always private (#677): no choice and no label, this line in its place. */
    privacyNote: String? = null,
) {
    val c = Loore.colors
    Column(Modifier.padding(top = 12.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (privacyNote == null) {
            val label = if (sharedThreadNote != null) CirclesWording.WHO_CAN_READ.uppercase() else "PRIVACY LEVEL"
            Text(label, style = LooreType.eyebrow, color = c.textMuted)
        }
        if (privacyNote != null) {
            Text(privacyNote, style = LooreType.sans(12.5f), color = c.textMuted, modifier = Modifier.testTag("privacy.note"))
        } else if (sharedThreadNote != null) {
            Text(sharedThreadNote, style = LooreType.sans(13.6f), color = c.textSecondary,
                modifier = Modifier.testTag("privacy.sharedThread"))
        } else if (lockPrivacy) {
            Text("Public — inherited from the thread.", style = LooreType.sans(13.6f), color = c.textSecondary,
                modifier = Modifier.testTag("privacy.locked"))
        } else {
            Select(
                options = PrivacyOptions.privacy,
                selected = privacy,
                onSelect = onPrivacy,
                enabled = enabled,
                tag = "privacy.select",
                unselectable = PrivacyOptions.unselectablePrivacy,
            )
            Text(PrivacyOptions.privacyDescription(privacy, circlesNote), style = LooreType.sans(12.5f), color = c.textMuted)
        }
        Text("AI USAGE", style = LooreType.eyebrow, color = c.textMuted)
        Select(
            options = PrivacyOptions.offeredAI(trainRefused, accountAIOff, aiUsage),
            selected = aiUsage,
            onSelect = onAIUsage,
            enabled = enabled,
            tag = "aiUsage.select",
        )
        Text(PrivacyOptions.aiDescription(aiUsage), style = LooreType.sans(12.5f), color = c.textMuted)
        if (trainRefused) Text(PrivacyOptions.TRAIN_REFUSED_MESSAGE, style = LooreType.sans(12.5f), color = c.textMuted)
        if (accountAIOff) {
            Text(AccountAI.OFF_MESSAGE, style = LooreType.sans(12.5f), color = c.textMuted, modifier = Modifier.testTag("aiUsage.accountOff"))
        }
    }
}

/** The selectors' options and words, as the iPhone and the web show them. */
object PrivacyOptions {
    val privacy: List<Pair<PrivacyLevel, String>> = listOf(
        PrivacyLevel.PRIVATE to "🔒 Private · No other user can see this",
        PrivacyLevel.CIRCLES to "👥 Circles · Shared with specific groups (coming soon)",
        PrivacyLevel.PUBLIC to "🌐 Public · Anyone can see this",
    )
    val ai: List<Pair<AIUsage, String>> = listOf(
        AIUsage.OFF to "🚫 None · No AI access",
        AIUsage.CHAT to "💬 Chat · AI can use for responses",
        AIUsage.TRAIN to "🧠 Train · AI can use for training",
    )
    /**
     * Listed, not selectable, as on the web and the iPhone (and Account): a new
     * entry cannot be sent as Circles (`/api/textmode/start` refuses it), and a
     * form without this control could not leave it. An entry already at Circles
     * still shows it as its level.
     */
    val unselectablePrivacy: Set<PrivacyLevel> = setOf(PrivacyLevel.CIRCLES)
    const val TRAIN_REFUSED_MESSAGE = "Posts fetched from X can't be used for training, under X's rules for developers."

    /**
     * All three, or None and Chat for an entry fetched through the X API (#689). With the account set to
     * None only None, and the entry's own mark ([current]) when it has one.
     */
    fun offeredAI(trainRefused: Boolean, accountAIOff: Boolean = false, current: AIUsage? = null) = ai.filter { (usage, _) ->
        !(trainRefused && usage == AIUsage.TRAIN) && !(accountAIOff && usage != AIUsage.OFF && usage != current)
    }

    /** [circlesNote]: who can read an entry at Circles; null while Circles is off for the account. */
    fun privacyDescription(p: PrivacyLevel, circlesNote: String? = null) = when (p) {
        PrivacyLevel.PRIVATE -> "This note is private. No other user can see it."
        PrivacyLevel.CIRCLES -> circlesNote ?: "Circles is coming soon. Until then no other user can see this note."
        PrivacyLevel.PUBLIC -> "This note will be visible to all users."
        else -> ""
    }

    fun aiDescription(a: AIUsage) = when (a) {
        AIUsage.OFF -> "AI will not access this note."
        AIUsage.CHAT -> "AI can read this note to generate responses, but won't use it for training."
        AIUsage.TRAIN -> "AI can use this note for training data to improve the model."
        else -> ""
    }
}

@Composable
private fun <T> Select(
    options: List<Pair<T, String>>,
    selected: T,
    onSelect: (T) -> Unit,
    enabled: Boolean,
    tag: String,
    /** Listed but greyed out (web: `<option disabled>`). */
    unselectable: Set<T> = emptySet(),
) {
    val c = Loore.colors
    var open by remember { mutableStateOf(false) }
    val label = options.firstOrNull { it.first == selected }?.second ?: selected.toString()
    Box {
        Text(
            "$label  ▾",
            style = LooreType.sans(14.4f),
            color = if (enabled) c.textPrimary else c.textMuted,
            modifier = Modifier
                .fillMaxWidth()
                .background(c.bgInput, RoundedCornerShape(LooreRadius.small))
                .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small))
                .clickable(enabled = enabled, role = Role.DropdownList) { open = true }
                .padding(horizontal = 14.dp, vertical = 12.dp)
                .testTag(tag),
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (value, text) ->
                DropdownMenuItem(
                    text = { Text(text, style = LooreType.sans(14.4f, if (value == selected) FontWeight.Normal else FontWeight.Light)) },
                    onClick = {
                        open = false
                        onSelect(value)
                    },
                    enabled = value !in unselectable,
                )
            }
        }
    }
}

/** A labelled switch with the line under it that says what it does now (`LabeledPillToggle`). */
@Composable
private fun PillToggle(label: String, on: Boolean, onChange: (Boolean) -> Unit, onText: String, offText: String, enabled: Boolean) {
    val c = Loore.colors
    Column(Modifier.padding(top = 12.dp).fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = LooreType.sans(14.4f, FontWeight.Normal), color = c.textPrimary, modifier = Modifier.weight(1f))
            Switch(
                checked = on, onCheckedChange = onChange, enabled = enabled,
                colors = SwitchDefaults.colors(checkedTrackColor = c.accent, checkedThumbColor = c.bgDeep),
            )
        }
        Text(if (on) onText else offText, style = LooreType.sans(12.5f), color = c.textMuted)
    }
}

/** The tick that spares the next question of its kind. */
@Composable
private fun DontAsk(label: String, ticked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.clickable(role = Role.Checkbox) { onChange(!ticked) }, verticalAlignment = Alignment.CenterVertically) {
        Checkbox(ticked, onChange, colors = CheckboxDefaults.colors(checkedColor = Loore.colors.accent))
        Text(label, style = LooreType.sans(13.6f), color = Loore.colors.textSecondary)
    }
}

/** The send order's dialogs (port of `WritingDialogs.swift`). */
@Composable
private fun FormDialogs(model: NodeFormModel, s: NodeFormModel.State) {
    when (val dialog = s.dialog) {
        NodeFormModel.Dialog.Tts -> LooreDialog("Regenerate audio?", model::cancelDialog) {
            DialogBodyText("This entry has generated audio that won't match your edits. Keep the existing audio, or regenerate it (it'll be created fresh the next time you play it).")
            ChoiceButton("Regenerate audio", "Removes the outdated audio; new audio is generated on next play.", accent = true) { model.answerTts(true) }
            ChoiceButton("Keep existing audio", "Saves your edits; the current audio stays as-is.") { model.answerTts(false) }
            ChoiceButton("Cancel", onClick = model::cancelDialog)
        }
        NodeFormModel.Dialog.Scope -> {
            val privacyChanged = model.openedPrivacy != null && s.privacy != model.openedPrivacy
            val aiChanged = model.openedAIUsage != null && s.aiUsage != model.openedAIUsage
            val what = if (privacyChanged && aiChanged) "privacy and AI usage" else if (privacyChanged) "privacy" else "AI usage"
            LooreDialog("Apply to replies too?", model::cancelDialog) {
                DialogBodyText("You changed the $what of a node that has replies.")
                ChoiceButton("This node only", "Replies keep their current settings.") { model.answerScope(false) }
                ChoiceButton(
                    "This node and all my replies",
                    "Every reply of yours below it, including AI responses you requested. Other users' replies are kept (they own them).",
                    accent = true,
                ) { model.answerScope(true) }
                ChoiceButton("Cancel", onClick = model::cancelDialog)
            }
        }
        NodeFormModel.Dialog.Split -> {
            val count = s.pendingPaste?.length ?: s.content.length
            val parts = NodeFormModel.splitParts(count)
            LooreDialog("Long entry", model::cancelSplit) {
                DialogBodyText(
                    "This text is ${JsText.localeNumber(count)} characters — above the ${JsText.localeNumber(NODE_CHAR_CAP)}-character limit for a single entry. It can be saved as ~$parts connected entries: they read as one continuous text and stay together in the thread.",
                )
                ChoiceButton("Split into ~$parts connected entries", "Split happens on line breaks — no line is cut in half.", accent = true,
                    onClick = model::confirmSplit)
                ChoiceButton("Cancel", onClick = model::cancelSplit)
            }
        }
        NodeFormModel.Dialog.PublicReply -> {
            var dontShowAgain by remember { mutableStateOf(false) }
            LooreDialog("This reply will be public", model::cancelDialog) {
                DialogBodyText(
                    "You're responding in a public thread, so your reply will be visible to everyone — including people who aren't signed in. To think about this privately instead, quote it into one of your own threads.",
                )
                DontAsk("Don't show this again", dontShowAgain) { dontShowAgain = it }
                DialogButtons {
                    LooreButton("Cancel", model::cancelDialog)
                    LooreButton("Publish reply", {
                        if (dontShowAgain) model.acknowledgePublicReplies()
                        model.answerPublicReply()
                    }, kind = ButtonKind.PRIMARY)
                }
            }
        }
        NodeFormModel.Dialog.SharedReply -> {
            var dontAskAgain by remember { mutableStateOf(false) }
            LooreDialog("Send this reply?", model::cancelDialog) {
                DialogBodyText(CirclesWording.replyQuestion(model.sharedReplyReaders))
                // Which thread it is, is known with its readers.
                if (s.audience != null) DontAsk("Don't ask again in this thread", dontAskAgain) { dontAskAgain = it }
                DialogButtons {
                    LooreButton("Cancel", model::cancelDialog)
                    LooreButton("Send reply", { model.answerSharedReply(dontAskAgain) }, kind = ButtonKind.PRIMARY)
                }
            }
        }
        is NodeFormModel.Dialog.QuotesRefused -> LooreDialog("Not public yet", model::cancelDialog) {
            DialogBodyText(dialog.refusal.message)
            dialog.refusal.quoted.forEach { quoted ->
                Text(
                    quoted.rowText,
                    style = LooreType.sans(14f),
                    color = if (quoted.canOpen) Loore.colors.accent else Loore.colors.textMuted,
                    modifier = Modifier
                        .fillMaxWidth()
                        .then(if (quoted.canOpen) Modifier.clickable { model.openQuoted(quoted.id) } else Modifier)
                        .padding(vertical = 6.dp),
                )
            }
            DialogButtons { LooreButton("OK", model::cancelDialog, kind = ButtonKind.PRIMARY) }
        }
        NodeFormModel.Dialog.Discard -> LooreDialog("Discard this text?", model::cancelDialog) {
            DialogBodyText("It can't be brought back.")
            ChoiceButton("Discard", accent = true, onClick = model::answerDiscard)
            ChoiceButton("Keep it", onClick = model::cancelDialog)
        }
        null -> {}
    }
}
