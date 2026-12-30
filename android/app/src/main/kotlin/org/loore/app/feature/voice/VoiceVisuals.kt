package org.loore.app.feature.voice

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.StartOffset
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathMeasure
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import kotlin.random.Random

// The Voice page's visuals (port of `VoiceVisuals.swift`, web `EcgAnimation`,
// `WaveformBars`, `PulsingDot`). Decorative: hidden from accessibility.

/** The ECG line's box. */
internal val ECG_BOX = DpSize(280.dp, 168.dp)

/** The ECG line's points in its box (the web's SVG paths); a call's line goes on from it (`CallLine`). */
internal val ECG_LINE = listOf(24f to 81.6f, 64f to 81.6f, 84f to 74.4f, 100f to 86.4f, 132f to 16.8f, 168f to 127.2f, 192f to 50.4f, 208f to 81.6f, 224f to 81.6f, 256f to 81.6f)
private val ecgPulse = listOf(100f to 86.4f, 132f to 16.8f, 168f to 127.2f, 192f to 50.4f)

private fun DrawScope.polyline(points: List<Pair<Float, Float>>): Path = Path().apply {
    points.forEachIndexed { i, (x, y) ->
        val p = Offset(x.dp.toPx(), y.dp.toPx())
        if (i == 0) moveTo(p.x, p.y) else lineTo(p.x, p.y)
    }
}

/** The first [fraction] of [path] (SwiftUI's `trim(from: 0, to:)`). */
private fun trimmed(path: Path, fraction: Float): Path {
    if (fraction >= 1f) return path
    val measure = PathMeasure().apply { setPath(path, false) }
    return Path().also { measure.getSegment(0f, measure.length * fraction.coerceIn(0f, 1f), it, true) }
}

/**
 * The ECG line (web `EcgAnimation`, viewBox 280 × 168): drawn in once, then the
 * peak breathes and a scan line sweeps while [active]. [below]: the room under it.
 */
@Composable
fun EcgView(active: Boolean, showScanline: Boolean = true, dim: Boolean = false, below: Dp = 32.dp) {
    val accent = Loore.colors.accent
    val drawn = remember { Animatable(if (active) 0f else 1f) }
    LaunchedEffect(active) {
        if (active) {
            drawn.snapTo(0f)
            drawn.animateTo(1f, tween(durationMillis = 1500, delayMillis = 600, easing = CubicBezierEasing(0.22f, 1f, 0.36f, 1f)))
        } else {
            drawn.snapTo(1f)
        }
    }
    val transition = rememberInfiniteTransition(label = "ecg")
    val breathe by transition.animateFloat(
        0f, 1f,
        infiniteRepeatable(tween(1500, easing = FastOutSlowInEasing), RepeatMode.Reverse, StartOffset(2100)),
        label = "breathe",
    )
    val scan by transition.animateFloat(
        0f, 1f,
        infiniteRepeatable(tween(3000, easing = FastOutSlowInEasing), RepeatMode.Restart, StartOffset(2100)),
        label = "scan",
    )
    val opacity by animateFloatAsState(if (dim) 0.4f else 1f, tween(400), label = "dim")
    Canvas(
        Modifier
            .padding(bottom = below)
            .size(ECG_BOX)
            .alpha(opacity)
            .clearAndSetSemantics { testTag = "voice.pulse" },
    ) {
        val fraction = if (active) drawn.value else 1f
        val line = trimmed(polyline(ECG_LINE), fraction)
        val pulse = trimmed(polyline(ecgPulse), fraction)
        fun stroke(width: Dp) = Stroke(width.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round)
        // The glow under the line (the iPhone blurs a wide stroke).
        drawPath(line, accent.copy(alpha = if (active) 0.15f else 0.1f), style = stroke(8.dp))
        drawPath(line, accent, style = stroke(3.dp))
        val glow = if (active) 0.3f + 0.5f * breathe else 0.3f
        drawPath(pulse, accent.copy(alpha = glow * 0.25f), style = stroke(14.dp))
        drawPath(pulse, accent.copy(alpha = if (active) 0.25f + 0.35f * breathe else 0.2f), style = stroke(5.dp))
        if (showScanline && active && drawn.value >= 1f) {
            val x = size.width * scan
            drawRect(
                Brush.verticalGradient(listOf(Color.Transparent, accent.copy(alpha = 0.3f), Color.Transparent)),
                topLeft = Offset(x, 0f),
                size = androidx.compose.ui.geometry.Size(3.dp.toPx(), size.height),
            )
        }
    }
}

/**
 * 24 thin accent bars (web `WaveformBars`). While recording they follow the
 * microphone's [level] (0…1); otherwise, when [animated], they rise and fall
 * as on the iPhone (the reply playing).
 */
@Composable
fun WaveformBars(animated: Boolean, modifier: Modifier = Modifier, level: Float? = null) {
    val accent = Loore.colors.accent
    val peaks = remember { List(24) { 12f + Random.nextFloat() * 20f } }
    val transition = rememberInfiniteTransition(label = "bars")
    val phases = (0 until 24).map { i ->
        transition.animateFloat(
            0f, 1f,
            infiniteRepeatable(tween(1200, easing = FastOutSlowInEasing), RepeatMode.Reverse, StartOffset(i * 50)),
            label = "bar$i",
        )
    }
    Row(
        modifier.height(32.dp).clearAndSetSemantics { },
        horizontalArrangement = Arrangement.spacedBy(3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        for (i in 0 until 24) {
            val rise = when {
                !animated -> 0f
                level != null -> level.coerceIn(0f, 1f)
                else -> phases[i].value
            }
            Box(
                Modifier
                    .width(2.dp)
                    .height((4f + (peaks[i] - 4f) * rise).dp)
                    .clip(RoundedCornerShape(1.dp))
                    .background(accent.copy(alpha = 0.6f)),
            )
        }
    }
}

/** Web `PulsingDot`. */
@Composable
fun PulsingDot(modifier: Modifier = Modifier, color: Color = Loore.colors.accent, size: Dp = 8.dp) {
    val transition = rememberInfiniteTransition(label = "dot")
    val dim by transition.animateFloat(1f, 0.3f, infiniteRepeatable(tween(750, easing = LinearEasing), RepeatMode.Reverse), label = "pulse")
    Box(modifier.size(size).alpha(dim).clip(CircleShape).background(color))
}

/** The Voice page's round buttons: 72 dp record/stop/resume, 56 dp continue. */
@Composable
fun VoiceRoundButton(
    label: String,
    tag: String,
    onClick: () -> Unit,
    size: Dp = 72.dp,
    enabled: Boolean = true,
    dimmed: Float = 1f,
    content: @Composable () -> Unit,
) {
    val c = Loore.colors
    Box(
        Modifier
            .size(size)
            .alpha(if (enabled) dimmed else 0.4f)
            .clip(CircleShape)
            .border(2.dp, if (enabled) c.accent else c.textMuted, CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label }
            .testTag(tag),
        contentAlignment = Alignment.Center,
    ) { content() }
}

/** The record glyph (a filled 16 dp dot). */
@Composable
fun RecordGlyph(enabled: Boolean = true, scale: Float = 1f) {
    val c = Loore.colors
    Box(Modifier.size((16 * scale).dp).clip(CircleShape).background(if (enabled) c.accent else c.textMuted))
}

/** Web `OfflineBanner`. */
@Composable
fun OfflineNotice(online: Boolean) {
    if (online) return
    Text(
        "You're offline",
        style = LooreType.sans(13.6f, androidx.compose.ui.text.font.FontWeight.Normal),
        color = Loore.colors.textMuted,
        modifier = Modifier.alpha(0.8f).padding(bottom = 16.dp).testTag("voice.offline"),
    )
}
