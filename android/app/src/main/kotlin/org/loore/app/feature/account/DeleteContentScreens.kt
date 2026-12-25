package org.loore.app.feature.account

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.AccountModel
import org.loore.core.feature.ContentDeletion
import org.loore.core.feature.DataDeletionNotice
import org.loore.core.feature.DataDeletionStatus
import org.loore.core.feature.DeleteContentModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import java.time.Instant

// "Delete all my content" (#268; port of the iPhone's `DeleteContent.swift`,
// PR 904 after its review), with the web's wording: Account's section and
// dialog, and the status bar on every other page while a deletion waits or runs.

/** The section above "Delete my account" (anchor `delete-data`); the state is read again when Account opens. */
@Composable
fun DeleteContentSection(app: AppState) {
    val c = Loore.colors
    val model = org.loore.app.state.rememberKept("deleteContent") { DeleteContentModel(app) }
    val session = org.loore.app.state.rememberSessionScope()
    val state by model.state.collectAsState()
    val user by app.user.collectAsState()
    var dialogShown by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(model) { model.refresh() }
    // An accepted request closes the sheet, even one made again while the request ran.
    LaunchedEffect(state.closeDialog) {
        if (state.closeDialog) {
            dialogShown = false
            model.dialogClosed()
        }
    }
    if (user?.dataDeletion == null) return
    Column(Modifier.fillMaxWidth().padding(top = 40.dp).testTag("deleteContent"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Delete all my content", style = LooreType.serif(18.4f), color = c.textPrimary,
            modifier = Modifier.padding(bottom = 4.dp).semantics { heading() })
        val deleteButton: @Composable () -> Unit = {
            Text(
                "Delete all my content…", style = LooreType.sans(15f), color = c.error,
                modifier = Modifier.clickable(role = Role.Button, enabled = !state.restoring) {
                    model.dialogOpened()
                    dialogShown = true
                }.padding(vertical = 8.dp).testTag("deleteContent.open"),
            )
        }
        when (val section = model.section) {
            is DeleteContentModel.Section.Restorable -> {
                Text(DeleteContentModel.DELETED_LEAD, style = LooreType.sans(13.6f, FontWeight.Normal), color = c.textSecondary,
                    modifier = Modifier.testTag("deleteContent.deleted"))
                SectionText(DeleteContentModel.restorableText(section.until))
                LooreButton(if (state.restoring) "Restoring…" else "Restore my content", { session.launch { model.restore() } },
                    kind = ButtonKind.PRIMARY, enabled = !state.restoring, modifier = Modifier.testTag("deleteContent.restore"))
                if (section.newWriting) {
                    SectionText(model.deleteAgainText)
                    deleteButton()
                }
            }
            is DeleteContentModel.Section.Scheduled -> SectionText(DeleteContentModel.scheduledText(section.on))
            DeleteContentModel.Section.Running -> SectionText(DeleteContentModel.RUNNING_TEXT)
            DeleteContentModel.Section.Failed -> SectionText(DeleteContentModel.FAILED_TEXT)
            DeleteContentModel.Section.Available -> {
                model.doneText?.let { SectionText(it) }
                SectionText(model.descriptionText)
                deleteButton()
            }
            DeleteContentModel.Section.Other -> {}
        }
        state.message?.let { m ->
            Text(m.text, style = LooreType.sans(12.5f), color = if (m.kind == AccountModel.Kind.ERROR) c.error else c.textMuted,
                modifier = Modifier.testTag("deleteContent.message"))
        }
    }
    if (dialogShown) DeleteContentSheet(model, onClose = { dialogShown = false })
}

@Composable
private fun SectionText(text: String) =
    Text(text, style = LooreType.sans(13.6f).copy(lineHeight = 20.sp), color = Loore.colors.textSecondary)

/**
 * The web's `DeleteWritingDialog` as a sheet (long, with a text field the
 * keyboard must not cover), as "Delete my account" is. The delete choice
 * stays disabled until the username is typed; "Keep my content", a swipe
 * down and Back change nothing (none of them closes it while the request
 * runs).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DeleteContentSheet(model: DeleteContentModel, onClose: () -> Unit) {
    val c = Loore.colors
    // The session's scope: a rotation while the request runs neither cancels it nor loses its answer.
    val session = org.loore.app.state.rememberSessionScope()
    val state by model.state.collectAsState()
    val sheetState = rememberDeletionSheetState { model.state.value.busy }
    fun confirm() {
        if (!model.canConfirm) return
        session.launch { model.requestDeletion() }
    }
    ModalBottomSheet(onDismissRequest = { if (!state.busy) onClose() }, sheetState = sheetState, containerColor = c.bgCard) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().imePadding()
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp).testTag("deleteContent.sheet"),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Delete all your content?", style = LooreType.serif(24f), color = c.textPrimary, modifier = Modifier.semantics { heading() })
            model.dialogParagraphs.forEach { DialogBodyText(it) }
            Text(
                buildAnnotatedString {
                    append("To confirm, type your username, ")
                    withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(model.username) }
                    append(".")
                },
                style = LooreType.sans(14.4f), color = c.textSecondary,
            )
            LooreTextField(
                state.typed, model::setTyped, placeholder = "",
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false, imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = { confirm() }),
                modifier = Modifier.semantics { contentDescription = "To confirm, type your username, ${model.username}." }
                    .testTag("deleteContent.confirmField"),
            )
            state.error?.let { Text(it, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.testTag("deleteContent.error")) }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.alpha(if (model.canConfirm) 1f else 0.45f).testTag("deleteContent.confirm")) {
                    ChoiceButton(model.confirmTitle, model.confirmSubtitle, accent = true, enabled = model.canConfirm) { confirm() }
                }
                Column(Modifier.alpha(if (state.busy) 0.45f else 1f).testTag("deleteContent.keep")) {
                    ChoiceButton("Keep my content", enabled = !state.busy) { onClose() }
                }
            }
        }
    }
}

/**
 * The status bar at the top of a page (web `DataDeletionBanner`): the label,
 * the sentence, and "Restore my content" while it can be restored. Not on
 * Account. It sits above the page, which is shortened by it (never pushed
 * down), so a writing form's row pinned above the keyboard stays there. A
 * deletion that is due or running is read again when the bar shows.
 */
@Composable
fun DataDeletionNoticeBar(app: AppState, route: AppRoute?) {
    val c = Loore.colors
    val scope = org.loore.app.state.rememberSessionScope()
    val user by app.user.collectAsState()
    val deletion = DataDeletionStatus.from(user?.dataDeletion)
    if (deletion == null || !DataDeletionNotice.shows(deletion, onAccount = route is AppRoute.Account)) return
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val now = Instant.now()
    LaunchedEffect(deletion.status, deletion.purgeAt) {
        if (DataDeletionNotice.readsAgain(deletion, Instant.now())) app.refreshDataDeletion()
    }
    val border = c.border
    Column(
        Modifier.fillMaxWidth().background(c.bgDeep).background(c.accentSubtle)
            .drawBehind { drawLine(border, Offset(0f, size.height - 0.5f), Offset(size.width, size.height - 0.5f), 1.dp.toPx()) }
            .padding(horizontal = LooreSpacing.gutter, vertical = 12.dp)
            .semantics(mergeDescendants = false) { contentDescription = "Content deleted" }
            .testTag("dataDeletion.notice"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(DataDeletionNotice.label(deletion, now), style = LooreType.eyebrow, color = c.accent)
        Text(DataDeletionNotice.text(deletion, now), style = LooreType.sans(14f).copy(lineHeight = 20.sp), color = c.textSecondary)
        if (DataDeletionNotice.offersRestore(deletion, now)) {
            LooreButton(if (busy) "Restoring…" else "Restore my content", {
                if (busy) return@LooreButton
                busy = true
                error = null
                scope.launch {
                    try {
                        ContentDeletion.restore(app)
                    } catch (e: org.loore.core.net.ApiError) {
                        val text = ContentDeletion.failureText(e)
                        error = text
                        // A refused restore read the state again; when that ends the bar, the toast says why.
                        if (!DataDeletionNotice.shows(DataDeletionStatus.from(app.user.value?.dataDeletion), route is AppRoute.Account)) {
                            app.toasts.show(text)
                        }
                    }
                    busy = false
                }
            }, kind = ButtonKind.OUTLINE, enabled = !busy, modifier = Modifier.testTag("dataDeletion.restore"))
        }
        error?.let { Text(it, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.testTag("dataDeletion.error")) }
    }
}
