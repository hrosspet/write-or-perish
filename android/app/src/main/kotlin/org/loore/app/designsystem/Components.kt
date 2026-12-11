package org.loore.app.designsystem

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import org.loore.core.state.ToastCenter

/** The page background (bg-deep). */
fun Modifier.loorePage(colors: LooreColors): Modifier = background(colors.bgDeep)

/** Caps the reading width and centres the column (web max-width 720–800px). */
fun Modifier.readableWidth(max: Dp = LooreSpacing.maxContentWidth): Modifier = widthIn(max = max).fillMaxWidth()

/** Card surface: bg-card, 1px border, rounded (web Bubble, cards, dialogs). */
@Composable
fun Modifier.looreCard(radius: Dp = LooreRadius.large): Modifier {
    val c = Loore.colors
    val shape = RoundedCornerShape(radius)
    return background(c.bgCard, shape).border(1.dp, c.border, shape)
}

/** Page title: serif 300, 2rem, with the web's 40×1 accent rule under it. */
@Composable
fun PageHeader(title: String, modifier: Modifier = Modifier, subtitle: String? = null, trailing: (@Composable () -> Unit)? = null) {
    val c = Loore.colors
    Column(modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                title,
                style = LooreType.pageTitle,
                color = c.textPrimary,
                modifier = Modifier.weight(1f).semantics { heading() },
            )
            trailing?.invoke()
        }
        AccentRule()
        if (subtitle != null) Text(subtitle, style = LooreType.body, color = c.textMuted, modifier = Modifier.padding(top = 2.dp))
    }
}

/**
 * The plus in a page header's trailing slot (the Log's Write new entry,
 * References' Save a reference): in the accent, as the page's one action,
 * the header's Search beside it staying muted (web `AddButton`, the
 * iPhone's "+"); 22 dp on a 40 dp button with Material's 48 dp touch target
 * (as `IconButton`).
 */
@Composable
fun HeaderPlus(contentDescription: String, testTag: String, onClick: () -> Unit) {
    Box(
        Modifier
            .minimumInteractiveComponentSize()
            .size(40.dp)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { this.contentDescription = contentDescription }
            .testTag(testTag),
        contentAlignment = Alignment.Center,
    ) {
        androidx.compose.material3.Icon(LooreGlyphs.plus, contentDescription = null, tint = Loore.colors.accent, modifier = Modifier.size(22.dp))
    }
}

/** The short accent hairline under page titles (40 × 1, accent at 50%). */
@Composable
fun AccentRule(width: Dp = 40.dp) {
    Box(Modifier.width(width).height(1.dp).background(Loore.colors.accent.copy(alpha = 0.5f)))
}

/** A full-width 1dp divider in the border colour. */
@Composable
fun HairlineDivider(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().height(1.dp).background(Loore.colors.border))
}

/** Small upper-case label with wide tracking ("GET NOTIFIED"). */
@Composable
fun Eyebrow(text: String, modifier: Modifier = Modifier, color: Color = Loore.colors.accent, opacity: Float = 0.7f) {
    Text(
        text.uppercase(),
        style = LooreType.eyebrow.copy(letterSpacing = LooreType.tracking(1.7f, 11.2f)),
        color = color.copy(alpha = color.alpha * opacity),
        modifier = modifier,
    )
}

/** Upper-case pill tag (Log cards: "Voice Note", "Pinned", prompt labels). */
@Composable
fun LooreTag(text: String) {
    val c = Loore.colors
    Text(
        text.uppercase(),
        style = LooreType.tag.copy(letterSpacing = LooreType.tracking(0.8f, 10.4f)),
        color = c.accentDim,
        modifier = Modifier
            .background(c.accentSubtle, RoundedCornerShape(LooreRadius.tag))
            .padding(horizontal = 7.dp, vertical = 2.dp),
    )
}

/** Plain muted loading text ("Loading log..."), as on the web. */
@Composable
fun LoadingLine(text: String = "Loading...") {
    Text(
        text,
        style = LooreType.body,
        color = Loore.colors.textMuted,
        textAlign = TextAlign.Center,
        modifier = Modifier.fillMaxWidth().padding(vertical = 40.dp),
    )
}

/** A line of accent text for errors, with an optional "Try again". */
@Composable
fun ErrorLine(text: String, retry: (() -> Unit)? = null) {
    Column(
        Modifier.fillMaxWidth().padding(vertical = 32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(text, style = LooreType.body, color = Loore.colors.accent, textAlign = TextAlign.Center)
        if (retry != null) LooreButton("Try again", onClick = retry)
    }
}

/** Button looks from the web's global styles (map A §5.3). */
enum class ButtonKind {
    /** Transparent, 1px border, secondary text. */
    OUTLINE,
    /** Accent outline and accent text. */
    PRIMARY,
    /** Filled accent with deep-background text. */
    FILLED,
    /** Text-only accent link. */
    LINK,
    /** Muted text only. */
    QUIET,
}

@Composable
fun LooreButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    kind: ButtonKind = ButtonKind.OUTLINE,
    enabled: Boolean = true,
    fullWidth: Boolean = false,
    style: TextStyle? = null,
) {
    val c = Loore.colors
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val textOnly = kind == ButtonKind.LINK || kind == ButtonKind.QUIET
    val shape = RoundedCornerShape(LooreRadius.control)
    val foreground = when (kind) {
        ButtonKind.OUTLINE -> if (pressed) c.textPrimary else c.textSecondary
        ButtonKind.PRIMARY, ButtonKind.LINK -> if (pressed) c.accentHover else c.accent
        ButtonKind.FILLED -> c.bgDeep
        ButtonKind.QUIET -> if (pressed) c.textSecondary else c.textMuted
    }
    val background = when (kind) {
        ButtonKind.OUTLINE, ButtonKind.PRIMARY -> if (pressed) c.accentGlow else Color.Transparent
        ButtonKind.FILLED -> if (pressed) c.accentHover else c.accent
        else -> Color.Transparent
    }
    val border: BorderStroke? = when (kind) {
        ButtonKind.PRIMARY -> BorderStroke(1.dp, c.accent)
        ButtonKind.OUTLINE -> BorderStroke(1.dp, if (pressed) c.borderHover else c.border)
        else -> null
    }
    var m = modifier
    if (textOnly) m = m.minimumInteractiveComponentSize()
    m = m.alpha(if (enabled) 1f else 0.45f)
    if (fullWidth) m = m.fillMaxWidth()
    m = m.background(background, shape)
    if (border != null) m = m.border(border, shape)
    m = m.clickable(interactionSource = interaction, indication = null, enabled = enabled, role = Role.Button, onClick = onClick)
        .padding(vertical = if (textOnly) 4.dp else 10.dp, horizontal = if (textOnly) 0.dp else 20.dp)
    Box(m, contentAlignment = Alignment.Center) {
        Text(
            text,
            style = style ?: if (textOnly) LooreType.sans(14f) else LooreType.button,
            color = foreground,
            textAlign = TextAlign.Center,
        )
    }
}

/** The web's form fields: bg-input fill, 1px border, radius 8, accent border when focused. */
@Composable
fun LooreTextField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    singleLine: Boolean = true,
    maxLines: Int = if (singleLine) 1 else 3,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    keyboardActions: KeyboardActions = KeyboardActions.Default,
    enabled: Boolean = true,
) {
    val c = Loore.colors
    var focused by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(LooreRadius.small)
    // The field owns its text (review B3): [value] may come back through a flow a frame late,
    // and a late value must not undo newer typing. Values this field sent are remembered until
    // they come back; any other value is a change from outside (a reset, a loaded draft).
    var field by remember { mutableStateOf(androidx.compose.ui.text.input.TextFieldValue(value, androidx.compose.ui.text.TextRange(value.length))) }
    val sent = remember { ArrayDeque<String>() }
    androidx.compose.runtime.LaunchedEffect(value) {
        val i = sent.indexOf(value)
        if (i >= 0) {
            repeat(i + 1) { sent.removeFirst() }
        } else if (value != field.text) {
            sent.clear()
            field = androidx.compose.ui.text.input.TextFieldValue(value, androidx.compose.ui.text.TextRange(value.length))
        }
    }
    BasicTextField(
        value = field,
        onValueChange = { next ->
            val changed = next.text != field.text
            field = next
            if (changed) {
                sent.addLast(next.text)
                if (sent.size > 64) sent.removeFirst()
                onValueChange(next.text)
            }
        },
        enabled = enabled,
        singleLine = singleLine,
        maxLines = maxLines,
        keyboardOptions = keyboardOptions,
        keyboardActions = keyboardActions,
        textStyle = LooreType.sans(15f).copy(color = c.textPrimary),
        cursorBrush = SolidColor(c.accent),
        modifier = modifier
            .fillMaxWidth()
            .onFocusChanged { focused = it.isFocused }
            .background(c.bgInput, shape)
            .border(1.dp, if (focused) c.accent else c.border, shape)
            .semantics { contentDescription = placeholder },
        decorationBox = { inner ->
            Box(Modifier.padding(vertical = 12.dp, horizontal = 14.dp)) {
                if (field.text.isEmpty()) Text(placeholder, style = LooreType.sans(15f), color = c.textMuted)
                inner()
            }
        },
    )
}

/** The Loore mark: the ECG line of `loore-logo-transparent.svg`, in accent. */
@Composable
fun LooreLogo(size: Dp = 22.dp, color: Color = Loore.colors.accent, modifier: Modifier = Modifier) {
    Canvas(modifier.size(size)) {
        val scale = this.size.minDimension / 512f
        fun path(points: List<Pair<Float, Float>>) = Path().apply {
            points.forEachIndexed { i, (x, y) -> if (i == 0) moveTo(x * scale, y * scale) else lineTo(x * scale, y * scale) }
        }
        drawPath(path(LOGO_LINE), color, style = Stroke(27 * scale, cap = StrokeCap.Round, join = StrokeJoin.Round))
        drawPath(path(LOGO_PEAK), color.copy(alpha = color.alpha * 0.55f), style = Stroke(41 * scale, cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}

private val LOGO_LINE = listOf(
    43.9f to 285.3f, 117.0f to 285.3f, 153.6f to 263.3f, 182.9f to 299.9f, 241.4f to 87.8f,
    307.2f to 424.2f, 351.1f to 190.2f, 380.3f to 285.3f, 409.6f to 285.3f, 468.1f to 285.3f,
)
private val LOGO_PEAK = listOf(182.9f to 299.9f, 241.4f to 87.8f, 307.2f to 424.2f, 351.1f to 190.2f)

/**
 * Toasts and the banners, bottom centre (`BottomNotices`): toasts go on a tap
 * and are announced to screen readers through a live region.
 */
@Composable
fun BottomNotices(
    toasts: List<ToastCenter.Toast>,
    onDismissToast: (Int) -> Unit,
    spendCapMessage: String?,
    onDismissSpendCap: () -> Unit,
    subscriptionMessage: String?,
    onDismissSubscription: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = Loore.colors
    Column(modifier.padding(horizontal = LooreSpacing.md), verticalArrangement = Arrangement.spacedBy(8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        toasts.forEach { toast ->
            Row(
                Modifier
                    .background(c.bgCard, RoundedCornerShape(LooreRadius.small))
                    .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small))
                    .clickable { onDismissToast(toast.id) }
                    .semantics { liveRegion = LiveRegionMode.Polite }
                    .testTag("toast")
                    .padding(vertical = 10.dp, horizontal = 20.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(toast.message, style = LooreType.menu, color = c.textSecondary, textAlign = TextAlign.Center)
                if (toast.lasting) {
                    Text("×", style = LooreType.sans(19f), color = c.textMuted, modifier = Modifier.semantics { contentDescription = "Dismiss" })
                }
            }
        }
        AnimatedVisibility(spendCapMessage != null, enter = fadeIn(), exit = fadeOut()) {
            SpendCapBanner(spendCapMessage ?: "", "LIMIT REACHED", onDismissSpendCap)
        }
        AnimatedVisibility(subscriptionMessage != null, enter = fadeIn(), exit = fadeOut()) {
            SpendCapBanner(subscriptionMessage ?: "", "REPLIES PAUSED", onDismissSubscription)
        }
    }
}

/** "LIMIT REACHED" (or "REPLIES PAUSED") banner, shown until dismissed. No link, no way to buy. */
@Composable
fun SpendCapBanner(message: String, eyebrow: String, onDismiss: () -> Unit) {
    val c = Loore.colors
    Row(
        Modifier
            .widthIn(max = 680.dp)
            .background(c.bgCard, RoundedCornerShape(LooreRadius.small))
            .border(1.dp, c.accent, RoundedCornerShape(LooreRadius.small))
            .semantics { liveRegion = LiveRegionMode.Polite }
            .padding(vertical = 12.dp, horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(eyebrow, style = LooreType.eyebrow.copy(letterSpacing = LooreType.tracking(1.3f, 11.2f)), color = c.accent)
        Text(message, style = LooreType.sans(14.4f), color = c.textSecondary, modifier = Modifier.weight(1f))
        Text(
            "×",
            style = LooreType.sans(19f),
            color = c.textMuted,
            modifier = Modifier
                .minimumInteractiveComponentSize()
                .clickable(role = Role.Button, onClick = onDismiss)
                .semantics { contentDescription = "Dismiss" },
        )
    }
}
