package org.loore.app.feature.importdata

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.geometry.Offset
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.state.rememberKept
import org.loore.app.state.rememberKeptState
import kotlinx.coroutines.flow.drop
import org.loore.core.feature.ImportFiles
import org.loore.core.feature.ImportKind
import org.loore.core.feature.OwnTweets
import org.loore.core.feature.ReferencesCopy
import org.loore.core.feature.ImportModel
import org.loore.core.feature.ImportReferencesModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import java.io.File
import java.io.IOException
import java.io.InputStream

/** `cacheDir/import`: each import's copied and extracted files, deleted when it ends, at launch and at sign-out. */
fun importWorkRoot(context: Context): File = File(context.cacheDir, ImportFiles.DIR)

/**
 * What the Storage Access Framework gave: how to read it, its name, and its
 * modification time (milliseconds since 1970 UTC) when the provider has one.
 */
internal class PickedFile(val open: () -> InputStream, val name: String?, val lastModified: Long? = null)

internal fun pickedFile(context: Context, uri: Uri): PickedFile {
    val resolver = context.applicationContext.contentResolver
    val name = runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
    }.getOrNull()
    // Asked on its own: a provider without the column must not lose the name (web `File.lastModified`).
    val lastModified = runCatching {
        resolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_LAST_MODIFIED), null, null, null)?.use { c ->
            if (c.moveToFirst() && !c.isNull(0)) c.getLong(0).takeIf { it > 0 } else null
        }
    }.getOrNull()
    return PickedFile({ resolver.openInputStream(uri) ?: throw IOException("the picked file could not be opened") }, name, lastModified)
}


/**
 * Import (port of `ImportView`, web `ImportPage`, §3.31): the person's own
 * writing only (Peter, 2026-12-10). What someone else wrote is saved on
 * References ("Add from other sources", #870). [anchor] `own-tweets` (the
 * Community Archive card's "Import as entries") scrolls to that card.
 */
@Composable
fun ImportScreen(app: AppState, anchor: String? = null) {
    val c = Loore.colors
    val scroll = rememberScrollState()
    // The scrolled content and the own tweets card, as laid out (read once, when the scroll runs).
    val placed = remember { arrayOfNulls<LayoutCoordinates>(2) }
    // Once per visit, not again after a rotation.
    var scrolled by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(anchor) {
        if (anchor != "own-tweets" || scrolled) return@LaunchedEffect
        delay(500)
        val content = placed[0]
        val card = placed[1]
        if (content == null || card == null || !content.isAttached || !card.isAttached) return@LaunchedEffect
        scroll.animateScrollTo(content.localPositionOf(card, Offset.Zero).y.toInt())
        scrolled = true
    }
    Box(Modifier.fillMaxSize().background(c.bgDeep), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier.widthIn(max = 600.dp).fillMaxWidth().verticalScroll(scroll)
                .onGloballyPositioned { placed[0] = it }
                .padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp)
                .testTag("import"),
        ) {
            Text("Import Data", style = LooreType.serif(22.4f), color = c.textPrimary,
                modifier = Modifier.padding(bottom = 12.8.dp).semantics { heading() })
            // What this page is for, and where what someone else wrote goes (web `ImportPage`).
            LinkedHelp(
                ReferencesCopy.IMPORT_INTRO_LEAD, ReferencesCopy.IMPORT_INTRO_LINK, ReferencesCopy.IMPORT_INTRO_TAIL,
                "import.intro", onLink = { app.open(AppRoute.References()) }, bottom = 24,
            )
            // Your tweets from the Community Archive (A.184), above the file importers.
            Box(Modifier.onGloballyPositioned { placed[1] = it }) {
                OwnTweetsOffer(app, onReferencesSources = { app.open(AppRoute.References("sources")) })
            }
            ImportDataSection(app)
        }
    }
}

/**
 * The four archive importers with their dialogs (port of `ImportDataSection`):
 * the file picker, the reading, extracting and analyzing stages, the confirm
 * dialog with the AI usage (privacy fixed to private), the deleted-content
 * question and "Import Finished".
 */
@Composable
fun ImportDataSection(app: AppState) {
    val c = Loore.colors
    val context = LocalContext.current
    val workRoot = remember(context) { importWorkRoot(context) }
    val model = rememberKept("import") { scope -> ImportModel(app, scope, workRoot) }
    val s by model.state.collectAsState()
    // The importer whose picker is open, also after Android ended the process meanwhile.
    var pickingKind by rememberSaveable { mutableStateOf<String?>(null) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val kind = model.pickerFinished(uri != null) ?: ImportKind.from(pickingKind).takeIf { uri != null }
        pickingKind = null
        if (uri == null || kind == null) return@rememberLauncherForActivityResult
        val file = pickedFile(context, uri)
        model.launch { picked(file.open, file.name, kind, file.lastModified) }
    }
    Column(verticalArrangement = Arrangement.spacedBy(9.6.dp)) {
        s.error?.let {
            Text(it, style = LooreType.sans(13.6f), color = c.accent, modifier = Modifier.testTag("import.error"))
        }
        if (s.busy && s.analysis == null) {
            Row(
                Modifier.fillMaxWidth().padding(vertical = 14.dp).testTag("import.stage"),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CircularProgressIndicator(Modifier.size(14.dp), color = c.textSecondary, strokeWidth = 1.5.dp)
                Text(s.stage?.label ?: "Working…", style = LooreType.sans(14.7f), color = c.textSecondary)
            }
        } else {
            ImportKind.fileKinds.forEach { kind ->
                // No picker opens while "Fetch my tweets" runs (A.184).
                val enabled = s.fileImportersEnabled
                Text(
                    kind.buttonTitle,
                    style = LooreType.sans(14.7f),
                    color = c.textSecondary,
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                    modifier = Modifier.fillMaxWidth()
                        .alpha(if (enabled) 1f else 0.6f)
                        .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small))
                        .clickable(role = Role.Button, enabled = enabled) {
                            if (!model.openPicker(kind)) return@clickable
                            pickingKind = kind.raw
                            try {
                                picker.launch(kind.pickerTypes)
                            } catch (e: android.content.ActivityNotFoundException) {
                                model.pickerFinished(false)
                                pickingKind = null
                            }
                        }
                        .padding(vertical = 14.dp, horizontal = 20.dp)
                        .testTag("import.${kind.raw}"),
                )
            }
        }
    }
    // The PDF sentence's "References": nothing imported, the dialog closed, Save a reference at its PDF part.
    ImportDialogs(model, s, onReferencesPdf = {
        if (model.leaveForReferences()) app.open(AppRoute.References("pdf"))
    })
}

/** The cards' frame (the iPhone's `card`): card background, border, radius 10. */
@Composable
private fun Card(title: String, modifier: Modifier = Modifier, tag: String, content: @Composable ColumnScope.() -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.card)
    Column(
        modifier.padding(bottom = 16.dp).fillMaxWidth().background(c.bgCard, shape).border(1.dp, c.border, shape)
            .padding(vertical = 20.dp, horizontal = 24.dp).testTag(tag),
    ) {
        Text(title, style = LooreType.serif(19.2f), color = c.textPrimary, modifier = Modifier.padding(bottom = 6.dp).semantics { heading() })
        content()
    }
}

@Composable
private fun Help(text: String, modifier: Modifier = Modifier) {
    Text(text, style = LooreType.sans(12.8f).copy(lineHeight = 20.sp), color = Loore.colors.textMuted, modifier = modifier.padding(bottom = 14.dp))
}

@Composable
private fun Status(text: String) {
    Text(text, style = LooreType.sans(12.8f), color = Loore.colors.textSecondary, modifier = Modifier.padding(top = 10.dp).testTag("import.status"))
}

/**
 * References' "Add from other sources" (web `ExternalImport`; on the Import
 * page until #870, 2026-12-10): Community Archive, X bookmarks (sync,
 * connect, JSON import) and the Chrome clipper's tokens. [onCardPlaced] gets
 * the X and clipper cards' places (`x-bookmarks`, `clipper`) for an anchor.
 */
@Composable
fun ExternalImportSection(
    app: AppState,
    modifier: Modifier = Modifier,
    onCardPlaced: (anchor: String, LayoutCoordinates) -> Unit = { _, _ -> },
) {
    val c = Loore.colors
    val context = LocalContext.current
    val workRoot = remember(context) { importWorkRoot(context) }
    val model = rememberKept("import/references") { scope -> ImportReferencesModel(app, scope, workRoot) }
    val s by model.state.collectAsState()
    val user by app.user.collectAsState()
    // Connect X: the signed-in web view (§3.5); its first frontend landing ends it and the card reads its status again.
    var connectingX by rememberKeptState("import/connectingX") { false }
    if (connectingX) {
        org.loore.app.feature.web.XBookmarksConnectSheet(
            app,
            onLanding = {
                connectingX = false
                model.launchRefresh()
            },
            onClose = { connectingX = false },
        )
    }
    LaunchedEffect(model) {
        model.refresh()
        model.refreshTokens()
        // Disconnect X on Account changes the card (#815).
        app.signals.xBookmarksChanged.drop(1).collect { model.refresh() }
    }
    val jsonPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        val file = pickedFile(context, uri)
        model.importBookmarks(file.open, file.name)
    }
    fun connectX() {
        connectingX = true
    }
    // "Import as entries" and the help's link: the Import page's own tweets card (web `/import#own-tweets`).
    val toOwnTweets = { app.open(AppRoute.ImportData("own-tweets")) }
    Column(modifier.fillMaxWidth()) {
        Card("Community Archive", tag = "import.caCard") {
            LinkedHelp(OwnTweets.CA_HELP_LEAD, OwnTweets.CA_HELP_LINK, OwnTweets.CA_HELP_TAIL, "import.caHelp", toOwnTweets)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                LooreTextField(
                    s.caUsername, model::setCAUsername, placeholder = "@username",
                    modifier = Modifier.weight(1f).testTag("import.caUsername"),
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false),
                )
                LooreButton("Fetch tweets", model::fetchCommunityArchive, kind = ButtonKind.FILLED, enabled = !s.busy,
                    modifier = Modifier.testTag("import.caFetch"))
            }
            s.caStatus?.let { Status(it) }
        }
        Card("X Bookmarks", Modifier.onGloballyPositioned { onCardPlaced("x-bookmarks", it) }, tag = "import.xCard") {
            val x = s.xStatus
            when {
                x != null && x.revoked -> {
                    Help(ImportReferencesModel.revokedLine(x))
                    LooreButton("Reconnect X", ::connectX, kind = ButtonKind.FILLED, modifier = Modifier.testTag("import.reconnectX"))
                }
                x != null && x.connected -> {
                    Help(ImportReferencesModel.connectedLine(x))
                    LooreButton(if (s.syncing) "Syncing…" else "Sync bookmarks", model::syncX, kind = ButtonKind.FILLED, enabled = !s.busy,
                        modifier = Modifier.testTag("import.syncX"))
                    s.xSyncMessage?.let { Status(it) }
                    Help("New bookmarks sync automatically once a night — the button is just for syncing right now.", Modifier.padding(top = 10.dp))
                }
                x != null && x.configured -> {
                    Help("Connect your X account to save your X bookmarks here as references. X's API serves roughly the 100 most recent; after that, new bookmarks sync in nightly.")
                    LooreButton("Connect X", ::connectX, kind = ButtonKind.FILLED, modifier = Modifier.testTag("import.connectX"))
                }
                else -> Help("Direct sync isn't configured yet. You can still import a bookmarks JSON export:")
            }
            if (x?.configured != true || app.capabilities.craftMode) {
                Column(Modifier.padding(top = 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (x?.configured == true) {
                        Help("Craft: import a bookmarks JSON export (browser-exporter format) — covers bookmarks beyond the API's recent window.")
                    }
                    LooreButton(if (s.importingJSON) "Importing…" else "Import bookmarks JSON", {
                        try {
                            jsonPicker.launch(arrayOf("application/json"))
                        } catch (_: android.content.ActivityNotFoundException) {
                        }
                    }, enabled = !s.busy, modifier = Modifier.testTag("import.bookmarksJSON"))
                    s.importMessage?.let { Status(it) }
                }
            }
        }
        if (user?.externalContentEnabled == true) {
            Box(Modifier.onGloballyPositioned { onCardPlaced("clipper", it) }) { ClipperCard(model, s) }
        }
    }
    s.newToken?.let { token -> NewTokenDialog(token, onClose = model::closeNewToken) }
    s.ownTweetsChoice?.let { handle ->
        OwnTweetsChoiceDialog(handle) { asReferences ->
            model.chooseOwnTweets(asReferences)
            if (asReferences == false) toOwnTweets()
        }
    }
}

/** The Chrome clipper's card: how to install it, the tokens, "Create token". */
@Composable
private fun ClipperCard(model: ImportReferencesModel, s: ImportReferencesModel.State) {
    val c = Loore.colors
    val context = LocalContext.current
    var addressCopied by remember { mutableStateOf(false) }
    LaunchedEffect(addressCopied) {
        if (addressCopied) {
            delay(1_500)
            addressCopied = false
        }
    }
    Card("Chrome clipper", tag = "import.clipperCard") {
        Help(
            "Save any open tab into your references with one key press. The extension reads the page in your browser, sends the text to Loore, " +
                "and closes the tab. Clips are references, not your writing: they are searchable and quotable, and never enter your profile.",
        )
        val install = buildAnnotatedString {
            append("Install: open ")
            withStyle(SpanStyle(fontFamily = FontFamily.Monospace, color = c.textSecondary)) {
                withLink(androidx.compose.ui.text.LinkAnnotation.Clickable("address") {
                    context.applicationContext.getSystemService(ClipboardManager::class.java)
                        ?.setPrimaryClip(ClipData.newPlainText("chrome://extensions", "chrome://extensions"))
                    addressCopied = true
                }) { append("chrome://extensions") }
            }
            if (addressCopied) append(" (Copied)")
            append(", turn on Developer mode, choose “Load unpacked” and pick the ")
            withStyle(SpanStyle(fontFamily = FontFamily.Monospace, color = c.textSecondary)) { append("extension/") }
            append(
                " folder of the Loore repository. Then click the extension’s button and press Connect to Loore: Loore opens, you press " +
                    "Connect, and the extension gets its own token. Or create a token below and paste it in the extension’s Options " +
                    "under Advanced. A token can add references and replace one saved before with a fuller copy; it cannot read your " +
                    "entries or the text of your references.",
            )
        }
        Text(install, style = LooreType.sans(12.8f).copy(lineHeight = 20.sp), color = c.textMuted, modifier = Modifier.padding(bottom = 14.dp))
        if (s.tokens.isNotEmpty()) {
            Column(Modifier.padding(bottom = 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                s.tokens.forEach { token ->
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                        itemVerticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.testTag("import.token.${token.id}"),
                    ) {
                        val meta = LooreType.sans(12.5f)
                        Text("loore_${token.prefix}…", style = meta.copy(fontFamily = FontFamily.Monospace), color = c.textSecondary)
                        Text("created ${ImportReferencesModel.day(token.createdAt) ?: "?"}", style = meta, color = c.textMuted)
                        Text(ImportReferencesModel.day(token.lastUsedAt)?.let { "last used $it" } ?: "never used", style = meta, color = c.textMuted)
                        LooreButton("Revoke", { model.revoke(token.id) }, kind = ButtonKind.LINK, enabled = !s.busy, style = meta,
                            modifier = Modifier.testTag("import.revoke.${token.id}"))
                    }
                }
            }
        }
        LooreButton("Create token", model::createToken, kind = ButtonKind.FILLED, enabled = !s.busy, modifier = Modifier.testTag("import.createToken"))
        s.tokenMessage?.let { Status(it) }
    }
}
