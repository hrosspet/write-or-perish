package org.loore.app.feature.updates

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.feature.PollModel
import org.loore.core.feature.UpdatesModel
import org.loore.core.model.ChangelogSection
import org.loore.core.model.PendingPoll
import org.loore.core.model.UpdateNotification
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/**
 * The Updates sheet (`UpdatesSheet.swift`), a modal bottom sheet: shown once
 * per launch when something is unread; closes itself when nothing is left.
 * In-app links close the sheet and open the route; outside links and pages for
 * the phone's browser open there and the sheet stays.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun UpdatesSheet(app: AppState, model: UpdatesModel, onClose: () -> Unit) {
    val c = Loore.colors
    val items by model.items.collectAsState()
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = !model.startsHalfHeight)
    LaunchedEffect(items.totalCount) { if (items.isEmpty) onClose() }

    fun closeAndOpen(link: String) {
        val route = AppRoute.parse(link, app.environment) ?: return
        if (route.opensOutside) {
            app.open(route)
            return
        }
        // At once: the sheet leaves with its own coroutine scope, so an opening
        // that waited in it for the sheet to go never happened (2026-12-22).
        onClose()
        app.open(route)
    }

    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheetState, containerColor = c.bgCard) {
        Column(
            Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .navigationBarsPadding()
                .padding(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 32.dp)
                .widthIn(max = 560.dp)
                .testTag("updates"),
        ) {
            Text("While you were away", style = LooreType.serif(26.4f, FontWeight.Normal), color = c.textPrimary,
                modifier = Modifier.padding(bottom = 4.dp).semantics { heading() })
            Text("What's new in Loore since your last visit.", style = LooreType.sans(12.5f), color = c.textMuted)
            items.notifications.forEach { n ->
                NotificationItem(n, model) { link ->
                    model.lookAtNotification(n)
                    closeAndOpen(link)
                }
            }
            UpdatesPolls(items.polls, app, model)
            items.changelog.forEach { section ->
                ChangelogItem(section, model) { link ->
                    val route = AppRoute.parse(link, app.environment)
                    if (route?.opensOutside == true) {
                        app.open(route)
                    } else {
                        model.followedChangelogLink(section)
                        closeAndOpen(link)
                    }
                }
            }
        }
    }
}

@Composable
private fun ItemContainer(content: @Composable () -> Unit) {
    Column(Modifier.padding(top = 20.dp)) {
        HairlineDivider(Modifier.padding(bottom = 20.dp))
        content()
    }
}

@Composable
private fun ItemEyebrow(text: String) {
    Text(text.uppercase(), style = LooreType.sans(11.5f).copy(letterSpacing = LooreType.tracking(0.9f, 11.5f)), color = Loore.colors.textMuted)
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ItemButtons(content: @Composable () -> Unit) {
    FlowRow(
        Modifier.fillMaxWidth().padding(top = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.End),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) { content() }
}

@Composable
private fun UpdatesButton(title: String, accent: Boolean = false, enabled: Boolean = true, onClick: () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.control)
    var m = Modifier.alpha(if (enabled) 1f else 0.5f)
    m = if (accent) m.background(c.accent, shape) else m.border(1.dp, c.border, shape)
    Text(
        title,
        style = LooreType.sans(13.6f, if (accent) FontWeight.Normal else FontWeight.Light),
        color = if (accent) c.bgDeep else c.textSecondary,
        modifier = m.clickable(enabled = enabled, role = Role.Button, onClick = onClick).padding(vertical = 8.dp, horizontal = 16.dp),
    )
}

@Composable
internal fun NotificationItem(n: UpdateNotification, model: UpdatesModel, onLook: (String) -> Unit) {
    val c = Loore.colors
    val eyebrow = UpdatesModel.eyebrows[n.type]
    ItemContainer {
        eyebrow?.let { ItemEyebrow(it) }
        UpdatesModel.stamp(n)?.let { ItemEyebrow(it) }
        Text(n.title, style = LooreType.serif(if (eyebrow == null) 22.4f else 20f, FontWeight.Normal), color = c.textPrimary, modifier = Modifier.padding(top = 6.dp))
        n.body?.takeIf { it.isNotEmpty() }?.let {
            Text(it, style = LooreType.sans(14.4f).copy(lineHeight = 22.sp), color = c.textSecondary, modifier = Modifier.padding(top = 14.dp))
        }
        ItemButtons {
            UpdatesButton("Later") { model.markNotification(n, "skip") }
            val lookFirst = UpdatesModel.looksFirst(n)
            val look = @Composable {
                n.link?.takeIf { it.isNotEmpty() }?.let { link -> UpdatesButton("Take a look", accent = lookFirst) { onLook(link) } }
            }
            if (!lookFirst) look()
            UpdatesButton("Got it", accent = !lookFirst) { model.markNotification(n, "read") }
            if (lookFirst) look()
        }
    }
}

@Composable
private fun ChangelogItem(section: ChangelogSection, model: UpdatesModel, onLink: (String) -> Unit) {
    val c = Loore.colors
    ItemContainer {
        section.date?.let { ItemEyebrow(it) }
        Text(section.title, style = LooreType.serif(22.4f, FontWeight.Normal), color = c.textPrimary, modifier = Modifier.padding(top = 6.dp))
        MarkdownView(section.body, MarkdownStyle.changelog.copy(fontSize = 14.4f), onLink, Modifier.padding(top = 14.dp))
        ItemButtons {
            UpdatesButton("Later") { model.markChangelog(section, "skip") }
            UpdatesButton("Got it", accent = true) { model.markChangelog(section, "read") }
        }
    }
}

/**
 * The polls, each keyed by its id: a poll answered or put off removes only
 * its own slot, so the next poll keeps its typed answer and a Send under way
 * (the iPhone's `ForEach` over identifiable polls).
 */
@Composable
internal fun UpdatesPolls(polls: List<PendingPoll>, app: AppState, model: UpdatesModel) {
    polls.forEach { poll -> key(poll.id) { PollItem(poll, app, model) } }
}

@Composable
private fun PollItem(poll: PendingPoll, app: AppState, updates: UpdatesModel) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    // Kept for the session: a typed answer survives a rotation (review 3, finding 1).
    val model = org.loore.app.state.rememberKept("poll/${poll.id}") { s -> PollModel(poll, app.api, s) { updates.pollLater(poll) } }
    DisposableEffect(model) {
        model.resume()
        onDispose { model.stop() }
    }
    val state by model.state.collectAsState()
    ItemContainer {
        ItemEyebrow("A question from the developer")
        Text(poll.question, style = LooreType.serif(20f, FontWeight.Normal), color = c.textPrimary, modifier = Modifier.padding(top = 6.dp))
        Note(
            "Answering is optional. If you ask for a draft, ${model.draftModel} will read ${model.draftSource} to write one for you to edit — and nothing is sent until you press Send.",
            Modifier.padding(top = 14.dp),
        )
        if (state.drafting) {
            Note(
                "${model.draftModel} is drafting an answer in the background — this can take a few minutes. You can close this and come back later.",
                Modifier.padding(top = 12.dp), c.accent,
            )
        }
        state.error?.let { Note(it, Modifier.padding(top = 12.dp), c.error) }
        if (state.writing && !state.drafting) {
            if (state.response?.generatedBy != null && state.response?.content == state.text) {
                Note(model.draftedByNote, Modifier.padding(top = 10.dp))
            }
            LooreTextField(
                value = state.text,
                onValueChange = model::setText,
                placeholder = "Your answer…",
                singleLine = false,
                maxLines = 12,
                modifier = Modifier.padding(top = 10.dp),
            )
        }
        ItemButtons {
            UpdatesButton("No thanks", enabled = !state.busy) { updates.declinePoll(poll) }
            UpdatesButton("Later", enabled = !state.busy) { updates.pollLater(poll) }
            if (!state.writing && !state.drafting) {
                UpdatesButton("Write my own", enabled = !state.busy) { model.writeOwn() }
                UpdatesButton("Draft with AI", accent = true, enabled = !state.busy) { model.requestDraft() }
            }
            if (state.writing && !state.drafting) {
                UpdatesButton("Send to developer", accent = true, enabled = state.text.isNotBlank() && !state.busy) { model.send() }
            }
        }
    }
}

@Composable
private fun Note(text: String, modifier: Modifier = Modifier, color: androidx.compose.ui.graphics.Color = Loore.colors.textMuted) {
    Text(text, style = LooreType.sans(12.5f).copy(lineHeight = 18.sp), color = color, modifier = modifier)
}
