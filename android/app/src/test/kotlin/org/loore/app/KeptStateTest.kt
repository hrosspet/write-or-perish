package org.loore.app

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.workspace.TodoScreen
import org.loore.app.feature.workspace.WorkspaceNav
import org.loore.app.state.LocalSessionModels
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * Review 3, finding 1: an editor's text survives its screen leaving the
 * composition (a tab switch keeps only the selected tab's top screen) and a
 * configuration change, because its model is kept for the session.
 */
@RunWith(AndroidJUnit4::class)
class KeptStateTest {
    @get:Rule
    val compose = createComposeRule()

    private fun session(): SessionModels {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: the Todo's load fails and it offers "Create Todo".
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        app.useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true))
        return SessionModels(app)
    }

    @Test
    fun theTodoEditorsTextSurvivesATabSwitch() {
        val models = session()
        var shown by mutableStateOf(true)
        val nav = WorkspaceNav(WorkspaceDocument.Todo, emptyList(), onSelect = {}, onEdit = {}, onDelete = {})
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalSessionModels provides models) {
                    if (shown) TodoScreen(models.app, models.scope, nav, editRequested = false, onEditTaken = {}, onLink = {})
                }
            }
        }
        compose.waitUntil(5_000) { compose.onAllNodesWithTagExists("todo.create") }
        compose.onNodeWithTag("todo.create").performClick()
        compose.onNodeWithTag("todo.editor").performTextInput("- [ ] milk")
        shown = false // another tab: the screen leaves the composition
        compose.waitForIdle()
        shown = true
        compose.waitForIdle()
        compose.onNodeWithTag("todo.editor").assertTextContains("- [ ] milk")
        models.close()
    }

    @Test
    fun aKeptModelIsTheSameAcrossARecreatedScreen() {
        val models = session()
        val restore = StateRestorationTester(compose)
        val seen = mutableListOf<Any>()
        restore.setContent {
            CompositionLocalProvider(LocalSessionModels provides models) {
                seen += org.loore.app.state.rememberKept("probe") { Any() }
            }
        }
        restore.emulateSavedInstanceStateRestore()
        assertSame(seen.first(), seen.last())
        models.close()
    }

    /** While a page lies over Voice its route stays applied; a Voice page opened anew is a new conversation. */
    @Test
    fun aVoicePagesRouteIsKeptWhileItIsOnTheStack() {
        val models = session()
        val voice = AppRoute.Voice(resumeLLMId = 201)
        val opened = models.voiceRoute(AppTab.REFLECT, 1, voice)
        models.prune(mapOf(AppTab.REFLECT to listOf(AppRoute.Log, voice, AppRoute.Errand(7))))
        assertSame(opened, models.voiceRoute(AppTab.REFLECT, 1, voice))
        models.prune(mapOf(AppTab.REFLECT to listOf(AppRoute.Log)))
        assertNotSame(opened, models.voiceRoute(AppTab.REFLECT, 1, voice))
        models.close()
    }

    private fun androidx.compose.ui.test.junit4.ComposeContentTestRule.onAllNodesWithTagExists(tag: String): Boolean =
        onAllNodes(androidx.compose.ui.test.hasTestTag(tag)).fetchSemanticsNodes().isNotEmpty()
}
