package org.loore.app.feature.account

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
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
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import org.loore.app.BuildConfig
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.readableWidth
import org.loore.app.feature.more.CraftModeDialog
import org.loore.app.feature.more.PillSwitch
import org.loore.app.feature.more.versionLine
import org.loore.app.feature.web.WebFlowSheet
import org.loore.core.auth.WebFlow
import org.loore.core.feature.AccountModel
import org.loore.core.model.VoiceChoice
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/**
 * Account, the basic rows (`AccountView.swift`): username, email, X, the
 * subscription or plan, default privacy, default AI usage, craft mode, AI
 * Preferences, and the version line (in debug builds a long press opens the
 * environment switcher). The rest of the page follows with its features.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun AccountScreen(app: AppState, onSwitchEnvironment: (() -> Unit)?) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    // Kept for the session: a typed username or address survives a tab switch and a rotation (review 3, finding 1).
    val model = org.loore.app.state.rememberKept("account") { AccountModel(app) }
    // Saves and Sign out everywhere run in the session's scope: a rotation neither cancels them nor loses their answer.
    val session = org.loore.app.state.rememberSessionScope()
    val state by model.state.collectAsState()
    val user by app.user.collectAsState()
    // "Loore's voice" is chosen on a web page over this screen: its name is read again when that page closes.
    val web by app.router.presentedWeb.collectAsState()
    LaunchedEffect(web == null) { if (web == null) model.loadVoice() }
    var craftDialog by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    val u = user ?: return
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()).testTag("account"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(Modifier.readableWidth(600.dp).padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp)) {
            Text("Account", style = LooreType.serif(22.4f), color = c.textPrimary, modifier = Modifier.padding(bottom = 24.dp).semantics { heading() })

            AccountRow("Username", helper = "Letters, numbers, and underscores only.", message = state.usernameMessage) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    LooreTextField(
                        value = state.username,
                        onValueChange = model::setUsername,
                        placeholder = "Username",
                        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false, imeAction = ImeAction.Done),
                        keyboardActions = KeyboardActions(onDone = { scope.launch { model.saveUsername() } }),
                        modifier = Modifier.weight(1f).testTag("account.username"),
                    )
                    LooreButton(
                        if (state.usernameSaving) "Saving..." else "Save",
                        kind = ButtonKind.PRIMARY,
                        enabled = !state.usernameSaving && !model.usernameUnchanged,
                        onClick = { scope.launch { model.saveUsername() } },
                    )
                }
            }
            AccountRow("Email", helper = model.emailHelper, message = state.emailMessage) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    PlainField(model.emailText)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        LooreTextField(
                            value = state.emailInput,
                            onValueChange = model::setEmailInput,
                            placeholder = "New email address",
                            keyboardOptions = KeyboardOptions(keyboardType = androidx.compose.ui.text.input.KeyboardType.Email, autoCorrectEnabled = false),
                            modifier = Modifier.weight(1f).testTag("account.emailField"),
                        )
                        LooreButton(
                            if (state.emailSaving) "Sending..." else "Send confirmation link",
                            kind = ButtonKind.PRIMARY,
                            enabled = !state.emailSaving && state.emailInput.isNotBlank(),
                            onClick = { scope.launch { model.sendEmailLink(state.emailInput) } },
                        )
                    }
                    model.pendingNotice?.let { notice ->
                        Text(notice, style = helperStyle(), color = c.textMuted)
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            LooreButton(model.resendTitle, {
                                scope.launch { model.sendEmailLink(u.pendingEmail ?: "", resend = true) }
                            }, enabled = !state.emailSaving)
                            LooreButton("Cancel", { scope.launch { model.cancelPendingEmail() } }, enabled = !state.emailSaving)
                        }
                        var link by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf("") }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            LooreTextField(link, { link = it }, placeholder = "Paste the link", modifier = Modifier.weight(1f))
                            LooreButton("Confirm", { scope.launch { model.confirmPastedLink(link) } },
                                enabled = !state.emailSaving && AccountModel.confirmToken(link) != null)
                        }
                    }
                    if (model.showsRemoveEmail) {
                        LooreButton("Remove email", { scope.launch { model.removeEmail() } }, kind = ButtonKind.QUIET, enabled = !state.emailSaving)
                    }
                }
            }
            AccountRow("X", message = state.xMessage) {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val connected = model.xConnectedText
                    if (connected != null) {
                        PlainField(connected)
                    } else {
                        LooreButton("Connect X", onClick = model::connectX, kind = ButtonKind.PRIMARY, modifier = Modifier.testTag("account.connectX"))
                    }
                    Text(model.xHelper, style = helperStyle(), color = c.textMuted)
                    if (model.showsDisconnectX) {
                        LooreButton(
                            "Disconnect X",
                            onClick = { scope.launch { model.startDisconnectX() } },
                            kind = ButtonKind.LINK,
                            enabled = !state.xSaving,
                            modifier = Modifier.testTag("account.disconnectX"),
                        )
                    }
                }
            }
            // "Signed-in devices" (A.153, web `#sign-out-everywhere`): the button asks first; confirmed, every
            // sign-in of the account ends and this phone shows the sign-in screen.
            AccountRow("Signed-in devices", helper = AccountModel.SIGN_OUT_EVERYWHERE_HELPER) {
                LooreButton("Sign out everywhere…", onClick = model::askSignOutEverywhere, kind = ButtonKind.OUTLINE,
                    modifier = Modifier.testTag("account.signOutEverywhere"))
            }
            AccountRow(model.planLabel) { PlainField(model.planText) }

            Text("Settings", style = LooreType.serif(18.4f), color = c.textPrimary, modifier = Modifier.padding(top = 12.dp, bottom = 20.dp).semantics { heading() })

            AccountRow("Default model", helper = "Used for profile generation and LLM responses.") {
                val catalog = remember(app) { org.loore.core.feature.ModelCatalog(app.api) }
                var shown by remember(u.preferredModel) { mutableStateOf(u.preferredModel) }
                // As the iPhone: a pick is saved; the server's suggestion is saved only when it replaces a
                // saved model it no longer offers. An account with no saved model stays without one.
                fun pick(id: String) {
                    shown = id
                    if (id != u.preferredModel) scope.launch { model.saveField("preferred_model", JsonPrimitive(id)) }
                }
                fun suggested(id: String) {
                    shown = id
                    if (AccountModel.savesSuggestedModel(u.preferredModel, id)) {
                        scope.launch { model.saveField("preferred_model", JsonPrimitive(id)) }
                    }
                }
                org.loore.app.feature.thread.ModelPickerButton(
                    catalog = catalog,
                    nodeId = null,
                    selected = shown,
                    onSuggested = ::suggested,
                    onPick = ::pick,
                    enabled = "preferred_model" !in state.savingFields,
                )
            }
            state.voiceName?.let { name ->
                AccountRow(VoiceChoice.TITLE, helper = VoiceChoice.HELPER) {
                    Row(
                        Modifier.fillMaxWidth().combinedClickable(role = Role.Button) { app.open(AppRoute.VoiceChoice) }
                            .padding(vertical = 10.dp).testTag("account.voice"),
                    ) {
                        Text(name, style = LooreType.sans(15f), color = c.textPrimary, modifier = Modifier.weight(1f))
                        Text("Change", style = LooreType.sans(15f), color = c.accent)
                    }
                }
            }
            // "Background tasks" (#599, web `#background-tasks`): the answer to the both-providers question, changed
            // both ways. Until the user answers nothing is selected (no answer is not a no); the helper says what
            // each choice does before it is made, as on the web.
            AccountRow(
                "Background tasks", helper = listOfNotNull(AccountModel.backgroundTasksHelper(u), AccountModel.backgroundTasksNote(u))
                    .joinToString("\n\n"),
                message = state.backgroundTasksError?.let { AccountModel.Message(AccountModel.Kind.ERROR, it) },
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val current = model.backgroundTasksChoice
                    if (current.isEmpty()) Text("Not answered yet", style = helperStyle(), color = c.textMuted)
                    Choices(
                        options = model.backgroundTasksOptions,
                        selected = current,
                        enabled = "profile_both_providers" !in state.savingFields,
                        tagPrefix = "account.backgroundTasks",
                        stacked = true,
                    ) { choice -> if (choice != current) session.launch { model.saveBackgroundTasks(both = choice == "both") } }
                }
            }
            // The two defaults of a new entry stand together, Glean right after them (Peter, 2026-12-15;
            // web AccountPage); the other rows keep their order.
            AccountRow("Default privacy", helper = "Default visibility for new entries.") {
                Choices(
                    options = listOf("private" to "Private", "public" to "Public"),
                    selected = u.defaultPrivacyLevel.raw,
                    enabled = "default_privacy_level" !in state.savingFields,
                ) { scope.launch { model.saveField("default_privacy_level", JsonPrimitive(it)) } }
            }
            AccountRow("Default AI usage", helper = "Controls how AI can use your new entries by default.") {
                Choices(
                    options = listOf("none" to "None", "chat" to "Chat", "train" to "Train"),
                    selected = u.defaultAIUsage.raw,
                    enabled = "default_ai_usage" !in state.savingFields,
                ) { scope.launch { model.saveField("default_ai_usage", JsonPrimitive(it)) } }
            }
            if (model.shows(AccountModel.Switch.GLEAN)) {
                // With its sources listed, the helper names them, not the tweets.
                SettingSwitch(model, state, AccountModel.Switch.GLEAN, helper = model.gleanHelper) { on ->
                    scope.launch { model.saveSwitch(AccountModel.Switch.GLEAN, on) }
                }
                // What Glean reads (NEWS_GLEAN_V1; web AccountPage, iPhone AccountView): only where the server
                // sends the choices, while Glean is on.
                model.gleanSourceChoices?.let { choices ->
                    GleanSourceList(model, state, choices) { key, on -> scope.launch { model.saveGleanSources(key, on) } }
                }
            }
            listOf(AccountModel.Switch.EXTERNAL_REFERENCES, AccountModel.Switch.PUBLIC_SHARING).filter(model::shows).forEach { setting ->
                // External references' "References page" opens References with its sources (web `/references#sources`).
                SettingSwitch(model, state, setting, onHelperLink = { app.open(AppRoute.References("sources")) }) { on ->
                    scope.launch { model.saveSwitch(setting, on) }
                }
            }
            if (model.showsTweetSeed) {
                // A.202: a Yes that brought nothing in says why (`prefill_refused`).
                val refused = if (u.prefillConsent == org.loore.core.model.PrefillConsent.YES) {
                    org.loore.core.feature.PrefillText.refused(u.prefillRefused)
                } else {
                    null
                }
                AccountRow(
                    org.loore.core.feature.PrefillText.ACCOUNT_LABEL, helper = AccountModel.tweetSeedHelp(u),
                    message = if (state.tweetSeedError == null) refused?.let { AccountModel.Message(AccountModel.Kind.INFO, it) } else null,
                ) {
                    Column {
                        // Nothing is selected until the person answers.
                        Choices(
                            options = listOf("yes" to "Yes", "no" to "No"),
                            selected = u.prefillConsent?.raw ?: "",
                            enabled = "prefill_consent" !in state.savingFields,
                        ) { scope.launch { model.saveTweetSeed(org.loore.core.model.PrefillConsent(it)) } }
                        state.tweetSeedError?.let { Text(it, style = helperStyle(), color = c.error) }
                    }
                }
            }
            val craft = app.capabilities.craftMode
            AccountRow("Craft mode", helper = AccountModel.CRAFT_HELPER) {
                Row(
                    Modifier.fillMaxWidth().combinedClickable(role = Role.Switch, onClick = {
                        if (craft) {
                            scope.launch { app.setCraftMode(false) }
                            app.toasts.show("Craft mode off.")
                        } else {
                            craftDialog = true
                        }
                    }).padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(if (craft) "On" else "Off", style = LooreType.sans(15f), color = c.textPrimary, modifier = Modifier.weight(1f))
                    PillSwitch(craft)
                }
            }
            state.fieldError?.let { Text(it.text, style = helperStyle(), color = c.error, modifier = Modifier.padding(bottom = 12.dp)) }
            AccountRow("AI Preferences", helper = "Tone, style, boundaries. Updated automatically during Voice sessions.") {
                Row(
                    Modifier.fillMaxWidth().combinedClickable(role = Role.Button) { app.open(AppRoute.Artifacts("ai_preferences")) }.padding(vertical = 10.dp),
                ) {
                    Text("How AI interacts with you", style = LooreType.sans(15f), color = c.textPrimary, modifier = Modifier.weight(1f))
                    Text("View", style = LooreType.sans(15f), color = c.accent)
                }
            }
            VoiceSettingsSection()
            DeleteContentSection(app)
            DeleteAccountSection(app)
            Text(
                versionLine(app),
                style = LooreType.meta,
                color = c.textMuted,
                modifier = Modifier
                    .padding(top = 32.dp)
                    .then(
                        if (BuildConfig.DEBUG && onSwitchEnvironment != null) {
                            // Debug builds: touch and hold to switch the backend (signs out).
                            Modifier.combinedClickable(onLongClickLabel = "Switch environment", onLongClick = onSwitchEnvironment, onClick = {})
                        } else {
                            Modifier
                        },
                    )
                    .testTag("account.version"),
            )
        }
    }
    if (state.signOutEverywhereAsked) {
        // Web `SignOutEverywhereDialog`: Cancel and a tap outside change nothing.
        org.loore.app.designsystem.LooreDialog(AccountModel.SIGN_OUT_EVERYWHERE_TITLE, onDismiss = model::closeSignOutEverywhere,
            tag = "signOutEverywhere") {
            AccountModel.SIGN_OUT_EVERYWHERE_PARAGRAPHS.forEach { org.loore.app.designsystem.DialogBodyText(it) }
            state.signOutEverywhereError?.let {
                Text(it, style = LooreType.body, color = c.error, modifier = Modifier.testTag("signOutEverywhere.error"))
            }
            Column(Modifier.testTag("signOutEverywhere.confirm")) {
                org.loore.app.designsystem.ChoiceButton(
                    if (state.signOutEverywhereBusy) "One moment…" else "Sign out everywhere", accent = true,
                    enabled = !state.signOutEverywhereBusy,
                ) { session.launch { model.signOutEverywhere() } }
            }
            org.loore.app.designsystem.ChoiceButton("Cancel", onClick = model::closeSignOutEverywhere)
        }
    }
    if (state.disconnectXAsked) {
        DisconnectXDialog(
            busy = state.xSaving,
            onChoose = { end -> scope.launch { model.disconnectX(endBookmarkSync = end) } },
            onCancel = model::dismissDisconnectX,
        )
    }
    if (state.connectingX) {
        // Connect X with the app's sign-in; its first frontend page says how it went (§3.5).
        val flow = remember(app.environment) { WebFlow.xConnect(app.environment) }
        WebFlowSheet(
            app,
            flow,
            onLanding = { url, _ ->
                model.closeConnectX()
                scope.launch { model.xLoginReturned(AccountModel.xConnectOutcome(url)) }
            },
            onClose = model::closeConnectX,
        )
    }
    if (craftDialog) {
        CraftModeDialog(
            onConfirm = {
                craftDialog = false
                scope.launch { app.setCraftMode(true) }
                app.toasts.show("Craft mode on. Its controls carry the sliders icon.", 5.0)
            },
            onCancel = { craftDialog = false },
        )
    }
}

private fun helperStyle() = LooreType.sans(12.8f).copy(lineHeight = 18.sp)

/**
 * Disconnect X's question for an account whose X bookmarks also sync to
 * Loore (`DisconnectXDialog`, web #494): that connection is separate and Loore
 * can't know whether it should end too, so both choices are shown, stopping
 * the sync first in the accent colour. Cancel, Back and a tap outside change
 * nothing.
 */
@Composable
fun DisconnectXDialog(busy: Boolean, onChoose: (endBookmarkSync: Boolean) -> Unit, onCancel: () -> Unit) {
    LooreDialog("Disconnect X?", onDismiss = onCancel, tag = "disconnectX") {
        DialogBodyText("Sign in with X will no longer open this account. You sign in with email.")
        DialogBodyText("Your X bookmarks also sync to Loore. Stop that too? Bookmarks already in Loore stay either way.")
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ChoiceButton(
                if (busy) "One moment…" else "Disconnect X and stop bookmark sync",
                subtitle = "Loore removes all its access on X.",
                accent = true,
                enabled = !busy,
            ) { onChoose(true) }
            ChoiceButton(
                "Disconnect X, keep bookmark sync",
                subtitle = "New bookmarks keep arriving every night, so X still lists Loore as an app with access to your account.",
                enabled = !busy,
            ) { onChoose(false) }
            ChoiceButton("Cancel", onClick = onCancel)
        }
    }
}

/** An on/off setting: the switch shows the saved value; a refusal says why under it. [helper] replaces the setting's own. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun SettingSwitch(
    model: AccountModel,
    state: AccountModel.State,
    setting: AccountModel.Switch,
    onHelperLink: (() -> Unit)? = null,
    helper: String? = setting.helper,
    onChange: (Boolean) -> Unit,
) {
    val c = Loore.colors
    val on = model.isOn(setting)
    val saving = setting.field in state.savingFields
    val link = setting.helperLink?.let { words -> onHelperLink?.let { words to it } }
    AccountRow(setting.title, helper = helper, helperLink = link, helperTag = "account.${setting.name.lowercase()}.helper") {
        Column {
            Row(
                Modifier.fillMaxWidth().combinedClickable(enabled = !saving, role = Role.Switch, onClick = { onChange(!on) })
                    .padding(vertical = 4.dp).testTag("account.${setting.name.lowercase()}"),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(if (on) "On" else "Off", style = LooreType.sans(15f), color = c.textPrimary, modifier = Modifier.weight(1f))
                PillSwitch(on)
            }
            state.switchErrors[setting.field]?.let { Text(it, style = helperStyle(), color = c.error) }
        }
    }
}

/**
 * "What Glean reads" (web AccountPage, iPhone AccountView `gleanSourceList`):
 * a switch per source, each with what it is. Off, a source is absent from
 * every Glean menu. One Loore cannot offer yet is dimmed, with the server's
 * reason (an admin's). The last one on stays on while Glean is on (the server
 * refuses an empty list), with the line that says so under it.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun GleanSourceList(
    model: AccountModel,
    state: AccountModel.State,
    choices: List<org.loore.core.model.GleanSourceChoice>,
    onChange: (String, Boolean) -> Unit,
) {
    val c = Loore.colors
    val saving = AccountModel.Switch.GLEAN.field in state.savingFields || AccountModel.GLEAN_SOURCES_FIELD in state.savingFields
    Column(
        Modifier.fillMaxWidth().padding(top = 0.dp, bottom = 24.dp).testTag("account.gleanSources"),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("What Glean reads", style = LooreType.sans(13.6f), color = c.textSecondary)
        choices.forEach { choice ->
            val last = model.isLastGleanSource(choice)
            Column(Modifier.fillMaxWidth().alpha(if (choice.available) 1f else 0.5f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Row(
                    Modifier.fillMaxWidth()
                        .combinedClickable(enabled = choice.available && !saving && !last, role = Role.Switch, onClick = { onChange(choice.key, !choice.ticked) })
                        .padding(vertical = 4.dp).testTag("account.gleanSource.${choice.key}"),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f).padding(end = 12.dp)) {
                        Text(choice.name, style = LooreType.sans(15f), color = if (choice.available) c.textPrimary else c.textMuted)
                        org.loore.core.model.GleanSources.about[choice.key]?.let { Text(it, style = helperStyle(), color = c.textMuted) }
                    }
                    PillSwitch(choice.ticked)
                }
                choice.note?.let { Text(it, style = helperStyle(), color = c.textMuted) }
                if (last) Text(AccountModel.LAST_GLEAN_SOURCE_HINT, style = helperStyle(), color = c.textMuted)
            }
        }
        state.switchErrors[AccountModel.GLEAN_SOURCES_FIELD]?.let { Text(it, style = helperStyle(), color = c.error) }
    }
}

@Composable
private fun AccountRow(
    label: String,
    helper: String? = null,
    message: AccountModel.Message? = null,
    helperLink: Pair<String, () -> Unit>? = null,
    helperTag: String? = null,
    content: @Composable () -> Unit,
) {
    val c = Loore.colors
    Column(Modifier.fillMaxWidth().padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, style = LooreType.sans(13.6f), color = c.textSecondary)
        content()
        message?.let {
            val color = when (it.kind) {
                AccountModel.Kind.ERROR -> c.error
                AccountModel.Kind.SUCCESS -> c.success
                AccountModel.Kind.INFO -> c.textMuted
            }
            Text(it.text, style = helperStyle(), color = color, modifier = Modifier.testTag("account.message"))
        }
        helper?.let { HelperText(it, helperLink, helperTag) }
    }
}

/** A row's helper; [link]'s words, the last time they appear, open their page (the web's `<Link>` in the helper). */
@Composable
private fun HelperText(text: String, link: Pair<String, () -> Unit>?, tag: String?) {
    val c = Loore.colors
    val tagged = if (tag != null) Modifier.testTag(tag) else Modifier
    val at = link?.let { text.lastIndexOf(it.first) } ?: -1
    if (link == null || at < 0) {
        Text(text, style = helperStyle(), color = c.textMuted, modifier = tagged)
        return
    }
    val (words, onLink) = link
    Text(
        buildAnnotatedString {
            append(text.substring(0, at))
            withLink(LinkAnnotation.Clickable("helper-link", TextLinkStyles(SpanStyle(color = c.accent))) { onLink() }) {
                append(words)
            }
            append(text.substring(at + words.length))
        },
        style = helperStyle(), color = c.textMuted, modifier = tagged,
    )
}

@Composable
private fun PlainField(text: String) {
    Text(text, style = LooreType.sans(15f), color = Loore.colors.textPrimary, modifier = Modifier.padding(vertical = 4.dp))
}

/** A row of choices, one selected (the iPhone's select field). */
@Composable
private fun Choices(
    options: List<Pair<String, String>>,
    selected: String,
    enabled: Boolean,
    tagPrefix: String? = null,
    /** One under the other (long labels). */
    stacked: Boolean = false,
    onSelect: (String) -> Unit,
) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.control)
    androidx.compose.foundation.layout.FlowRow(
        Modifier.alpha(if (enabled) 1f else 0.5f),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
        maxItemsInEachRow = if (stacked) 1 else Int.MAX_VALUE,
    ) {
        options.forEach { (value, title) ->
            val isSelected = value == selected
            Text(
                title,
                style = LooreType.sans(14.4f),
                color = if (isSelected) c.accent else c.textSecondary,
                modifier = Modifier
                    .background(if (isSelected) c.accentSubtle else c.bgInput, shape)
                    .border(1.dp, if (isSelected) c.accent else c.border, shape)
                    .combinedClickable(enabled = enabled && !isSelected, role = Role.RadioButton) { onSelect(value) }
                    .semantics { this.selected = isSelected }
                    .then(if (tagPrefix != null) Modifier.testTag("$tagPrefix.$value") else Modifier)
                    .padding(vertical = 10.dp, horizontal = 16.dp),
            )
        }
    }
}

/**
 * Account → Voice (the iPhone's `VoiceSettingsSection`, design §9.4): the
 * thinking cue's volume, kept on this device, with a short sample on a
 * change. The iPhone warns that without the cue iOS may pause Loore while
 * the person waits; on Android the audio service keeps Loore running, so
 * Off needs no warning here.
 */
@Composable
private fun VoiceSettingsSection() {
    val audio = org.loore.app.feature.listen.LocalAudioCenter.current ?: return
    val c = Loore.colors
    var level by remember { mutableStateOf(audio.thinkingCue) }
    Column(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("VOICE", style = LooreType.eyebrow, color = c.textMuted, modifier = Modifier.semantics { heading() })
        Text("Sound while Loore thinks", style = LooreType.sans(15f), color = c.textPrimary)
        Choices(
            org.loore.core.audio.ThinkingCueLevel.entries.map { it.raw to it.title },
            selected = level.raw,
            enabled = true,
            tagPrefix = "account.voiceCue",
        ) { raw ->
            val chosen = org.loore.core.audio.ThinkingCueLevel.from(raw)
            level = chosen
            audio.thinkingCue = chosen
            audio.sampleThinkingCue(chosen)
        }
    }
}
