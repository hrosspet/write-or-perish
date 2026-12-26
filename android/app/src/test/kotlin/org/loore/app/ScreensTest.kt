package org.loore.app

import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import android.view.KeyEvent
import android.view.View
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.feature.signin.SignInScreen
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.SignInModel
import org.loore.core.model.LogCard
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import java.time.Instant

/**
 * Compose screens under Robolectric (no emulator): the sign-in steps and a
 * Log card. These check structure and texts, not how the screens look.
 */
@RunWith(AndroidJUnit4::class)
class ScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private fun signInModel(): SignInModel {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        val app = AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope)
        return SignInModel(app, scope).also { apps[it] = app }
    }

    @Test
    fun signInStepsFromStartToEmailAndPaste() {
        val model = signInModel()
        val opened = mutableListOf<AppRoute>()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { SignInScreen(model, openRoute = { opened.add(it) }) }
        }
        // The first-visit stories (2026-12-14, the web's PR 910): a newcomer from a letter is not "back".
        compose.onNodeWithText("Sign in to Loore").assertIsDisplayed()
        compose.onNodeWithText("With X, or with a link sent to your email.").assertIsDisplayed()
        compose.onNodeWithText("Welcome back").assertDoesNotExist()

        // Under Sign in with X one line (Peter, 2026-12-15); the two notes are in the card it opens.
        compose.onNodeWithTag("signin.help").performScrollTo()
            .assertTextEquals("Trouble signing in?").assertHasClickAction()
        compose.onNodeWithText(SignInModel.X_NEW_ACCOUNT_NOTE).assertDoesNotExist()
        compose.onNodeWithText(SignInModel.X_PROVIDERS_NOTE).assertDoesNotExist()
        compose.onNodeWithTag("signin.help").performClick()
        compose.onNodeWithTag("signin.helpCard").assertIsDisplayed()
            .assertTextContains(
                "Sign in with X makes a new account unless your X is already connected to one. To add X to an email " +
                    "account, sign in with email, then use Connect X under Account.",
            )
            .assertTextContains("Signing in to X with Apple or Google does not work inside the app yet.")
        assertEquals(listOf(SignInModel.X_NEW_ACCOUNT_NOTE, SignInModel.X_PROVIDERS_NOTE), SignInModel.HELP_NOTES)
        // Back, pressed in the card's own window, closes it, and the screen is as before.
        val card = popupWindowRoot()
        compose.runOnUiThread {
            card.dispatchKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_BACK))
            card.dispatchKeyEvent(KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_BACK))
        }
        compose.onNodeWithTag("signin.helpCard").assertDoesNotExist()
        compose.onNodeWithTag("signin.help").assertIsDisplayed()

        // The card is taller by the X line: the test's small screen scrolls to what follows it.
        compose.onNodeWithTag("signin.email").performScrollTo().performClick()
        compose.onNodeWithText("EMAIL ADDRESS").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("signin.send").assertIsNotEnabled()
        compose.onNodeWithTag("signin.emailField").performTextInput("a@example.com")
        assertEquals("a@example.com", model.state.value.email)

        model.show(SignInModel.Step.PASTE)
        compose.onNodeWithText("PASTE THE LINK FROM THE EMAIL").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("signin.submitLink").assertIsNotEnabled()
        compose.onNodeWithText("Send me a new link").performScrollTo().assertIsDisplayed()

        compose.onNodeWithText("Vision").performScrollTo().performClick()
        assertEquals(listOf<AppRoute>(AppRoute.WebPage("/vision")), opened)
        // The web login card's "Terms & privacy" (#899): the public terms page, in the About links' sheet.
        compose.onNodeWithTag("signin.terms").performScrollTo().assertTextContains("Terms & privacy").performClick()
        assertEquals(AppRoute.WebPage("/terms"), opened.last())
    }

    @Test
    fun theTermsShowTheirTextAndTheAgreeButton() {
        val model = signInModel()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.gates.TermsScreen(modelApp(model), onLink = {}) }
        }
        compose.onNodeWithText("Terms of Service").assertIsDisplayed()
        compose.onNodeWithText("The short version").assertExists()
        compose.onNodeWithTag("terms.agree").assertExists()
    }

    @Test
    fun markdownBasicsRender() {
        val links = mutableListOf<String>()
        compose.setContent {
            LooreTheme(ThemeChoice.LIGHT) {
                org.loore.app.markdown.MarkdownView(
                    "# A heading\n\nOne line\nnext line with **strong** text.\n\n- first\n- second",
                    org.loore.app.markdown.MarkdownStyle.focal,
                    onLink = { links.add(it) },
                )
            }
        }
        compose.onNodeWithText("A heading").assertIsDisplayed()
        compose.onNodeWithText("One line\nnext line with strong text.").assertIsDisplayed()
        compose.onNodeWithText("first").assertIsDisplayed()
        compose.onNodeWithText("second").assertIsDisplayed()
    }

    /** Review finding 2: putting off the first poll keeps the answer typed into the second. */
    @Test
    fun aTypedPollAnswerSurvivesAnEarlierPollGoing() {
        val model = signInModel()
        val app = modelApp(model)
        val polls = listOf(
            org.loore.core.model.PendingPoll(id = 1, question = "First question?"),
            org.loore.core.model.PendingPoll(id = 2, question = "Second question?"),
        )
        val updates = org.loore.core.feature.UpdatesModel(
            org.loore.core.model.UpdatesPayload(polls = polls), app.api,
            CoroutineScope(SupervisorJob() + Dispatchers.Main),
        )
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                val items by updates.items.collectAsState()
                androidx.compose.foundation.layout.Column {
                    org.loore.app.feature.updates.UpdatesPolls(items.polls, app, updates)
                }
            }
        }
        compose.onAllNodesWithText("Write my own")[1].performClick()
        compose.onNode(hasSetTextAction()).performTextInput("my answer")
        compose.onAllNodesWithText("Later")[0].performClick()
        compose.onNodeWithText("First question?").assertDoesNotExist()
        compose.onNode(hasSetTextAction()).assertTextContains("my answer")
    }

    /** The writing form: Send waits for text; craft mode shows the selectors with the iPhone's words. */
    @Test
    fun theWritingFormSendsOnlyWithTextAndShowsItsSelectors() {
        val app = modelApp(signInModel())
        app.useForTesting(
            org.loore.core.model.CurrentUser(id = 5, approved = true, termsUpToDate = true, craftMode = true),
        )
        val models = org.loore.app.state.SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                androidx.compose.foundation.layout.Column {
                    org.loore.app.feature.write.NodeForm(
                        "test", org.loore.core.feature.NodeFormConfig(parentId = null), app, models, onSuccess = {},
                    )
                }
            }
        }
        compose.onNodeWithTag("nodeForm.send.new").assertIsNotEnabled()
        compose.onNodeWithTag("nodeForm.text.new").performTextInput("hello")
        compose.onNodeWithTag("nodeForm.send.new").assertIsEnabled()
        compose.onNodeWithTag("privacy.select").assertTextContains("Private · No other user can see this", substring = true)
        compose.onNodeWithTag("aiUsage.select").assertTextContains("Chat · AI can use for responses", substring = true)
        compose.onNodeWithText("This note is private. No other user can see it.").assertExists()
        models.close()
    }

    /** Circles off: the level's sentence is the one it had. On: it never says that no other user can see the note. */
    @Test
    fun theLevelCirclesSaysWhoCanReadTheNote() {
        val note = androidx.compose.runtime.mutableStateOf<String?>(null)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                org.loore.app.feature.write.PrivacySelector(
                    privacy = org.loore.core.model.PrivacyLevel.CIRCLES, aiUsage = org.loore.core.model.AIUsage.CHAT,
                    onPrivacy = {}, onAIUsage = {}, circlesNote = note.value,
                )
            }
        }
        compose.onNodeWithText("Circles is coming soon. Until then no other user can see this note.").assertExists()
        compose.runOnIdle { note.value = org.loore.core.model.CirclesWording.CHOSEN_PEOPLE }
        compose.onNodeWithText("The people you chose can see this note.").assertExists()
        compose.onNodeWithText("no other user can see", substring = true).assertDoesNotExist()
        compose.onNodeWithTag("privacy.select").assertTextContains("Circles · Shared with specific groups (coming soon)", substring = true)
    }

    /** A reply in a shared thread: who will see it in place of a level, and the question that names them before Send. */
    @Test
    fun aReplyInASharedThreadNamesItsReaders() {
        val app = modelApp(signInModel())
        app.useForTesting(
            org.loore.core.model.CurrentUser(
                id = 5, username = "tom", approved = true, termsUpToDate = true, craftMode = true, circlesEnabled = true,
            ),
        )
        val models = org.loore.app.state.SessionModels(app)
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                androidx.compose.foundation.layout.Column {
                    org.loore.app.feature.write.NodeForm(
                        "test",
                        org.loore.core.feature.NodeFormConfig(
                            parentId = 7, parentPrivacy = org.loore.core.model.PrivacyLevel.CIRCLES,
                            parentAudience = org.loore.core.model.NodeAudience(7, "anna", listOf("ben", "tom"), isEntry = true),
                        ),
                        app, models, onSuccess = {},
                    )
                }
            }
        }
        compose.onNodeWithTag("privacy.sharedThread")
            .assertTextContains("@anna and @ben will see it, with your name. No other user can.")
        compose.onNodeWithTag("privacy.select").assertDoesNotExist()
        compose.onNodeWithTag("nodeForm.text.new").performTextInput("Thank you.")
        compose.onNodeWithTag("nodeForm.send.new").performSemanticsAction(SemanticsActions.OnClick)
        compose.waitUntil(5_000) { compose.onAllNodesWithText("Send this reply?").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("@anna and @ben will see it, with your name.").assertExists()
        compose.onNodeWithText("Don't ask again in this thread").assertExists()
        models.close()
    }

    private val apps = mutableMapOf<SignInModel, AppState>()

    /** The app state behind a sign-in model made by [signInModel]. */
    private fun modelApp(model: SignInModel): AppState = apps.getValue(model)

    /**
     * The root view of the open Compose `Popup`'s own window (its PopupLayout),
     * which handles Back: the window list is the platform's (hidden API, read
     * by reflection; Robolectric runs the real class).
     */
    private fun popupWindowRoot(): View {
        val globalClass = Class.forName("android.view.WindowManagerGlobal")
        val global = globalClass.getMethod("getInstance").invoke(null)
        @Suppress("UNCHECKED_CAST")
        val names = globalClass.getMethod("getViewRootNames").invoke(global) as Array<String>
        val roots = names.map { globalClass.getMethod("getRootView", String::class.java).invoke(global, it) as View }
        return roots.last { it.javaClass.name.contains("PopupLayout") }
    }

    @Test
    fun aLogCardShowsItsTitleBodyFooterAndTags() {
        val card = LogCard(
            id = 7,
            preview = "# 2026-09-05 12:12:01 Voice note\nFirst line of the transcript.",
            username = "seowriter",
            childCount = 2,
            createdAt = Instant.parse("2026-09-12T07:05:00Z"),
            pinnedAt = Instant.parse("2026-09-13T07:05:00Z"),
            promptKey = "read_thread",
        )
        var opened = 0
        compose.setContent {
            LooreTheme(ThemeChoice.LIGHT) { BubbleCard(BubbleData.of(card), onOpen = { opened += 1 }) }
        }
        compose.onNodeWithText("2026-09-05 12:12:01 Voice note").assertIsDisplayed().performClick()
        compose.onNodeWithText("First line of the transcript.").assertIsDisplayed()
        compose.onNodeWithText("seowriter").assertIsDisplayed()
        compose.onNodeWithText("PINNED").assertIsDisplayed()
        compose.onNodeWithText("GLEAN").assertIsDisplayed()
        assertEquals(1, opened)
    }
}
