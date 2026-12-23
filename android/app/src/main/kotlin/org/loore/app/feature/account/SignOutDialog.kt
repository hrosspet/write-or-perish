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
 * out at once, or, when this phone holds recorded audio the sign-out would
 * delete, holds the question until the person answers. The open question
 * survives a rotation.
 */
class SignOutRequest internal constructor(
    private val app: AppState,
    private val scope: CoroutineScope,
    private val shown: MutableState<String?>,
) {
    /** The question shown now; null: none. */
    val question: SignOutQuestion? get() = shown.value?.let(KEYS::get)

    /** A sign-out button with no question of its own: asks only when audio would go. */
    fun request(words: SignOutQuestion = SignOutQuestion.SIGN_OUT) {
        val ask = app.signOutQuestion(words)
        if (ask == null) scope.launch { app.signOut() } else shown.value = keyOf(ask)
    }

    /** A Logout that always asks (More): its plain question, or the audio question in its words. */
    fun ask(words: SignOutQuestion = SignOutQuestion.LOG_OUT, plain: SignOutQuestion = SignOutQuestion.PLAIN_LOG_OUT) {
        shown.value = keyOf(app.signOutQuestion(words) ?: plain)
    }

    fun confirm() {
        shown.value = null
        scope.launch { app.signOut() }
    }

    fun dismiss() {
        shown.value = null
    }

    private companion object {
        val KEYS = mapOf(
            "signOut" to SignOutQuestion.SIGN_OUT,
            "everyAccount" to SignOutQuestion.EVERY_ACCOUNT,
            "logOut" to SignOutQuestion.LOG_OUT,
            "whileRecording" to SignOutQuestion.WHILE_RECORDING,
            "plainLogOut" to SignOutQuestion.PLAIN_LOG_OUT,
        )

        fun keyOf(q: SignOutQuestion): String = KEYS.entries.first { it.value == q }.key
    }
}

@Composable
fun rememberSignOutRequest(app: AppState): SignOutRequest {
    val scope = rememberCoroutineScope()
    val shown = rememberSaveable { mutableStateOf<String?>(null) }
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
