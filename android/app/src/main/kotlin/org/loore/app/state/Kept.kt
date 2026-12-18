package org.loore.app.state

import androidx.compose.runtime.Composable
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.staticCompositionLocalOf
import kotlinx.coroutines.CoroutineScope

/** The sign-in session's models, provided by the root screen. */
val LocalSessionModels = staticCompositionLocalOf<SessionModels?> { null }

/**
 * A screen model kept for the sign-in session under [key] (`SessionModels.keep`),
 * made with the session's scope, so what it holds (typed text, a base version,
 * an open question) survives a tab switch and a configuration change. Outside
 * a session (tests, previews) it lives as long as the composable.
 */
/**
 * A screen's value that no `Bundle` can hold (a dialog's target card, a
 * document), kept for the session under [key] like [rememberKept].
 */
@Composable
fun <T> rememberKeptState(key: String, initial: () -> T): MutableState<T> {
    val models = LocalSessionModels.current
    return remember(models, key) {
        models?.keep(key) { mutableStateOf(initial()) } ?: mutableStateOf(initial())
    }
}

@Composable
fun <T : Any> rememberKept(key: String, make: (CoroutineScope) -> T): T {
    val models = LocalSessionModels.current
    val local = rememberCoroutineScope()
    return remember(models, key) {
        if (models != null) models.keep(key) { make(models.scope) } else make(local)
    }
}

/**
 * The session's scope (outlives the screen): for requests whose answer must
 * apply even when the screen is made again meanwhile (a rotation, a theme
 * change), as the deletions and the Account settings' saves. Without session
 * models (previews), the composition's own.
 */
@Composable
fun rememberSessionScope(): CoroutineScope {
    val models = LocalSessionModels.current
    val local = rememberCoroutineScope()
    return models?.scope ?: local
}
