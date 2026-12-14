package org.loore.app

import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.log.LogScreen
import org.loore.app.feature.more.MoreScreen
import org.loore.app.state.SessionModels
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.ThemeManager

/**
 * The Log's plus (Peter, 2026-12-11): there for everyone, labelled "Write new
 * entry"; it opens Write New Entry, without the privacy, AI usage, Agentic
 * Reply and Auto-generate controls when craft mode is off. More no longer
 * lists Write new entry. Nothing here reaches a server.
 */
@RunWith(AndroidJUnit4::class)
class LogPlusTest {
    @get:Rule
    val compose = createComposeRule()

    private fun app(craftMode: Boolean, privacy: PrivacyLevel = PrivacyLevel.PRIVATE): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(
                CurrentUser(
                    id = 5, approved = true, termsUpToDate = true, craftMode = craftMode,
                    defaultAIUsage = AIUsage.CHAT, defaultPrivacyLevel = privacy,
                ),
            )
        }
    }

    private fun showLog(app: AppState, models: SessionModels) {
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { LogScreen(app, models.log, models, onOpenNode = {}) }
        }
    }

    private fun label(text: String) = SemanticsMatcher.expectValue(SemanticsProperties.ContentDescription, listOf(text))

    @Test
    fun withoutCraftModeThePlusOpensTheFormWithoutItsFourControls() {
        val app = app(craftMode = false)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.search").assert(label("Search"))
        compose.onNodeWithTag("log.write").assert(label("Write new entry")).performClick()

        compose.onNodeWithTag("sheet.Write New Entry").assertExists()
        compose.onNodeWithTag("nodeForm.text.new").assertExists()
        compose.onNodeWithTag("nodeForm.send.new").assertExists()
        compose.onNodeWithTag("privacy.select").assertDoesNotExist()
        compose.onNodeWithTag("aiUsage.select").assertDoesNotExist()
        compose.onNodeWithText("Agentic Reply").assertDoesNotExist()
        compose.onNodeWithText("Auto-generate").assertDoesNotExist()
        models.close()
    }

    @Test
    fun withCraftModeThePlusOpensTheFullForm() {
        val app = app(craftMode = true)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.write").assert(label("Write new entry")).performClick()

        compose.onNodeWithTag("sheet.Write New Entry").assertExists()
        compose.onNodeWithTag("privacy.select").assertExists()
        compose.onNodeWithTag("aiUsage.select").assertExists()
        compose.onNodeWithText("Agentic Reply").assertExists()
        compose.onNodeWithText("Auto-generate").assertExists()
        models.close()
    }

    @Test
    fun moreNoLongerListsWriteNewEntry() {
        val app = app(craftMode = true)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { MoreScreen(app, ThemeManager(InMemoryPrefs())) }
        }
        compose.onNodeWithTag("more.export").assertExists()
        compose.onNodeWithTag("more.prompts").assertExists()
        compose.onNodeWithTag("more.writeNewEntry").assertDoesNotExist()
        compose.onNodeWithText("Write new entry").assertDoesNotExist()
    }

    /** Found on the emulator: More's Craft mode switch stayed on after turning it off, until More was shown again. */
    @Test
    fun turningCraftModeOffInMoreFlipsTheSwitchAtOnce() {
        val app = app(craftMode = true)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { MoreScreen(app, ThemeManager(InMemoryPrefs())) }
        }
        compose.onNodeWithTag("more.craftMode").assert(state("On")).performClick()
        compose.waitUntil(3_000) { app.user.value?.craftMode == false }
        compose.onNodeWithTag("more.craftMode").assert(state("Off"))
        compose.onNodeWithTag("more.export").assertDoesNotExist()
        compose.onNodeWithTag("more.prompts").assertDoesNotExist()
    }

    /** Peter, 2026-12-11: without craft mode, a public entry says so near Send; a private one says nothing. */
    @Test
    fun withoutCraftModeAPublicEntrySaysSoAboveSend() {
        val app = app(craftMode = false, privacy = PrivacyLevel.PUBLIC)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.write").performClick()
        compose.onNodeWithTag("nodeForm.privacyNotice").assertTextEquals("This entry will be public.")
        // A public entry gets no automatic reply: no reply line (2026-12-14).
        compose.onNodeWithTag("nodeForm.replyNotice").assertDoesNotExist()
        models.close()
    }

    @Test
    fun withoutCraftModeAPrivateEntrySaysNothing() {
        val app = app(craftMode = false)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.write").performClick()
        compose.onNodeWithTag("nodeForm.send.new").assertExists()
        compose.onNodeWithTag("nodeForm.privacyNotice").assertDoesNotExist()
        models.close()
    }

    /** The first-visit stories (2026-12-14, the web's PR 910): Send will make Loore reply, and the form says so. */
    @Test
    fun withoutCraftModeAnAutomaticReplyIsSaidAboveSend() {
        val app = app(craftMode = false)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.write").performClick()
        compose.onNodeWithTag("nodeForm.replyNotice").assertTextEquals("Loore will reply to this entry.")
        models.close()
    }

    /** With craft mode the Auto-generate toggle says it: no extra line. */
    @Test
    fun withCraftModeTheToggleSaysItInstead() {
        val app = app(craftMode = true)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.write").performClick()
        compose.onNodeWithTag("nodeForm.send.new").assertExists()
        compose.onNodeWithTag("nodeForm.replyNotice").assertDoesNotExist()
        models.close()
    }

    /** As on the web and the iPhone: Circles is listed but cannot be picked (a new entry cannot be sent as Circles). */
    @Test
    fun withCraftModeCirclesIsListedButNotSelectable() {
        val app = app(craftMode = true)
        val models = SessionModels(app)
        showLog(app, models)
        compose.onNodeWithTag("log.write").performClick()
        compose.onNodeWithTag("privacy.select").performClick()
        compose.onNodeWithText("Circles", substring = true).assertIsNotEnabled()
        compose.onNodeWithText("Public · Anyone can see this", substring = true).assertIsEnabled()
        models.close()
    }

    private fun state(text: String) = SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, text)
}
