package org.loore.app.feature.signin

import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntRect
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupPositionProvider
import androidx.compose.ui.window.PopupProperties
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreFonts
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.looreCard
import org.loore.app.feature.web.WebFlowSheet
import org.loore.core.auth.WebFlow
import org.loore.core.feature.SignInModel
import org.loore.core.nav.AppRoute

/**
 * Native sign-in (`SignInView.swift`; web `LoginPage.js`): "Sign in with X"
 * in the app's web view (§3.5), and the email link, pasted back into the
 * app. Steps start → email → sent → paste.
 */
@Composable
fun SignInScreen(
    model: SignInModel,
    openRoute: (AppRoute) -> Unit,
) {
    val state by model.state.collectAsState()
    val c = Loore.colors
    BoxWithConstraints(
        Modifier
            .fillMaxSize()
            .background(c.bgDeep)
            // The login page's backdrop: two soft radial gradients on bg-deep.
            .drawBehind {
                drawRect(
                    Brush.radialGradient(
                        listOf(c.gradientOverlay1, Color.Transparent),
                        center = Offset(size.width * 0.5f, 0f),
                        radius = (size.height * 0.6f).coerceAtLeast(1f),
                    ),
                )
                drawRect(
                    Brush.radialGradient(
                        listOf(c.gradientOverlay2, Color.Transparent),
                        center = Offset(size.width * 0.8f, size.height * 0.2f),
                        radius = (size.width * 0.5f).coerceAtLeast(1f),
                    ),
                )
            },
    ) {
        val minHeight = maxHeight
        Column(
            Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .safeDrawingPadding()
                .imePadding(),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Column(
                Modifier
                    .widthIn(max = 440.dp)
                    .fillMaxWidth()
                    .heightIn(min = minHeight - 80.dp)
                    .padding(horizontal = LooreSpacing.lg, vertical = 40.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Text(
                    "LOORE",
                    style = LooreType.wordmark.copy(letterSpacing = LooreType.tracking(6.2f, 17.6f)),
                    color = c.textMuted,
                    modifier = Modifier.padding(bottom = 40.dp).semantics { heading() },
                )
                SignInCard(model, state)
                Row(Modifier.padding(top = 28.dp), horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                    AboutLink("Why Loore") { openRoute(AppRoute.WebPage("/why-loore")) }
                    AboutLink("Vision") { openRoute(AppRoute.WebPage("/vision")) }
                    AboutLink("How To") { openRoute(AppRoute.WebPage("/how-to")) }
                }
                // The web login card's "Terms & privacy" (`LoginPage.js`, a link to `/terms`), in the
                // sheet the About links open.
                Text(
                    SignInModel.TERMS_LABEL,
                    style = LooreType.sans(12.5f).copy(textDecoration = TextDecoration.Underline),
                    color = c.textMuted,
                    modifier = Modifier.padding(top = 6.dp)
                        .clickable(role = Role.Button) { openRoute(AppRoute.WebPage(SignInModel.TERMS_PATH)) }
                        .padding(vertical = 12.dp)
                        .testTag("signin.terms"),
                )
            }
        }
    }

    state.inviteMismatch?.let { mismatch ->
        // An invite made for someone else (#439): they are told, and choose.
        AlertDialog(
            onDismissRequest = model::signInDifferently,
            title = { Text("This invitation is for someone else", style = LooreType.dialogTitle, color = c.textPrimary) },
            text = { Text(mismatch.text, style = LooreType.body, color = c.textSecondary) },
            confirmButton = {
                TextButton(onClick = model::continueWithoutInvite) {
                    Text("Continue without the invitation", style = LooreType.button, color = c.accent)
                }
            },
            dismissButton = {
                TextButton(onClick = model::signInDifferently) {
                    Text("Sign in differently", style = LooreType.button, color = c.textSecondary)
                }
            },
            containerColor = c.bgCard,
        )
    }

    if (state.xSignInOpen) {
        // Sign in with X: fresh cookies, the first frontend page ends it (§3.5).
        val flow = remember(model.environment) { WebFlow.xSignIn(model.environment) }
        WebFlowSheet(
            flow = flow,
            environment = model.environment,
            appCookies = { emptyList() },
            onLanding = model::xSignInLanded,
            onClose = model::xSignInCancelled,
        )
    }
}

@Composable
private fun AboutLink(title: String, onClick: () -> Unit) {
    Text(
        title,
        style = LooreType.sans(13.6f),
        color = Loore.colors.textMuted,
        modifier = Modifier.clickable(role = Role.Button, onClick = onClick).padding(vertical = 12.dp),
    )
}

@Composable
private fun SignInCard(model: SignInModel, state: SignInModel.State) {
    val c = Loore.colors
    Column(
        Modifier
            .fillMaxWidth()
            .looreCard(LooreRadius.large)
            .padding(start = 28.dp, end = 28.dp, top = 40.dp, bottom = 32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(SignInModel.HEADING, style = LooreType.serif(28.8f), color = c.textPrimary, modifier = Modifier.padding(bottom = 8.dp))
        Text(
            SignInModel.SUBLINE,
            style = LooreType.sans(15.2f),
            color = c.textMuted,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(bottom = 32.dp),
        )
        state.xError?.let { ErrorText(it, Modifier.padding(bottom = 16.dp)) }
        when (state.step) {
            SignInModel.Step.START, SignInModel.Step.EMAIL -> {
                SignInButton(
                    "Sign in with X",
                    SignInEmphasis.PRIMARY,
                    onClick = model::startXSignIn,
                    testTag = "signin.x",
                    leading = {
                        Icon(LooreGlyphs.xLogo, contentDescription = null, tint = c.textPrimary, modifier = Modifier.size(18.dp))
                    },
                )
                // The new-account note and the line on X's Apple and Google ways (which do not finish in
                // the app's web view) are in the card this line opens (2026-12-15).
                SignInHelp(Modifier.padding(top = 6.dp, bottom = 4.dp))
                if (state.step == SignInModel.Step.START) OrDivider()
                if (state.step == SignInModel.Step.START) {
                    SignInButton(
                        "Sign in with Email",
                        SignInEmphasis.SECONDARY,
                        onClick = { model.show(SignInModel.Step.EMAIL) },
                        testTag = "signin.email",
                        leading = {
                            Icon(LooreGlyphs.envelope, contentDescription = null, tint = c.textSecondary, modifier = Modifier.size(18.dp))
                        },
                    )
                    LooreButton(
                        "I already have a sign-in link",
                        onClick = { model.show(SignInModel.Step.PASTE) },
                        kind = ButtonKind.QUIET,
                        modifier = Modifier.padding(top = 14.dp).testTag("signin.haveLink"),
                    )
                } else {
                    EmailForm(model, state)
                }
            }
            SignInModel.Step.SENT -> {
                SentConfirmation(state.email.trim())
                PasteSection(model, state)
            }
            SignInModel.Step.PASTE -> {
                PasteSection(model, state)
                LooreButton(
                    "Send me a new link",
                    onClick = { model.show(SignInModel.Step.EMAIL) },
                    kind = ButtonKind.QUIET,
                    modifier = Modifier.padding(top = 14.dp),
                )
            }
        }
    }
}

/**
 * "Trouble signing in?" (Peter, 2026-12-15): under Sign in with X, one line in
 * the notes' place, in the letter's note look on the web (muted words, a dotted
 * accent underline). A tap opens the notes in a small card, the web letter's
 * note card (`LinkPreviews`, `.loore-link-preview`); a tap outside it or Back
 * closes it.
 */
@Composable
private fun SignInHelp(modifier: Modifier = Modifier) {
    val c = Loore.colors
    var open by rememberSaveable { mutableStateOf(false) }
    var layout by remember { mutableStateOf<TextLayoutResult?>(null) }
    Box(modifier) {
        Text(
            SignInModel.HELP_LINE,
            style = LooreType.sans(12.5f).copy(lineHeight = 18.sp),
            color = c.textMuted,
            onTextLayout = { layout = it },
            modifier = Modifier
                .clickable(role = Role.Button) { open = true }
                .padding(vertical = 6.dp)
                .drawBehind { layout?.let { dottedUnderline(it, c.accent) } }
                .testTag("signin.help"),
        )
        if (open) {
            val gap = with(LocalDensity.current) { NOTE_CARD_GAP.roundToPx() }
            val position = remember(gap) { NoteCardPosition(gap) }
            Popup(
                popupPositionProvider = position,
                onDismissRequest = { open = false },
                properties = PopupProperties(focusable = true),
            ) {
                SignInHelpCard(SignInModel.HELP_NOTES)
            }
        }
    }
}

/** The web note's `text-decoration: underline dotted var(--accent)`, `text-underline-offset: 0.2em`. */
private fun DrawScope.dottedUnderline(layout: TextLayoutResult, color: Color) {
    val dot = 1.dp.toPx()
    val dots = PathEffect.dashPathEffect(floatArrayOf(dot, dot * 1.5f))
    for (line in 0 until layout.lineCount) {
        val y = layout.getLineBaseline(line) + 2.5.dp.toPx()
        drawLine(color, Offset(layout.getLineLeft(line), y), Offset(layout.getLineRight(line), y), strokeWidth = dot, pathEffect = dots)
    }
}

/** The web's `GAP` and `EDGE` (`LinkPreviews.js`): 8 px from the line, 8 px inside the window. */
private val NOTE_CARD_GAP = 8.dp

/** A note card's widest (`.loore-link-preview[data-kind="note"]`: 19rem). */
private val NOTE_CARD_MAX_WIDTH = 304.dp

/**
 * Placed as the web's `LinkPreviews` places a card: below the line, or above it
 * when there is less room below; its left edge at the line's, kept inside the
 * window.
 */
private class NoteCardPosition(private val gap: Int) : PopupPositionProvider {
    override fun calculatePosition(
        anchorBounds: IntRect,
        windowSize: IntSize,
        layoutDirection: LayoutDirection,
        popupContentSize: IntSize,
    ): IntOffset {
        val edge = gap
        val w = popupContentSize.width
        val h = popupContentSize.height
        val left = anchorBounds.left.coerceAtMost(windowSize.width - w - edge).coerceAtLeast(edge)
        val roomBelow = windowSize.height - anchorBounds.bottom - gap - edge
        val roomAbove = anchorBounds.top - gap - edge
        val below = roomBelow >= h || roomBelow >= roomAbove
        val wanted = if (below) anchorBounds.bottom + gap else anchorBounds.top - gap - h
        val top = wanted.coerceAtMost(windowSize.height - h - edge).coerceAtLeast(edge)
        return IntOffset(left, top)
    }
}

/**
 * The web letter's note card (`.loore-link-preview`, a note's): the card
 * surface with a hairline border, radius 8 and the shadow `0 10px 36px
 * rgba(0,0,0,.35)`, padding .75rem .95rem .7rem, the notes in the reading serif
 * at 1rem in the text colour, line height 1.5, .3rem apart. TalkBack reads it as
 * one.
 */
@Composable
private fun SignInHelpCard(notes: List<String>) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    val shade = Color.Black.copy(alpha = 0.35f)
    val widest = minOf(NOTE_CARD_MAX_WIDTH, LocalConfiguration.current.screenWidthDp.dp - NOTE_CARD_GAP * 2)
    Column(
        Modifier
            .widthIn(max = widest)
            .shadow(12.dp, shape, ambientColor = shade, spotColor = shade)
            .looreCard(LooreRadius.small)
            .padding(start = 15.2.dp, end = 15.2.dp, top = 12.dp, bottom = 11.2.dp)
            .semantics(mergeDescendants = true) {}
            .testTag("signin.helpCard"),
        verticalArrangement = Arrangement.spacedBy(4.8.dp),
    ) {
        val style = TextStyle(fontFamily = LooreFonts.reading, fontSize = 16.sp, lineHeight = 24.sp, fontWeight = FontWeight.Normal)
        notes.forEach { Text(it, style = style, color = c.textPrimary) }
    }
}

@Composable
private fun OrDivider() {
    val c = Loore.colors
    Row(Modifier.padding(vertical = 16.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Box(Modifier.weight(1f).heightIn(min = 1.dp, max = 1.dp).background(c.border))
        Text("or", style = LooreType.sans(12f, FontWeight.Normal).copy(letterSpacing = LooreType.tracking(1f, 12f)), color = c.textMuted)
        Box(Modifier.weight(1f).heightIn(min = 1.dp, max = 1.dp).background(c.border))
    }
}

@Composable
private fun EmailForm(model: SignInModel, state: SignInModel.State) {
    Column(Modifier.fillMaxWidth().padding(top = 16.dp)) {
        FieldLabel("EMAIL ADDRESS")
        LooreTextField(
            value = state.email,
            onValueChange = model::setEmail,
            placeholder = "you@example.com",
            keyboardOptions = KeyboardOptions(
                keyboardType = KeyboardType.Email,
                capitalization = KeyboardCapitalization.None,
                autoCorrectEnabled = false,
                imeAction = ImeAction.Send,
            ),
            keyboardActions = KeyboardActions(onSend = { model.sendLink() }),
            modifier = Modifier.padding(bottom = 12.dp).testTag("signin.emailField"),
        )
        state.emailError?.let { ErrorText(it, Modifier.padding(bottom = 12.dp)) }
        SignInButton(
            if (state.sending) "Sending..." else "Send Sign-in Link",
            SignInEmphasis.SUBMIT,
            onClick = model::sendLink,
            enabled = state.canSend,
            testTag = "signin.send",
        )
    }
}

@Composable
private fun SentConfirmation(email: String) {
    val c = Loore.colors
    Column(Modifier.padding(bottom = 24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Check your inbox", style = LooreType.serif(19.2f), color = c.accent)
        Text(
            buildAnnotatedString {
                append("We sent a sign-in link to ")
                withStyle(SpanStyle(color = c.textPrimary)) { append(email) }
                append(".\nIt expires in 15 minutes.")
            },
            style = LooreType.sans(14.4f).copy(lineHeight = 22.sp),
            color = c.textMuted,
            textAlign = TextAlign.Center,
        )
    }
}

@Composable
private fun PasteSection(model: SignInModel, state: SignInModel.State) {
    val c = Loore.colors
    val context = LocalContext.current
    val focus = LocalFocusManager.current
    Column(Modifier.fillMaxWidth()) {
        FieldLabel("PASTE THE LINK FROM THE EMAIL")
        Text(
            "In the email, touch and hold the sign-in button, choose Copy link, then paste it here.",
            style = LooreType.sans(13.6f).copy(lineHeight = 19.sp),
            color = c.textSecondary,
            modifier = Modifier.padding(bottom = 12.dp),
        )
        Row(Modifier.padding(bottom = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            LooreTextField(
                value = state.pasted,
                onValueChange = model::setPasted,
                placeholder = "Sign-in link",
                singleLine = false,
                maxLines = 3,
                keyboardOptions = KeyboardOptions(
                    keyboardType = KeyboardType.Uri,
                    capitalization = KeyboardCapitalization.None,
                    autoCorrectEnabled = false,
                ),
                modifier = Modifier.weight(1f).testTag("signin.linkField"),
            )
            // Reads the clipboard only when tapped, and signs in with it at once.
            PasteButton {
                focus.clearFocus()
                model.pasteAndVerify(clipboardText(context))
            }
        }
        state.linkError?.let { ErrorText(it, Modifier.padding(bottom = 12.dp)) }
        SignInButton(
            if (state.verifying) "Signing in..." else "Sign in",
            SignInEmphasis.SUBMIT,
            onClick = {
                focus.clearFocus()
                model.verify()
            },
            enabled = state.canVerify,
            testTag = "signin.submitLink",
        )
    }
}

private fun clipboardText(context: Context): String? {
    val clipboard = context.getSystemService(ClipboardManager::class.java) ?: return null
    val clip = clipboard.primaryClip ?: return null
    if (clip.itemCount == 0) return null
    return clip.getItemAt(0).coerceToText(context)?.toString()
}

@Composable
private fun PasteButton(onClick: () -> Unit) {
    val c = Loore.colors
    Box(
        Modifier
            .size(48.dp)
            .background(c.accentSubtle, RoundedCornerShape(LooreRadius.small))
            .border(1.dp, c.accent, RoundedCornerShape(LooreRadius.small))
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = "Paste" }
            .testTag("signin.paste"),
        contentAlignment = Alignment.Center,
    ) {
        Icon(LooreGlyphs.paste, contentDescription = null, tint = c.accent, modifier = Modifier.size(22.dp))
    }
}

@Composable
private fun FieldLabel(text: String) {
    Text(
        text,
        style = LooreType.sans(11.2f, FontWeight.Normal).copy(letterSpacing = LooreType.tracking(1.7f, 11.2f)),
        color = Loore.colors.textMuted,
        modifier = Modifier.padding(bottom = 8.dp),
    )
}

@Composable
private fun ErrorText(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        style = LooreType.sans(13.6f).copy(lineHeight = 19.sp),
        color = Loore.colors.accent,
        textAlign = TextAlign.Center,
        modifier = modifier.fillMaxWidth().testTag("signin.error"),
    )
}

/** The login page's buttons (`.loore-login-btn-*`): full width, radius 8. */
enum class SignInEmphasis { PRIMARY, SECONDARY, SUBMIT }

@Composable
fun SignInButton(
    title: String,
    emphasis: SignInEmphasis,
    onClick: () -> Unit,
    enabled: Boolean = true,
    testTag: String? = null,
    leading: (@Composable () -> Unit)? = null,
) {
    val c = Loore.colors
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val shape = RoundedCornerShape(LooreRadius.small)
    val foreground = when (emphasis) {
        SignInEmphasis.PRIMARY -> c.textPrimary
        SignInEmphasis.SECONDARY -> if (pressed) c.textPrimary else c.textSecondary
        SignInEmphasis.SUBMIT -> c.accent
    }
    var m = Modifier
        .fillMaxWidth()
        .alpha(if (enabled) 1f else 0.5f)
        .background(if (pressed) c.accentSubtle else Color.Transparent, shape)
        .border(1.dp, if (emphasis == SignInEmphasis.SUBMIT) c.accent else c.border, shape)
        .clickable(interactionSource = interaction, indication = null, enabled = enabled, role = Role.Button, onClick = onClick)
        .padding(vertical = 13.dp, horizontal = 20.dp)
    if (testTag != null) m = m.testTag(testTag)
    Row(m, horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
        if (leading != null) {
            leading()
            Spacer(Modifier.size(10.dp))
        }
        Text(
            title,
            style = LooreType.sans(15f, if (emphasis == SignInEmphasis.SECONDARY) FontWeight.Light else FontWeight.Normal),
            color = foreground,
        )
    }
}
