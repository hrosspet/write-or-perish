package org.loore.app.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.launch
import org.loore.core.feature.LogModel
import org.loore.core.feature.SignInModel
import org.loore.core.state.AppState

/**
 * The screens' models for one sign-in session. They outlive configuration
 * changes (they belong to the process, not to an Activity) and end at
 * sign-out, so the next account starts with empty screens, as the iPhone's
 * screens start over.
 */
class SessionModels(val app: AppState) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    val signIn: SignInModel by lazy { SignInModel(app, scope) }

    /** The Log; reloads on `nodeCreated` and `logChanged`. */
    val log: LogModel by lazy {
        LogModel(app.api, scope).also { model ->
            scope.launch {
                merge(app.signals.nodeCreated.drop(1), app.signals.logChanged.drop(1)).collect { model.refresh() }
            }
        }
    }

    fun close() = scope.cancel()
}
