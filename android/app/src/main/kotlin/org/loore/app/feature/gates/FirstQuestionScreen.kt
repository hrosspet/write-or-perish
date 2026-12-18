package org.loore.app.feature.gates

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import org.loore.app.audio.AudioCenter
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.account.AccountScreen
import org.loore.app.navigation.BackRow
import org.loore.core.feature.FirstQuestionModel
import org.loore.core.feature.LookingForTweets
import org.loore.core.feature.PrefillText
import org.loore.core.model.FirstQuestionText
import org.loore.core.state.AppState

/**
 * The question Loore prepares for a person who signed up without an
 * invitation, once their free period runs (PR 883; port of the iPhone's
 * `FirstQuestionView`, the web's `/first-reflection`). The root screen shows
 * it in place of the app while the server says the question is pending.
 * "Answer by voice" / "Answer in text" open the thread on the app's own Voice
 * or thread screen; "Not now" skips it for good. Account, sign-out and the
 * data download stay on it (deletion is in Account).
 *
 * Before the question (A.202, PR 918): the question about the person's public
 * tweets when Loore knows it has them, "Looking for your public tweets…" while
 * it looks, and after a Yes the wait until the material is in; Account and
 * Sign out stay on those steps too.
 */
@Composable
fun FirstQuestionScreen(app: AppState, audio: AudioCenter?) {
    val c = Loore.colors
    val user by app.user.collectAsState()
    var showsAccount by rememberSaveable { mutableStateOf(false) }
    if (showsAccount) {
        // Account over the question, as the iPhone pushes it; Back returns here.
        BackHandler { showsAccount = false }
        Column(Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding()) {
            BackRow(onBack = { showsAccount = false })
            androidx.compose.foundation.layout.Box(Modifier.weight(1f)) { AccountScreen(app, onSwitchEnvironment = null) }
        }
        return
    }
    val u = user
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().verticalScroll(rememberScrollState()).testTag("firstQuestion"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().padding(horizontal = LooreSpacing.lg, vertical = 72.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            when {
                FirstQuestionModel.prefillFirst(u) -> {
                    PrefillConsentCard(app, inFlow = true, onDone = {})
                    WayOut(app, onAccount = { showsAccount = true }, tagPrefix = "prefill")
                }
                FirstQuestionModel.looking(u) -> {
                    Text(
                        PrefillText.LOOKING, style = LooreType.body, color = c.textSecondary, textAlign = TextAlign.Center,
                        modifier = Modifier.testTag("prefill.looking"),
                    )
                    LaunchedEffect(Unit) { LookingForTweets.run(app) }
                    WayOut(app, onAccount = { showsAccount = true }, tagPrefix = "prefill")
                }
                else -> QuestionContent(app, audio, onAccount = { showsAccount = true })
            }
        }
    }
}

/** The way out of the question about the tweets and of the wait (the web's Account page and Sign out stay open there too). */
@Composable
private fun WayOut(app: AppState, onAccount: () -> Unit, tagPrefix: String) {
    Column(Modifier.padding(top = 48.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(20.dp)) {
        LooreButton(FirstQuestionText.ACCOUNT, onAccount, kind = ButtonKind.LINK, modifier = Modifier.testTag("$tagPrefix.account"))
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.LINK, onClick = { signOut.request() }, modifier = Modifier.testTag("$tagPrefix.signOut"))
        org.loore.app.feature.account.SignOutDialog(signOut)
    }
}

@Composable
private fun QuestionContent(app: AppState, audio: AudioCenter?, onAccount: () -> Unit) {
    val c = Loore.colors
    val user by app.user.collectAsState()
    val model = org.loore.app.state.rememberKept("firstQuestion") { FirstQuestionModel(app) }
    val session = org.loore.app.state.rememberSessionScope()
    val scope = rememberCoroutineScope()
    val s by model.state.collectAsState()
    val question = user?.freePeriod?.question
    var playing by remember { mutableStateOf<Job?>(null) }
    // The question's audio stops when the screen goes (an answer opened the thread).
    DisposableEffect(audio) {
        onDispose {
            playing?.cancel()
            audio?.stopFirstQuestion()
        }
    }
    fun stopListening() {
        playing?.cancel()
        playing = null
        audio?.stopFirstQuestion()
    }
    PrefillText.afterWait(user?.startingPoint, user)?.let { line ->
        Text(
            line, style = LooreType.meta, color = c.textMuted, textAlign = TextAlign.Center,
            modifier = Modifier.padding(bottom = 24.dp).testTag("firstQuestion.afterWait"),
        )
    }
    Text(
        FirstQuestionText.EYEBROW.uppercase(), style = LooreType.eyebrow, color = c.accent,
        modifier = Modifier.padding(bottom = 20.dp),
    )
    Text(
        question?.text ?: "", style = LooreType.serif(28f).copy(lineHeight = 36.sp), color = c.textPrimary, textAlign = TextAlign.Center,
        modifier = Modifier.padding(bottom = 20.dp).semantics { heading() }.testTag("firstQuestion.question"),
    )
    if (question?.hasAudio == true && audio != null) {
        LooreButton(
            if (playing != null) FirstQuestionText.STOP_LISTENING else FirstQuestionText.LISTEN,
            {
                if (playing != null) {
                    stopListening()
                } else {
                    playing = scope.launch {
                        try {
                            audio.playFirstQuestion()
                        } finally {
                            playing = null
                        }
                    }
                }
            },
            kind = ButtonKind.LINK, modifier = Modifier.padding(bottom = 24.dp).testTag("firstQuestion.listen"),
        )
    }
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (user?.voiceModeEnabled == true) {
            LooreButton(
                if (s.busy == FirstQuestionModel.Busy.VOICE) "Opening…" else FirstQuestionText.ANSWER_BY_VOICE,
                {
                    stopListening()
                    session.launch { model.answer(byVoice = true) }
                },
                kind = ButtonKind.FILLED, enabled = s.busy == null, modifier = Modifier.testTag("firstQuestion.voice"),
            )
        }
        LooreButton(
            if (s.busy == FirstQuestionModel.Busy.TEXT) "Opening…" else FirstQuestionText.ANSWER_IN_TEXT,
            {
                stopListening()
                session.launch { model.answer(byVoice = false) }
            },
            kind = ButtonKind.FILLED, enabled = s.busy == null, modifier = Modifier.testTag("firstQuestion.text"),
        )
    }
    Text(
        FirstQuestionText.PRIVATE_NOTE, style = LooreType.meta, color = c.textMuted, textAlign = TextAlign.Center,
        modifier = Modifier.padding(top = 16.dp),
    )
    LooreButton(
        FirstQuestionText.NOT_NOW,
        {
            stopListening()
            session.launch { model.skip() }
        },
        kind = ButtonKind.LINK, enabled = s.busy == null, modifier = Modifier.padding(top = 20.dp).testTag("firstQuestion.notNow"),
    )
    s.error?.let {
        Text(it, style = LooreType.meta, color = c.error, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 12.dp).testTag("firstQuestion.error"))
    }
    Column(Modifier.padding(top = 48.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(20.dp)) {
        LooreButton(FirstQuestionText.ACCOUNT, onAccount, kind = ButtonKind.LINK, modifier = Modifier.testTag("firstQuestion.account"))
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.LINK, onClick = { signOut.request() }, modifier = Modifier.testTag("firstQuestion.signOut"))
        org.loore.app.feature.account.SignOutDialog(signOut)
        DownloadYourData(app)
    }
}
