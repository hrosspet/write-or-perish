package org.loore.app.feature.write

import android.view.accessibility.AccessibilityManager
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import org.loore.app.designsystem.Loore

/**
 * Send stays reachable while typing in a long entry (the iPhone's
 * `PinnedFormActions.swift`, PR 899): while the form's text has focus and the
 * keyboard is open, the form's action row (what became of the text sent
 * before, the notice above Send, a recording's notices, Send, Discard draft,
 * the microphone) is drawn under the scrolling part of the screen, just above
 * the keyboard; the selectors and toggles stay in the form. When the keyboard
 * closes or the text loses focus, the row goes back into the form.
 *
 * It is not pinned while TalkBack runs (the row would move in the reading
 * order while it is read), when the whole form with its row fits above the
 * keyboard (the row is in view with it), nor when pinning would leave fewer
 * than [SendInView.KEPT_LINES] lines of the text in view. The row sits under
 * the scrolling part, not over it, so it covers nothing.
 */
@Stable
class PinnedFormActions {
    /** The pinned row, if any: one form at a time; a form clears only its own. */
    var row: PinnedRow? by mutableStateOf(null)
        private set

    /** The height for the scrolling part and the pinned row together, above the keyboard (px). */
    var spacePx by mutableIntStateOf(0)

    fun pin(owner: Any, content: @Composable () -> Unit) {
        row = PinnedRow(owner, content)
    }

    fun unpin(owner: Any) {
        if (row?.owner === owner) row = null
    }

    class PinnedRow(val owner: Any, val content: @Composable () -> Unit)
}

/** The screen's [PinnedFormActions], for the writing form inside its scrolling part; null where none is offered. */
val LocalPinnedFormActions = staticCompositionLocalOf<PinnedFormActions?> { null }

/**
 * A screen part that holds a writing form in [content] (its scrolling part):
 * it ends at the keyboard (`imePadding`), and under the scrolling part it
 * draws the row a focused form pins there. [fillHeight] false for a sheet,
 * which is as tall as its content. The row lines up with the form:
 * [rowPadding] at its sides, at most [rowMaxWidth] wide, centred or not.
 */
@Composable
fun PinnedFormActionsHost(
    host: PinnedFormActions,
    modifier: Modifier = Modifier,
    background: Color,
    rowPadding: PaddingValues,
    rowMaxWidth: Dp = Dp.Unspecified,
    centered: Boolean = false,
    fillHeight: Boolean = true,
    content: @Composable ColumnScope.() -> Unit,
) {
    DisposableEffect(host) {
        onDispose { host.row?.let { host.unpin(it.owner) } }
    }
    Column(
        modifier.imePadding().layout { measurable, constraints ->
            // The room above the keyboard, whatever the content's own height (a sheet wraps it).
            if (constraints.maxHeight != Constraints.Infinity) host.spacePx = constraints.maxHeight
            val placeable = measurable.measure(constraints)
            layout(placeable.width, placeable.height) { placeable.place(0, 0) }
        },
    ) {
        Column(Modifier.weight(1f, fill = fillHeight)) {
            CompositionLocalProvider(LocalPinnedFormActions provides host) { content() }
        }
        host.row?.let { row ->
            val c = Loore.colors
            Box(
                Modifier
                    .fillMaxWidth()
                    .background(background)
                    .drawBehind { drawRect(c.border, Offset.Zero, Size(size.width, SendInView.HAIRLINE.toPx())) }
                    .padding(bottom = SendInView.BAR_BOTTOM_PADDING)
                    .testTag("nodeForm.pinnedActions"),
                contentAlignment = if (centered) Alignment.TopCenter else Alignment.TopStart,
            ) {
                Box(Modifier.widthIn(max = rowMaxWidth).fillMaxWidth().padding(rowPadding)) { row.content() }
            }
        }
    }
}

/**
 * Whether TalkBack (or another service that explores by touch) runs, and
 * follows it while the form is shown.
 */
@Composable
internal fun rememberTouchExploration(): Boolean {
    val context = LocalContext.current
    val manager = remember(context) { context.getSystemService(AccessibilityManager::class.java) }
    var on by remember(manager) { mutableStateOf(manager?.isTouchExplorationEnabled == true) }
    DisposableEffect(manager) {
        val listener = AccessibilityManager.TouchExplorationStateChangeListener { on = it }
        manager?.addTouchExplorationStateChangeListener(listener)
        on = manager?.isTouchExplorationEnabled == true
        onDispose { manager?.removeTouchExplorationStateChangeListener(listener) }
    }
    return on
}
