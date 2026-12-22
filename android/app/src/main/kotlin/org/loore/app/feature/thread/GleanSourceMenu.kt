package org.loore.app.feature.thread

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.offset
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.ThreadModel
import org.loore.core.model.GleanSourceRow
import org.loore.core.state.AppState

/**
 * The list of Glean's sources (the iPhone's `GleanSourceList`, in the model
 * picker's look): the name, what is waiting there in a muted line once the
 * server has said, and a check on the one Glean reads.
 */
@Composable
private fun GleanSourceMenu(
    open: Boolean,
    sources: List<GleanSourceRow>,
    selected: String?,
    waiting: Map<String, String>?,
    onDismiss: () -> Unit,
    onChoose: (String) -> Unit,
) {
    val c = Loore.colors
    DropdownMenu(expanded = open, onDismissRequest = onDismiss, containerColor = c.bgCard) {
        sources.forEach { source ->
            val chosen = source.key == selected
            DropdownMenuItem(
                text = {
                    Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            source.name, style = LooreType.sans(14f, FontWeight.Normal), maxLines = 1,
                            color = if (chosen) c.textPrimary else c.textSecondary,
                        )
                        waiting?.get(source.key)?.let {
                            Text(it, style = LooreType.sans(12.5f), color = c.textMuted, maxLines = 1)
                        }
                    }
                },
                trailingIcon = if (chosen) {
                    { Text("✓", style = LooreType.sans(14f, FontWeight.Normal), color = c.accent) }
                } else {
                    null
                },
                onClick = { onChoose(source.key) },
                modifier = Modifier.semantics { this.selected = chosen }.testTag("gleanSource.${source.key}"),
            )
        }
    }
}

/**
 * The arrow at the right end of a Glean button with more than one source, on a
 * thread and in Voice: it opens the list of them. What is waiting in each is
 * asked for ([askWaiting]) when the arrow appears and when the list opens.
 * [choose] never starts a glean.
 */
@Composable
fun GleanSourceArrow(
    sources: List<GleanSourceRow>,
    selected: String?,
    waiting: Map<String, String>?,
    enabled: Boolean,
    askWaiting: () -> Unit,
    choose: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = Loore.colors
    var open by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { askWaiting() }
    LaunchedEffect(enabled) { if (!enabled) open = false }
    val name = sources.firstOrNull { it.key == selected }?.name.orEmpty()
    Box(
        modifier
            .fillMaxHeight()
            .clickable(enabled = enabled, role = Role.DropdownList) {
                open = true
                askWaiting()
            }
            .semantics { contentDescription = "Glean source: $name" },
        contentAlignment = Alignment.Center,
    ) {
        Text("▾", style = LooreType.sans(15.2f, FontWeight.Normal), color = c.accent, modifier = Modifier.clearAndSetSemantics {})
        // The list opens at this box, 4 dp taller than the button on both sides: a menu's own
        // offset would leave the gap under the button but put a list above it over the button.
        Box(
            Modifier.matchParentSize().layout { box, size ->
                val gap = 4.dp.roundToPx()
                val placed = box.measure(size.offset(vertical = 2 * gap))
                layout(placed.width, placed.height - 2 * gap) { placed.place(0, -gap) }
            },
        ) {
            GleanSourceMenu(open, sources, selected, waiting, onDismiss = { open = false }) {
                choose(it)
                open = false
            }
        }
    }
}

/**
 * Glean on a thread (web `GleanSourceCell`): the name gleans the source it
 * names; with more than one, the arrow beside it, in one cell. With one source
 * it is the plain button.
 */
@Composable
internal fun ThreadGleanButton(model: ThreadModel, app: AppState, enabled: Boolean) {
    val c = Loore.colors
    // Both are read so that a source chosen here, or on another screen, redraws the button.
    val user by app.user.collectAsState()
    val picked by model.pickedGleanSource.collectAsState()
    val waiting by app.gleanWaiting.collectAsState()
    val (label, source) = remember(user, picked, model.nodeSource) { model.readLabel to model.groupSource }
    val sources = model.gleanSources
    val name = Modifier.semantics { contentDescription = model.readTitle }.testTag("thread.glean")
    if (sources.size <= 1) {
        LooreButton(label, model::gleanHere, kind = ButtonKind.PRIMARY, enabled = enabled, modifier = name)
        return
    }
    val shape = RoundedCornerShape(LooreRadius.control)
    Row(
        Modifier.alpha(if (enabled) 1f else 0.45f).height(IntrinsicSize.Min).clip(shape).border(1.dp, c.accent, shape),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            label, style = LooreType.button, color = c.accent, maxLines = 1,
            modifier = Modifier
                .clickable(enabled = enabled, role = Role.Button, onClick = model::gleanHere)
                .padding(start = 20.dp, top = 10.dp, end = 6.dp, bottom = 10.dp)
                .then(name),
        )
        GleanSourceArrow(
            sources, source, waiting, enabled, app::refreshGleanWaiting, model::chooseGleanSource,
            Modifier.width(36.dp).testTag("thread.gleanSource"),
        )
    }
}
