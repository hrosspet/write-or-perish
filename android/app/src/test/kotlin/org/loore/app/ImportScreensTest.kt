package org.loore.app

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.importdata.ClipperClipboard
import org.loore.app.feature.importdata.ImportDialogs
import org.loore.app.feature.importdata.ImportScreen
import org.loore.app.feature.importdata.NewTokenDialog
import org.loore.app.feature.importdata.importWorkRoot
import org.loore.app.feature.write.PrivacyOptions
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.ClipperTokenCopy
import org.loore.core.feature.ImportAnalysis
import org.loore.core.feature.ImportKind
import org.loore.core.feature.ImportModel
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.robolectric.shadows.ShadowLooper
import java.util.concurrent.TimeUnit

/** The Import page, its confirm dialog and the clipper token's copy, under Robolectric (structure and texts, not looks). */
@RunWith(AndroidJUnit4::class)
class ImportScreensTest {
    @get:Rule
    val compose = createComposeRule()

    private val context: Context get() = ApplicationProvider.getApplicationContext()

    private fun app(): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        // Pointed at a closed port: nothing here reaches a server.
        val api = ApiClient(AppEnvironment.PRODUCTION, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, defaultAIUsage = AIUsage.CHAT, externalContentEnabled = true))
        }
    }

    /** The Import page takes the person's own writing only (#870): the intro, the four importers, no reference cards. */
    @Test
    fun thePageOffersTheFourImportersOnly() {
        val app = app()
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportScreen(app) } }
        compose.onNodeWithText("Import Data").assertIsDisplayed()
        compose.onNodeWithTag("import.intro").assertTextContains(
            "Bring in what you wrote elsewhere: notes, journals, documents you wrote, your tweets and your conversations " +
                "with ChatGPT or Claude. Everything imported here becomes your entries, and Loore treats it as written by you " +
                "(in imported conversations, the AI's replies stay AI replies). For things written by someone else, use References.",
        )
        ImportKind.fileKinds.forEach { compose.onNodeWithTag("import.${it.raw}").assertExists().assertTextContains(it.buttonTitle) }
        compose.onNodeWithText("Import References").assertDoesNotExist()
        compose.onNodeWithTag("import.caCard").assertDoesNotExist()
        compose.onNodeWithTag("import.xCard").assertDoesNotExist()
    }

    /**
     * "Add from other sources" (#870; in "Save a reference" since 2026-12-16, which
     * `/references#x-bookmarks` opens at the X card): the Community Archive, X
     * bookmarks and the share sheet's card.
     */
    @Test
    fun theSourcesOfferTheReferenceCards() {
        val app = app()
        compose.setContent { LooreTheme(ThemeChoice.DARK) { org.loore.app.feature.references.ReferencesScreen(app, anchor = "x-bookmarks") } }
        compose.onNodeWithTag("saveReference").assertExists()
        compose.onNodeWithText("Import References").assertDoesNotExist()
        compose.onNodeWithTag("import.caCard").assertExists()
        compose.onNodeWithTag("import.xCard").assertExists()
        // No X status (the server is not reached): the JSON import is offered.
        compose.onNodeWithText("Direct sync isn't configured yet. You can still import a bookmarks JSON export:").assertExists()
        compose.onNodeWithTag("import.bookmarksJSON").assertExists()
        // External references on: how to save a page with the share sheet (in place of the clipper's card, #899).
        compose.onNodeWithTag("import.shareSheetCard").assertExists()
        compose.onNodeWithTag("import.clipperCard").assertDoesNotExist()
    }

    private fun analysis(kind: ImportKind, raw: String) = ImportAnalysis(kind, LooreJson.parseObject(raw))

    /** #677: the line in place of the privacy choice; the AI usage shown is the account's (#593). */
    @Test
    fun theTwitterConfirmDialogShowsTheCountsTheChoicesAndThePrivacyLine() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val state = ImportModel.State(
            analysis = analysis(ImportKind.TWITTER, """{"import_token":"t","total_tweets":12,"original_count":9,"reply_count":3,"total_tokens":120,"original_tokens":90}"""),
            aiUsage = AIUsage.CHAT,
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportDialogs(model, state) } }
        compose.onNodeWithText("Confirm Twitter Import").assertIsDisplayed()
        compose.onNodeWithText("Found 12 tweets (9 original, 3 replies)").assertExists()
        compose.onNodeWithText("Estimated tokens: 90 (9 tweets)").assertExists()
        compose.onNodeWithText("Include replies (3)").assertExists()
        compose.onNodeWithText("Import as separate top-level nodes (one node per tweet)").assertExists()
        compose.onNodeWithText("Order by modification date").assertDoesNotExist()
        compose.onNodeWithTag("privacy.note").assertTextContains(ImportModel.PRIVACY_NOTE)
        compose.onNodeWithTag("privacy.select").assertDoesNotExist()
        compose.onNodeWithText("PRIVACY LEVEL").assertDoesNotExist()
        compose.onNodeWithTag("aiUsage.select").assertTextContains("Chat · AI can use for responses", substring = true)
        compose.onNodeWithTag("import.confirm").assertTextContains("Confirm Import")
        compose.onNodeWithTag("import.cancel").assertExists()
    }

    /** One's own tweets from the Community Archive always include replies (Peter, 2026-12-18): no checkbox, every tweet counted. */
    @Test
    fun theOwnTweetsDialogHasNoIncludeRepliesAndCountsEveryTweet() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val state = ImportModel.State(
            analysis = analysis(
                ImportKind.COMMUNITY_ARCHIVE,
                """{"import_token":"t","handle":"ada","total_tweets":12,"original_count":9,"reply_count":3,""" +
                    """"total_tokens":120,"original_tokens":90,"new_count":12,"stopped":"end","replies_complete":true}""",
            ),
            aiUsage = AIUsage.CHAT,
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportDialogs(model, state) } }
        compose.onNodeWithText("Found 12 tweets of @ada in the Community Archive (9 original, 3 replies)").assertExists()
        compose.onNodeWithText("12 of them are not in Loore yet.").assertExists()
        compose.onNodeWithText("Estimated tokens: 120 (12 tweets)").assertExists()
        compose.onNodeWithText("Include replies (3)").assertDoesNotExist()
        compose.onNodeWithTag("import.includeReplies").assertDoesNotExist()
    }

    /** A zip of notes (web `ImportData`): its counts and the files left out; a PDF never reaches this dialog. */
    @Test
    fun aZipsConfirmDialogListsTheFilesLeftOut() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val state = ImportModel.State(
            analysis = analysis(
                ImportKind.MARKDOWN,
                """{"files":[{"name":"a.md"},{"name":"b.docx","source_format":"docx"}],"total_files":2,"total_size":16800,""" +
                    """"total_tokens":4200,"errors":[{"name":"c.doc","error":"Old Word."}]}""",
            ),
            aiUsage = AIUsage.CHAT,
        )
        compose.setContent { LooreTheme(ThemeChoice.LIGHT) { ImportDialogs(model, state) } }
        compose.onNodeWithTag("import.confirmDialog").assertExists()
        compose.onNodeWithText("Found 2 documents (16,800 bytes)").assertExists()
        compose.onNodeWithText("Estimated tokens: 4,200").assertExists()
        compose.onNodeWithText("These files could not be imported and are left out:").assertExists()
        compose.onNodeWithText("• c.doc: Old Word.").assertExists()
        compose.onNodeWithTag("import.pdfPages").assertDoesNotExist()
        compose.onNodeWithTag("import.pdfOwnWriting").assertDoesNotExist()
        compose.onNodeWithText("Order by creation date").assertExists()
        compose.onNodeWithTag("privacy.note").assertTextContains(ImportModel.PRIVACY_NOTE)
        compose.onNodeWithTag("aiUsage.select").assertTextContains("Chat · AI can use for responses", substring = true)
    }

    /** One document (Peter, 2026-12-15: "yes, number of tokens, privacy and AI usage"): the short dialog. */
    @Test
    fun aSingleDocumentsDialogShowsTokensPrivacyAndAIUsageOnly() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val one = analysis(
            ImportKind.MARKDOWN,
            """{"files":[{"name":"essay.pdf","source_format":"pdf","pages":6,"chapters":2}],"total_files":1,"total_size":16800,"total_tokens":4200}""",
        )
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) { ImportDialogs(model, ImportModel.State(analysis = one, singleDocument = true, aiUsage = AIUsage.CHAT)) }
        }
        compose.onNodeWithTag("import.confirmDialog").assertExists()
        compose.onNodeWithText("Estimated tokens: 4,200").assertExists()
        compose.onNodeWithTag("privacy.note").assertTextContains(ImportModel.PRIVACY_NOTE)
        compose.onNodeWithTag("aiUsage.select").assertTextContains("Chat · AI can use for responses", substring = true)
        compose.onNodeWithTag("import.confirm").assertTextContains("Confirm Import")
        compose.onNodeWithTag("import.cancel").assertExists()
        // Gone for one document.
        compose.onNodeWithText("Found 1 document (16,800 bytes)").assertDoesNotExist()
        compose.onNodeWithText("IMPORT TYPE").assertDoesNotExist()
        compose.onNodeWithText("DATE ORDERING").assertDoesNotExist()
        compose.onNodeWithText("Order by creation date").assertDoesNotExist()
        compose.onNodeWithTag("import.pdfOwnWriting").assertDoesNotExist()
    }

    /** One file's result: "Open the entry" (web: the result's link to it), and OK. */
    @Test
    fun theResultOfOneFileOffersItsEntry() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val one = org.loore.core.feature.ImportResult.from(LooreJson.parseObject("""{"created":1,"entry_id":41}"""))
        val several = org.loore.core.feature.ImportResult.from(LooreJson.parseObject("""{"created":3,"entry_id":null}"""))
        assertEquals(41, one.entryId)
        assertEquals(null, several.entryId)
        var result by mutableStateOf(one)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportDialogs(model, ImportModel.State(result = result)) } }
        compose.onNodeWithTag("import.openEntry").assertTextContains("Open the entry")
        compose.onNodeWithTag("import.ok").assertExists()
        result = several
        compose.waitForIdle()
        compose.onNodeWithTag("import.openEntry").assertDoesNotExist()
        compose.onNodeWithTag("import.ok").assertExists()
    }

    @Test
    fun aBusyMarkdownDialogShowsItsProgressAndCannotBeCancelled() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val state = ImportModel.State(
            analysis = analysis(ImportKind.MARKDOWN, """{"files":[],"total_files":2,"total_size":1200,"total_tokens":300}"""),
            stage = ImportModel.Stage.IMPORTING,
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportDialogs(model, state) } }
        compose.onNodeWithText("Found 2 documents (1,200 bytes)").assertExists()
        // The title stays; the button turns into the progress line.
        compose.onNodeWithTag("import.confirm").assertTextContains("Importing…", substring = true)
        compose.onNodeWithTag("import.cancel").assertIsNotEnabled()
        compose.onNodeWithText("Order by creation date").assertExists()
    }

    @Test
    fun theFinishedDialogShowsTheCountsTheNotesAndTheRebuildQuestion() {
        val app = app()
        val model = ImportModel(app, CoroutineScope(SupervisorJob() + Dispatchers.Main), importWorkRoot(context))
        val result = org.loore.core.feature.ImportResult.from(
            LooreJson.parseObject("""{"created":0,"updated":4,"ask_profile_rebuild":{"token":"t","entries":4}}"""),
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { ImportDialogs(model, ImportModel.State(result = result)) } }
        compose.onNodeWithText("Import Finished").assertIsDisplayed()
        compose.onNodeWithText("UPDATED").assertExists()
        compose.onNodeWithText("Updated items were already imported; their AI-usage setting now matches this import.").assertExists()
        compose.onNodeWithText("Rebuild your profile?").assertExists()
        compose.onNodeWithTag("import.rebuildYes").assertTextContains("Rebuild my profile")
        compose.onNodeWithTag("import.rebuildNo").assertTextContains("Keep my profile as it is")
        compose.onNodeWithTag("import.ok").assertExists()
    }

    /** Other screens still offer every level (the iPhone's `ImportPrivacyTests`). */
    @Test
    fun otherScreensStillOfferAllLevels() {
        assertEquals(listOf(PrivacyLevel.PRIVATE, PrivacyLevel.CIRCLES, PrivacyLevel.PUBLIC), PrivacyOptions.privacy.map { it.first })
    }

    private val clipboard: ClipboardManager get() = context.getSystemService(ClipboardManager::class.java)

    /** §3.31: the token is one plain-text item, marked sensitive so the clipboard preview hides it. */
    @Test
    fun theTokenIsCopiedAsOneSensitivePlainTextItem() {
        ClipperClipboard.copy(context, "loore_abc123")
        val clip = clipboard.primaryClip!!
        assertEquals(1, clip.itemCount)
        assertEquals("loore_abc123", clip.getItemAt(0).text.toString())
        assertTrue(clip.description.hasMimeType(ClipDescription.MIMETYPE_TEXT_PLAIN))
        assertTrue(clip.description.extras?.getBoolean(ClipDescription.EXTRA_IS_SENSITIVE) == true)
        assertEquals(ClipperTokenCopy.LABEL, clip.description.label)
    }

    @Test
    fun theCopyIsTakenOffAfterFiveMinutes() {
        ClipperClipboard.copy(context, "loore_abc123")
        ShadowLooper.idleMainLooper(4, TimeUnit.MINUTES)
        assertEquals("loore_abc123", clipboard.primaryClip?.getItemAt(0)?.text?.toString())
        ShadowLooper.idleMainLooper(61, TimeUnit.SECONDS)
        assertFalse(clipboard.primaryClip?.getItemAt(0)?.text?.toString() == "loore_abc123")
    }

    @Test
    fun aClipCopiedAfterTheTokenIsLeftAlone() {
        ClipperClipboard.copy(context, "loore_abc123")
        clipboard.setPrimaryClip(ClipData.newPlainText("note", "something else"))
        ShadowLooper.idleMainLooper(6, TimeUnit.MINUTES)
        assertEquals("something else", clipboard.primaryClip?.getItemAt(0)?.text?.toString())
    }

    @Test
    fun theTokenDialogCopiesOnATapAndSaysForHowLong() {
        var closed = false
        compose.setContent { LooreTheme(ThemeChoice.DARK) { NewTokenDialog("loore_xyz789", onClose = { closed = true }) } }
        compose.onNodeWithText("Your clipper token").assertIsDisplayed()
        compose.onNodeWithTag("token.copyLine").assertTextContains(ClipperTokenCopy.TAP_TO_COPY)
        compose.onNodeWithTag("token.copy").performClick()
        assertEquals("loore_xyz789", clipboard.primaryClip?.getItemAt(0)?.text?.toString())
        compose.onNodeWithTag("token.copyLine").assertTextContains(ClipperTokenCopy.COPIED_TEXT)
        compose.onNodeWithText("Done, I've saved it").performClick()
        assertTrue(closed)
    }
}
