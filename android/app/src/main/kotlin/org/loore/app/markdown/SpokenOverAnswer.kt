package org.loore.app.markdown

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.isTraversalGroup
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import org.loore.core.model.SpokenOver

/**
 * An answer the person spoke over (the web's `InterruptedAnswer`). What was said stands as
 * any answer does. Below it the rest, which was never part of the conversation: a line that
 * says so, then the text, dimmer and a little indented, whole. TalkBack meets the line as a
 * heading. Both parts are texts of their own, so nothing in them is ticked.
 */
@Composable
fun SpokenOverAnswer(parts: SpokenOver, gap: Dp = 17.6.dp, text: @Composable (markdown: String, isNeverSaid: Boolean) -> Unit) {
    CompositionLocalProvider(LocalTaskToggle provides null) {
        Column {
            if (parts.said.isNotEmpty()) text(parts.said, false)
            Column(
                Modifier.padding(start = 20.dp, top = if (parts.said.isEmpty()) 0.dp else gap)
                    .semantics { isTraversalGroup = true }.testTag("answer.neverSaid"),
            ) {
                Text(
                    parts.line,
                    style = LooreType.sans(14.1f, FontWeight.Light, italic = true),
                    color = Loore.colors.textNeverSaid,
                    modifier = Modifier.padding(bottom = 9.6.dp).semantics { heading() },
                )
                text(parts.rest, true)
            }
        }
    }
}
