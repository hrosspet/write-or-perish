package org.loore.app.feature.workspace

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreType
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.feature.ProfileModel
import org.loore.core.feature.ProfileTexts
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/**
 * The AI-written living profile (port of `ProfilePage.swift`): view, edit
 * (with the newer-version and regenerate-audio questions), version history,
 * and the background generation indicator. Listening aloud comes with audio
 * playback (a device step).
 */
@Composable
fun ProfileScreen(
    app: AppState,
    scope: CoroutineScope,
    nav: WorkspaceNav,
    editRequested: Boolean,
    onEditTaken: () -> Unit,
    onLink: (String) -> Unit,
) {
    val c = Loore.colors
    // Kept for the session: the edit, its base version and the open question survive a tab switch and a rotation.
    val model = org.loore.app.state.rememberKept("profile") { ProfileModel(app) }
    val s by model.state.collectAsState()
    val user by app.user.collectAsState()
    val progress by app.profileWatcher.progress.collectAsState()
    var generating by remember { mutableStateOf(false) }
    var failMessage by remember { mutableStateOf("") }
    var showHistory by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    val runningFlag = user?.let { it.profileGenerationTaskId != null || it.profileBatchPending || it.profileMergePending } == true
    LaunchedEffect(model) { model.fetchProfile() }
    LaunchedEffect(runningFlag) { if (runningFlag) generating = true }
    LaunchedEffect(model) {
        app.profileWatcher.doneCount.drop(1).collect {
            generating = false
            model.fetchProfile()
        }
    }
    LaunchedEffect(progress) {
        val p = progress ?: return@LaunchedEffect
        if (p.running) {
            generating = true
            if (p.latestProfileId != null && p.latestProfileId != model.state.value.profile?.id) model.fetchProfile()
            return@LaunchedEffect
        }
        if (p.status == "failed" || p.status == "stalled") {
            failMessage = if (p.status == "failed") "Generation failed" else "Generation stopped before finishing"
            delay(5_000)
            failMessage = ""
        }
    }
    // Edit chosen in the Profile bubble's menu (#603): the form, once the profile has loaded.
    LaunchedEffect(editRequested, s.loading) {
        if (editRequested && !s.loading) {
            onEditTaken()
            if (!model.state.value.editing) model.startEditing()
        }
    }
    fun save() {
        scope.launch { model.save() }
    }
    WorkspaceScroll(nav, tag = "profile") {
        if (s.loading) return@WorkspaceScroll
        val profile = s.profile
        DocTitleRow("Profile") {
            if (profile != null) {
                // Listen (§3.20): with Voice mode, as on the iPhone. Stored speech plays whatever the
                // AI usage; the version's or the account's None stops only new speech (Peter, 2026-12-14).
                val listener = app.user.collectAsState().value
                org.loore.app.feature.listen.SpeakerButton(
                    org.loore.core.audio.ListenTarget.Profile(profile.id), profile.content,
                    voiceMode = listener?.voiceModeEnabled == true, aiUsage = profile.aiUsage,
                    accountAIUsage = listener?.defaultAIUsage, hasTTS = profile.hasTTS,
                )
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    VersionChip("v${s.versionNumber ?: ""} · ${LooreDateFormat.date(profile.createdAt)}", tag = "profile.version") {
                        if (s.editing) save() else model.startEditing()
                    }
                    HistoryLink { showHistory = true }
                }
            }
            if (generating || failMessage.isNotEmpty()) {
                PulsingText(
                    if (failMessage.isNotEmpty()) failMessage else ProfileTexts.progressLabel(progress),
                    color = if (failMessage.isEmpty()) c.accent else c.textMuted,
                    pulsing = failMessage.isEmpty(),
                )
            }
        }
        if (profile != null) {
            DocMetaLine(ProfileTexts.metaLine(profile))
            ProfileTexts.waitingLine(profile)?.let { DocStatusLine(it, tag = "profile.editsWaiting") }
        }
        DocDivider()
        when {
            s.editing -> {
                DocEditor(s.content, model::setContent, placeholder = "", tag = "profile.editor")
                DocEditButtons(s.saving, onSave = { save() }, onCancel = model::cancel)
            }
            profile != null -> MarkdownView(profile.content, MarkdownStyle.profile, onLink)
            else -> Column(
                Modifier.fillMaxWidth().padding(vertical = 40.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                for (line in EMPTY_LINES) Text(line, style = LooreType.sans(14.4f), color = c.textSecondary, textAlign = TextAlign.Center)
                LooreButton("Write Profile", model::startEditing, kind = ButtonKind.FILLED, modifier = Modifier.testTag("profile.write"))
            }
        }
    }
    when (s.question) {
        ProfileModel.Question.REGENERATE_TTS -> LooreDialog("Regenerate audio?", model::dismissQuestion) {
            DialogBodyText("This entry has generated audio that won't match your edits. Keep the existing audio, or regenerate it (it'll be created fresh the next time you play it).")
            ChoiceButton("Regenerate audio", "Removes the outdated audio; new audio is generated on next play.", accent = true) {
                model.dismissQuestion()
                scope.launch { model.save(regenerateTts = true) }
            }
            ChoiceButton("Keep existing audio", "Saves your edits; the current audio stays as-is.") {
                model.dismissQuestion()
                scope.launch { model.save(regenerateTts = false) }
            }
            ChoiceButton("Cancel", onClick = model::dismissQuestion)
        }
        ProfileModel.Question.NEWER_VERSION -> LooreDialog("A new version arrived", model::dismissQuestion) {
            DialogBodyText("A new version of your profile was generated while you were editing. Saving now would replace it.")
            ChoiceButton("Save mine as a new version", "The generated version stays in history; yours becomes the latest.", accent = true) {
                scope.launch { model.saveAsNew() }
            }
            ChoiceButton("Discard my edit", "Shows the new version.", onClick = model::discardEdit)
            ChoiceButton("Keep editing", onClick = model::dismissQuestion)
        }
        null -> {}
    }
    if (showHistory) {
        val source = remember(app) { ProfileModel.historySource(app) }
        VersionHistorySheet(app, source, onClose = { showHistory = false }, onReverted = { scope.launch { model.fetchProfile() } })
    }
}

private val EMPTY_LINES = listOf(
    "Your profile is a living document the AI writes about you as you use Loore — what you're working on, what you care about, how you've changed.",
    "It's the first of your artifacts — the row above: documents you and the AI keep together. Todo and Intentions hold what you mean to do; Memory holds what the AI has learned. They start empty and fill in as you write and talk.",
    "There's nothing to set up. Start writing, and this page will follow — or write the first version yourself.",
)

/** The pulsing accent line (web `animation: pulse 2s ease-in-out infinite`). */
@Composable
fun PulsingText(text: String, color: Color, pulsing: Boolean = true) {
    val alpha = if (pulsing) {
        val transition = rememberInfiniteTransition(label = "pulse")
        transition.animateFloat(1f, 0.4f, infiniteRepeatable(tween(1000), RepeatMode.Reverse), label = "pulseAlpha").value
    } else {
        1f
    }
    Text(text, style = LooreType.sans(13.6f), color = color, modifier = Modifier.alpha(alpha).testTag("profile.progress"))
}
