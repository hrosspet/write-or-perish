package org.loore.app.feature.log

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/**
 * The person's two records, always in this order so the names keep their
 * places when moving between the pages: the Log (what they wrote) and
 * References (what they saved from elsewhere). Web `RecordsHeader`'s
 * `RECORDS` (Peter, 2026-12-09: References was too hidden for the Beta).
 */
enum class Records(val title: String, val tag: String) {
    LOG("Log", "records.log"),
    REFERENCES("References", "records.references"),
}

/**
 * The header of the Log and References (web `RecordsHeader`): both names
 * side by side, the current one as the page's heading with the accent rule
 * under it, the other one in the muted colour, which opens its page; on the
 * right [trailing] (Search and the plus), centred on the names. One
 * composable, so the two headers cannot drift apart. Below 300 dp of width
 * the names and their gap get smaller, as the web's below a 360 px phone, so
 * Search and the plus stay in the row. [info] goes right after the current
 * name: References' "?" (Peter, 2026-12-16: "the explanation should show
 * only when References are open"); the Log passes none, and its header is
 * as before.
 */
@Composable
fun RecordsHeader(
    app: AppState,
    current: Records,
    modifier: Modifier = Modifier,
    info: (@Composable () -> Unit)? = null,
    trailing: @Composable () -> Unit,
) {
    val c = Loore.colors
    val rule = c.accent.copy(alpha = 0.5f)
    // The rule hangs 10 dp below the current name (drawn, not laid out, so Search and the plus centre on
    // the names); this padding makes room for it.
    BoxWithConstraints(modifier.padding(bottom = 11.dp)) {
        val narrow = maxWidth < 300.dp
        val style = if (narrow) LooreType.serif(28f) else LooreType.pageTitle
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier.weight(1f),
                horizontalArrangement = Arrangement.spacedBy(if (narrow) 20.dp else 28.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Records.entries.forEach { r ->
                    if (r == current) {
                        val name = @Composable {
                            Text(
                                r.title, style = style, color = c.textPrimary, maxLines = 1, softWrap = false,
                                modifier = Modifier
                                    .drawBehind {
                                        // The rule runs the width of the current name.
                                        drawRect(rule, Offset(0f, size.height + 10.dp.toPx()), Size(size.width, 1.dp.toPx()))
                                    }
                                    .semantics { heading(); selected = true }
                                    .testTag(r.tag),
                            )
                        }
                        if (info == null) {
                            name()
                        } else {
                            // The plain "?" sits on the name's baseline, close after it, as a character would
                            // (web, iPhone; 2026-12-17, when it lost its ring).
                            Row {
                                Box(Modifier.alignByBaseline()) { name() }
                                Box(Modifier.alignByBaseline()) { info() }
                            }
                        }
                    } else {
                        Text(
                            r.title, style = style, color = c.textMuted, maxLines = 1, softWrap = false,
                            modifier = Modifier.clickable(role = Role.Button) { openRecords(app, r) }.testTag(r.tag),
                        )
                    }
                }
            }
            trailing()
        }
    }
}

/**
 * The other name of the header: References opens on the Log's own tab, with
 * a back arrow to the Log; the Log opens the Log tab at its root (from
 * References on the Log's tab, that is the Log it came from).
 */
fun openRecords(app: AppState, records: Records) = when (records) {
    Records.REFERENCES -> app.router.push(AppRoute.References())
    Records.LOG -> app.open(AppRoute.Log)
}
