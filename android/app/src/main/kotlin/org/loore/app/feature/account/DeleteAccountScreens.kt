package org.loore.app.feature.account

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SheetState
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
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
import org.loore.app.designsystem.readableWidth
import org.loore.core.feature.AccountDeletionTexts
import org.loore.core.feature.ConfirmAccountDeletionModel
import org.loore.core.feature.DeleteAccountModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

// "Delete my account" (#269), with the web's wording (port of
// `DeleteAccount.swift`): the Account page's section and dialog, and the
// emailed link's confirmation. The link works only inside a signed-in
// session of the account; a tapped link opens the browser, where the app's
// session is not, so the person pastes the link here and the app posts the
// token with its own session.

/** The section at the bottom of the Account page (anchor `delete-account`). */
@Composable
fun DeleteAccountSection(app: AppState) {
    val c = Loore.colors
    // Kept for the session: the typed username and "link sent" survive a rotation (review 3, finding 1).
    val model = org.loore.app.state.rememberKept("deleteAccount") { DeleteAccountModel(app) }
    val state by model.state.collectAsState()
    var dialogShown by rememberSaveable { mutableStateOf(false) }
    var pasteShown by rememberSaveable { mutableStateOf(false) }
    // An accepted request closes the sheet, even one made again while the request ran.
    androidx.compose.runtime.LaunchedEffect(state.closeDialog) {
        if (state.closeDialog) {
            dialogShown = false
            model.dialogClosed()
        }
    }
    if (!model.isAvailable) return
    Column(Modifier.fillMaxWidth().padding(top = 32.dp).testTag("deleteAccount"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Delete my account", style = LooreType.sans(15f, FontWeight.Normal), color = c.textPrimary, modifier = Modifier.semantics { heading() })
        if (state.linkSent) {
            Text(model.linkSentText, style = LooreType.sans(14.4f), color = c.textSecondary, modifier = Modifier.testTag("deleteAccount.linkSent"))
            Helper(DeleteAccountModel.PASTE_INSTRUCTION)
            LooreButton("Paste the link", { pasteShown = true }, modifier = Modifier.testTag("deleteAccount.pasteLink"))
        } else {
            Helper(model.sectionText)
            val refusal = model.refusal
            if (refusal != null) {
                Text(refusal, style = helper(), color = c.textMuted, modifier = Modifier.testTag("deleteAccount.refusal"))
            } else {
                Text(
                    "Delete my account…", style = LooreType.sans(15f), color = c.error,
                    modifier = Modifier.clickable(role = Role.Button) {
                        model.dialogOpened()
                        dialogShown = true
                    }.padding(vertical = 8.dp).testTag("deleteAccount.open"),
                )
                if (model.confirmsByEmail) {
                    // The app may have been closed while the person was in their mail app.
                    LooreButton("I already have a confirmation link", { pasteShown = true }, kind = ButtonKind.QUIET,
                        modifier = Modifier.testTag("deleteAccount.haveLink"))
                }
            }
        }
    }
    if (dialogShown) DeleteAccountSheet(model, onClose = { dialogShown = false })
    if (pasteShown) ConfirmAccountDeletionPasteSheet(app, onClose = { pasteShown = false })
}

private fun helper() = LooreType.sans(12.8f).copy(lineHeight = 18.sp)

@Composable
private fun Helper(text: String) = Text(text, style = helper(), color = Loore.colors.textMuted)

/**
 * A deletion's sheet stays open while its request runs ([busy]), as on the
 * iPhone: hidden by a swipe down or Back, it would not say when the request
 * failed. "Keep my account" and "Keep my content" are off for that time.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun rememberDeletionSheetState(busy: () -> Boolean): SheetState =
    rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = { it != SheetValue.Hidden || !busy() })

/** The web's `DeleteAccountDialog` as a sheet; the delete choice stays disabled until the username is typed. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DeleteAccountSheet(model: DeleteAccountModel, onClose: () -> Unit) {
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
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp).testTag("deleteAccount.sheet"),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Delete your account?", style = LooreType.serif(24f), color = c.textPrimary, modifier = Modifier.semantics { heading() })
            model.dialogParagraphs.forEach { DialogBodyText(it) }
            if (model.confirmsByEmail) {
                Text(
                    buildAnnotatedString {
                        append("To make sure it is you, Loore emails a confirmation link to ")
                        withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(model.email) }
                        append(". Nothing happens until you open it and confirm there.")
                    },
                    style = LooreType.sans(14.4f), color = c.textSecondary,
                )
            }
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
                    .testTag("deleteAccount.confirmField"),
            )
            state.error?.let { Text(it, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.testTag("deleteAccount.error")) }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.alpha(if (model.canConfirm) 1f else 0.45f).testTag("deleteAccount.confirm")) {
                    ChoiceButton(model.confirmTitle, model.confirmSubtitle, accent = true, enabled = model.canConfirm) { confirm() }
                }
                Column(Modifier.alpha(if (state.busy) 0.45f else 1f).testTag("deleteAccount.keep")) {
                    ChoiceButton("Keep my account", enabled = !state.busy) { onClose() }
                }
            }
        }
    }
}

/** The confirmation the mailed link leads to: it asks again before it posts anything. */
@Composable
private fun ConfirmAccountDeletionContent(app: AppState, token: String?, onKeep: () -> Unit) {
    val c = Loore.colors
    // The session's scope: the confirmation goes on, and its answer applies, when the sheet is closed meanwhile.
    val session = org.loore.app.state.rememberSessionScope()
    val model = org.loore.app.state.rememberKept("confirmDeletion/$token") { ConfirmAccountDeletionModel(app, token) }
    val state by model.state.collectAsState()
    val signOut = rememberSignOutRequest(app)
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Text(model.heading, style = LooreType.serif(28f), color = c.textPrimary, textAlign = TextAlign.Center, modifier = Modifier.semantics { heading() })
        Text(model.message, style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary, textAlign = TextAlign.Center)
        if (model.token == null) {
            LooreButton("Back to your account →", onKeep, kind = ButtonKind.LINK)
        } else {
            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.testTag("confirmAccountDeletion.confirm")) {
                    ChoiceButton(if (state.busy) "One moment…" else "Delete my account", accent = true, enabled = !state.busy) {
                        session.launch { model.confirm() }
                    }
                }
                Column(Modifier.alpha(if (state.busy) 0.45f else 1f).testTag("confirmAccountDeletion.keep")) {
                    ChoiceButton("Keep my account", enabled = !state.busy, onClick = onKeep)
                }
                model.failureText?.let {
                    Text(it, style = LooreType.sans(14.4f), color = c.error, textAlign = TextAlign.Center,
                        modifier = Modifier.fillMaxWidth().testTag("confirmAccountDeletion.error"))
                    if (model.offersSignOut) {
                        LooreButton("Sign out and use the other account →", { signOut.ask(org.loore.core.state.SignOutQuestion.SIGN_OUT) }, kind = ButtonKind.LINK)
                    }
                }
            }
        }
    }
    SignOutDialog(signOut)
}

/** The `/confirm-account-deletion?token=` route (a link opened in the app). */
@Composable
fun ConfirmAccountDeletionScreen(app: AppState, token: String?) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()).testTag("confirmAccountDeletion"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(Modifier.readableWidth(480.dp).padding(horizontal = LooreSpacing.gutter, vertical = 48.dp)) {
            ConfirmAccountDeletionContent(app, token, onKeep = { app.open(AppRoute.Account("delete-account")) })
        }
    }
}

/** Paste the link from the confirmation email, then confirm in the same sheet. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ConfirmAccountDeletionPasteSheet(app: AppState, onClose: () -> Unit) {
    val c = Loore.colors
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var link by rememberSaveable { mutableStateOf("") }
    var token by rememberSaveable { mutableStateOf<String?>(null) }
    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheetState, containerColor = c.bgDeep) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().imePadding()
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp).testTag("confirmAccountDeletion.paste"),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Delete my account", style = LooreType.serif(22f), color = c.textPrimary, modifier = Modifier.weight(1f).semantics { heading() })
                LooreButton("Close", onClose, kind = ButtonKind.QUIET)
            }
            val pasted = token
            if (pasted != null) {
                ConfirmAccountDeletionContent(app, pasted, onKeep = onClose)
            } else {
                DialogBodyText("Copy the link from the confirmation email and paste it here. It works only in the account that asked for it.")
                LooreTextField(
                    link, { link = it }, placeholder = "https://loore.org/confirm-account-deletion?token=…",
                    singleLine = false,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                    modifier = Modifier.semantics { contentDescription = "The link from the email" }.testTag("confirmAccountDeletion.pasteField"),
                )
                val parsed = AccountDeletionTexts.token(link)
                if (link.isNotBlank() && parsed == null) {
                    Text("That is not the link from the confirmation email.", style = LooreType.sans(13.6f), color = c.error)
                }
                Row(Modifier.fillMaxWidth()) {
                    Column(Modifier.weight(1f)) {}
                    LooreButton("Continue", { token = parsed }, kind = ButtonKind.PRIMARY, enabled = parsed != null,
                        modifier = Modifier.testTag("confirmAccountDeletion.pasteContinue"))
                }
            }
        }
    }
}
