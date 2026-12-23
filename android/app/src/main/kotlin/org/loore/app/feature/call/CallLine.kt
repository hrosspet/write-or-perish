package org.loore.app.feature.call

import android.provider.Settings
import androidx.compose.animation.core.withInfiniteAnimationFrameNanos
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreColors
import org.loore.app.feature.voice.ECG_BOX
import org.loore.app.feature.voice.ECG_LINE
import org.loore.core.call.CallPicture
import org.loore.core.call.CallWave
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor

/** The person has turned the phone's animations off. */
@Composable
internal fun isStill(): Boolean {
    val context = LocalContext.current
    return remember { Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }
}

/**
 * The Voice screen's pulse come alive (the web's `CallLine`): the same line in the
 * same place, written by the sound of whoever speaks, the person's in the accent
 * colour, Loore's in the text's, flat in silence. It is written at the dot and
 * moves to the left; the drawn pulse goes ahead of it when the call begins. The
 * dot has the colour of whose turn it is, breathes while Loore thinks, and is
 * hollow when it is nobody's. With the phone's animations off nothing moves: the
 * line gets thicker with the voice. The screen says all of this in words.
 */
@Composable
fun CallLine(wave: CallWave?, state: CallPicture.State, height: Dp, still: Boolean = isStill()) {
    val c = Loore.colors
    val pen = remember(wave) { CallLinePen() }
    var frame by remember { mutableLongStateOf(0L) }
    LaunchedEffect(wave) { while (wave != null) withInfiniteAnimationFrameNanos { frame = it } }
    Canvas(
        Modifier
            .fillMaxWidth()
            .height(height)
            // On its own sheet, so that the left end can fade out over the page.
            .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
            .drawWithContent {
                drawContent()
                val fade = size.width * 0.3f
                drawRect(
                    Brush.horizontalGradient(listOf(Color.Transparent, Color.Black), 0f, fade),
                    size = Size(fade, size.height), blendMode = BlendMode.DstIn,
                )
            }
            .clearAndSetSemantics { },
    ) {
        if (wave == null || frame < 0) return@Canvas
        // On paper a glow is a shadow: less of it.
        with(pen) { draw(wave, state, c, glow = if (c.isLight) 0.5f else 1f, still = still) }
    }
}

/** Draws the line; what it remembers from one picture to the next is here. Sizes in dp. */
private class CallLinePen {
    private var level = 0f
    private var levelWho: CallWave.Who? = null

    private class Run(val who: CallWave.Who?) {
        val points = ArrayList<Offset>()
    }

    fun DrawScope.draw(wave: CallWave, state: CallPicture.State, c: LooreColors, glow: Float, still: Boolean) {
        val time = wave.now
        val y = size.height * ECG_REST
        val most = size.height * ECG_REST * 0.95f
        val end = size.width - FROM_RIGHT.dp.toPx()
        listen(wave, wave.look())

        if (still) {
            rest(c, 0f, end, y)
            levelWho?.let { who ->
                val thick = level * STILL_HEIGHT.dp.toPx()
                val shape = Path().apply {
                    moveTo(0f, y)
                    quadraticTo(end / 2, y - thick, end, y)
                    quadraticTo(end / 2, y + thick, 0f, y)
                }
                drawPath(shape, color(c, who))
            }
            dot(c, Offset(end, y), state, time, glow, still = true)
            return
        }

        // The drawn pulse, on its way out: from `left` to `right`, as strong as `sign`.
        val gone = (time - wave.shownAt()).toFloat() * SPEED.dp.toPx()
        val left = (size.width - ECG_BOX.width.toPx()) / 2 - gone
        val right = left + ECG_LINE.last().first.dp.toPx()
        val sign = 1 - smooth(gone / (size.width * 0.55f))

        for (run in runs(wave, time, end, y, most)) {
            val from = run.points.first().x
            val to = run.points.last().x
            if (run.who != null) {
                line(color(c, run.who), run.points, 1f, LINE, glow)
            } else {
                rest(c, from, minOf(to, right), y, 1 - sign)
                rest(c, maxOf(from, right), to, y)
            }
        }
        if (sign > 0) {
            val pulse = ECG_LINE.map { (px, py) -> Offset(left + px.dp.toPx(), y + (py - ECG_LINE.first().second).dp.toPx()) }
            line(c.accent, pulse, sign, PULSE_LINE, glow)
        }
        dot(c, Offset(end, y), state, time, glow, still = false)
    }

    /** How loud it is now, and who. */
    private fun listen(wave: CallWave, now: Long) {
        var loudest = 0f
        var who: CallWave.Who? = null
        for (i in 0 until 10) {
            val point = wave.point(now - i)
            if (point.who != null && abs(point.value) >= loudest) {
                loudest = abs(point.value)
                who = point.who
            }
        }
        level += (height(loudest) - level) * 0.15f
        if (who != null) levelWho = who
        if (level < 0.02f) levelWho = null
    }

    /**
     * Stretches of one voice, and the rest between them. Between two points the
     * line moves on evenly.
     */
    private fun DrawScope.runs(wave: CallWave, time: Double, end: Float, y: Float, most: Float): List<Run> {
        val exact = (time - DELAY) / CallWave.POINT_MS
        val step = (SPEED * CallWave.POINT_MS).toFloat().dp.toPx()
        val newest = floor(exact).toLong()
        val behind = (exact - newest).toFloat()
        val runs = ArrayList<Run>()
        var run = Run(null).also { it.points += Offset(0f, y) }
        var silent = 0
        for (i in ceil(end / step).toInt() + 2 downTo 0) {
            val x = end - (behind + i) * step
            val point = wave.point(newest - i)
            val edge = smooth(x / (size.width * LEFT_EDGE)) * smooth((end - x) / EASE.dp.toPx())
            silent = if (point.who == null) silent + 1 else 0
            val speaker = point.who ?: if (silent <= KEEPS) run.who else null
            if (speaker != run.who) {
                val last = run.points.last()
                runs += run
                run = Run(speaker).also { it.points += last }
            }
            run.points += Offset(x, y - height(point.value) * edge * most)
        }
        run.points += Offset(end, y)
        return runs + run
    }

    /** The line, over wider and fainter ones: its glow. */
    private fun DrawScope.line(color: Color, points: List<Offset>, strength: Float, wide: Float, glow: Float) {
        val path = Path().apply {
            points.forEachIndexed { i, p -> if (i == 0) moveTo(p.x, p.y) else lineTo(p.x, p.y) }
        }
        fun stroke(width: Float, alpha: Float) = drawPath(
            path, color.copy(alpha = (strength * alpha).coerceIn(0f, 1f)),
            style = Stroke(width.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round),
        )
        for (width in GLOWS) stroke(width, FAINT * glow)
        stroke(wide, 1f)
    }

    private fun DrawScope.rest(c: LooreColors, from: Float, to: Float, y: Float, strength: Float = 1f) {
        if (to <= from || strength <= 0) return
        drawLine(
            c.borderHover.copy(alpha = strength.coerceAtMost(1f)), Offset(from, y), Offset(to, y),
            strokeWidth = 2.dp.toPx(), cap = StrokeCap.Round,
        )
    }

    private fun DrawScope.dot(c: LooreColors, at: Offset, state: CallPicture.State, time: Double, glow: Float, still: Boolean) {
        val radius = DOT.dp.toPx()
        val turn = turn(state)
        if (turn == null) {
            drawCircle(c.textMuted, radius, at, style = Stroke(1.5.dp.toPx()))
            return
        }
        val breath = if (state == CallPicture.State.THINKING && !still) 0.65f + 0.35f * cos(2 * PI * time / BREATH).toFloat() else 1f
        val color = color(c, turn)
        for (wide in GLOWS) {
            drawCircle(color.copy(alpha = 1.5f * FAINT * glow * breath), radius + (wide / 2 * (0.7f + level)).dp.toPx(), at)
        }
        drawCircle(color.copy(alpha = breath), radius, at)
    }

    private companion object {
        // INTRODUCED HEURISTICS, the web's (`CallLine.js`). Sizes are in dp.
        const val SPEED = 0.14f // a millisecond: the line shows the last 3 s
        const val DELAY = 80.0 // the newest points are drawn when they are all there
        const val FROM_RIGHT = 14f // the dot at the line's right end
        const val EASE = 30f // the sound rises to its height within this from the dot
        const val LEFT_EDGE = 0.3f // the share of the width where old sound sinks back
        const val KEEPS = 14 // points a voice keeps its colour in the gaps between words
        const val DOT = 4f
        const val BREATH = 1500.0
        const val STILL_HEIGHT = 30f
        val GLOWS = listOf(16f, 13f, 10.5f, 8f, 6f)
        const val FAINT = 0.035f
        const val LINE = 2.25f
        const val PULSE_LINE = 3f

        /** The height of the pulse's flat ends in its box. */
        val ECG_REST = ECG_LINE.first().second / ECG_BOX.height.value

        /** A loud voice nearly fills the height, a quiet one is still seen. */
        fun height(value: Float): Float {
            val size = 1 - exp(-3 * abs(value))
            return if (value < 0) -size else size
        }

        fun smooth(x: Float): Float {
            val t = x.coerceIn(0f, 1f)
            return t * t * (3 - 2 * t)
        }

        fun turn(state: CallPicture.State): CallWave.Who? = when (state) {
            CallPicture.State.LISTENING -> CallWave.Who.YOU
            CallPicture.State.THINKING, CallPicture.State.SPEAKING -> CallWave.Who.LOORE
            else -> null
        }

        fun color(c: LooreColors, who: CallWave.Who): Color = if (who == CallWave.Who.YOU) c.accent else c.textPrimary
    }
}
