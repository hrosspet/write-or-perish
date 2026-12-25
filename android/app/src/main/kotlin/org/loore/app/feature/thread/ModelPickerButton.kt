package org.loore.app.feature.thread

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.ModelCatalog
import org.loore.core.feature.ModelInfo
import org.loore.core.feature.ModelPickerOptions
import org.loore.core.feature.ModelPurpose

/**
 * The model picker beside LLM Response (port of `ModelPicker.swift`): the
 * models once per session, the node's suggestion filled in by itself
 * ([onSuggested]), featured models first, then "More models…" by provider.
 * Only a row the person picks ([onPick]) is sent with a request (#791).
 */
@Composable
fun ModelPickerButton(
    catalog: ModelCatalog,
    nodeId: Int?,
    selected: String?,
    onSuggested: (String) -> Unit,
    onPick: (String) -> Unit,
    purpose: ModelPurpose = ModelPurpose.CHAT,
    enabled: Boolean = true,
    /** Asks for the default again when it changes (the both-providers answer, which decides Glean's). */
    refreshKey: Any? = null,
) {
    val c = Loore.colors
    var loaded by remember(nodeId) { mutableStateOf(false) }
    var models by remember { mutableStateOf(catalog.models) }
    var open by remember { mutableStateOf(false) }
    var expanded by remember { mutableStateOf(false) }
    /** The row the person chose in this picker, else null. */
    var pickedId by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(nodeId, refreshKey) {
        val suggested = catalog.suggestion(nodeId, selected, purpose, pickedId)
        models = catalog.models
        if (suggested != null && suggested != selected) onSuggested(suggested)
        loaded = true
    }
    val current = models?.firstOrNull { it.id == selected }
    val inactive = !loaded || !enabled || models == null
    val shape = RoundedCornerShape(topEnd = LooreRadius.control, bottomEnd = LooreRadius.control)
    Box {
        Text(
            (if (loaded && models != null) current?.displayName(purpose) ?: "" else "…") + "  ▾",
            style = LooreType.button,
            color = c.textSecondary,
            maxLines = 1,
            modifier = Modifier
                .alpha(if (inactive && loaded) 0.45f else 1f)
                .border(1.dp, c.border, shape)
                .clickable(enabled = !inactive, role = Role.DropdownList) { open = true }
                .padding(vertical = 10.dp, horizontal = 14.dp)
                .semantics { contentDescription = "${if (purpose == ModelPurpose.READ) "Model for Glean" else "Model"}: ${current?.displayName(purpose) ?: ""}" }
                .testTag("thread.modelPicker"),
        )
        DropdownMenu(expanded = open, onDismissRequest = {
            open = false
            expanded = false
        }, containerColor = c.bgCard) {
            fun pick(model: ModelInfo) {
                pickedId = model.id
                if (model.id != selected) onPick(model.id)
                open = false
                expanded = false
            }
            when (val options = ModelPickerOptions.make(models ?: emptyList(), selected, purpose, expanded)) {
                is ModelPickerOptions.Flat -> {
                    options.models.forEach { ModelRow(it, selected, purpose, ::pick) }
                    if (options.more) {
                        DropdownMenuItem(
                            text = { Text("More models…", style = LooreType.sans(14f, FontWeight.Normal), color = c.textSecondary) },
                            onClick = { expanded = true },
                        )
                    }
                }
                is ModelPickerOptions.Grouped -> options.groups.forEach { group ->
                    Text(group.label, style = LooreType.serif(16f, FontWeight.Normal), color = c.accent,
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp))
                    group.models.forEach { ModelRow(it, selected, purpose, ::pick) }
                }
            }
        }
    }
}

@Composable
private fun ModelRow(model: ModelInfo, selected: String?, purpose: ModelPurpose, onPick: (ModelInfo) -> Unit) {
    val c = Loore.colors
    DropdownMenuItem(
        text = {
            Text(
                model.displayName(purpose) + if (model.id == selected) "  ✓" else "",
                style = LooreType.sans(14f, FontWeight.Normal),
                color = if (model.id == selected) c.textPrimary else c.textSecondary,
            )
        },
        onClick = { onPick(model) },
    )
}
