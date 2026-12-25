package org.loore.app.feature.account

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import org.loore.core.state.AppState
import org.loore.core.state.SignOutQuestion

/**
 * A sign-out button's state (#763, the iPhone's `requestSignOut`): it signs
 * out at once, or, when this phone holds recorded audio or text the sign-out
 * would delete, holds the question until the person answers. The open question
 * survives a rotation.
 */
class SignOutRequest internal constructor(
    private val app: AppState,
    private val scope: CoroutineScope,
    /** The question's place among all of them; null: none is shown. */
    private val shown: MutableState<Int?>,
) {
    val question: SignOutQuestion? get() = shown.value?.let(SignOutQuestion.ALL::getOrNull)

    /** A sign-out button with no question of its own: asks only when something would go. */
    fun request(words: SignOutQuestion = SignOutQuestion.SIGN_OUT) {
        val ask = app.signOutQuestion(words)
        if (ask == null) scope.launch { app.signOut() } else show(ask)
    }

    /** A Logout that always asks (More): its plain question, or the question about what would go, in its words. */
    fun ask(words: SignOutQuestion = SignOutQuestion.LOG_OUT, plain: SignOutQuestion = SignOutQuestion.PLAIN_LOG_OUT) {
        show(app.signOutQuestion(words) ?: plain)
    }

    private fun show(question: SignOutQuestion) {
        shown.value = SignOutQuestion.ALL.indexOf(question)
    }

    fun confirm() {
        shown.value = null
        scope.launch { app.signOut() }
    }

    fun dismiss() {
        shown.value = null
    }
}

@Composable
fun rememberSignOutRequest(app: AppState): SignOutRequest {
    val scope = rememberCoroutineScope()
    val shown = rememberSaveable { mutableStateOf<Int?>(null) }
    return remember(app, shown) { SignOutRequest(app, scope, shown) }
}

/** The question, when one is open: the confirm button signs out (and deletes); the other keeps everything. */
@Composable
fun SignOutDialog(request: SignOutRequest) {
    val question = request.question ?: return
    val c = Loore.colors
    AlertDialog(
        onDismissRequest = request::dismiss,
        title = { Text(question.title, style = LooreType.dialogTitle, color = c.textPrimary) },
        text = question.message?.let { message -> { Text(message, style = LooreType.body, color = c.textSecondary) } },
        confirmButton = {
            TextButton(onClick = request::confirm, modifier = Modifier.testTag("signOutQuestion.confirm")) {
                Text(question.confirm, style = LooreType.button, color = c.error)
            }
        },
        dismissButton = {
            TextButton(onClick = request::dismiss, modifier = Modifier.testTag("signOutQuestion.cancel")) {
                Text(question.cancel, style = LooreType.button, color = c.textSecondary)
            }
        },
        containerColor = c.bgCard,
    )
}
