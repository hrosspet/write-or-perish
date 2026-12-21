package org.loore.app.feature.references

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.ErrorLine
import org.loore.app.designsystem.HeaderPlus
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.importdata.ExternalImportCards
import org.loore.app.feature.importdata.ExternalImportOverlays
import org.loore.app.feature.importdata.rememberBookmarksPicker
import org.loore.app.feature.importdata.rememberImportReferences
import org.loore.app.feature.log.BubbleAction
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.state.rememberKept
import org.loore.app.state.rememberKeptState
import org.loore.core.feature.ExternalItem
import org.loore.core.feature.ReferenceModel
import org.loore.core.feature.ReferencesCopy
import org.loore.core.feature.ReferencesModel
import org.loore.core.feature.SaveFollowUp
import org.loore.core.feature.SaveLinkCopy
import org.loore.core.feature.SaveReferenceModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/**
 * References (port of `ReferencesView.swift`, web `ReferencesPage`): saved
 * references as cards, paged; a card opens its page. The header has the "?"
 * beside the name, which shows what a reference is (Peter, 2026-12-16; the
 * intro was a paragraph on the page until then), Search (references only)
 * and the plus that opens "Save a reference" (Peter, 2026-12-11); a save puts
 * its card on top, or scrolls to or opens one saved before. The sheet's "Add
 * from other sources" holds the PDF part and the Community Archive, X
 * bookmarks and share sheet cards (#870, on this screen until 2026-12-16):
 * closed when the plus opens the sheet, open at its part when [anchor] asks
 * for one (`sources`, `x-bookmarks`, `clipper`, `pdf`; once per arrival) or
 * the empty list's links are used. The cards' state is this screen's, not
 * the sheet's: closing the sheet stops no fetch or sync, and what they open
 * over the sheet stays ([ExternalImportOverlays]). A link shared into the app
 * opens the sheet with the field filled. The list and the sheet are kept for
 * the sign-in session, so a rotation keeps a typed link and a save answers
 * into the same list.
 */
@Composable
fun ReferencesScreen(app: AppState, anchor: String? = null) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val model = rememberKept("references/list") { s -> ReferencesModel(app, s) }
    val workRoot = remember(context) { org.loore.app.feature.importdata.importWorkRoot(context) }
    val save = rememberKept("references/save") { s -> SaveReferenceModel(app, s, model, workRoot) }
    val state by model.state.collectAsState()
    val saving by save.state.collectAsState()
    val list = rememberLazyListState()
    var deleteTarget by remember { mutableStateOf<ExternalItem?>(null) }
    var searching by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    if (searching) {
        val search = rememberKept("references/search") { s -> org.loore.core.feature.SearchModel(app, s, external = true) }
        org.loore.app.feature.search.SearchSheet(app, search, onOpenNode = { app.open(AppRoute.Thread(it)) }) { searching = false }
    }
    // The source cards' state, held here and shown in the sheet: a fetch, a sync or an import goes on, and
    // keeps its line, when the sheet closes; Connect X and the bookmarks picker belong to the screen too.
    val sources = rememberImportReferences(app)
    val sourcesState by sources.state.collectAsState()
    var connectingX by rememberKeptState("import/connectingX") { false }
    val pickBookmarks = rememberBookmarksPicker(sources)
    // "Import as entries" and the Community Archive help's link leave References: the sheet closes first.
    val toOwnTweets = {
        save.close()
        app.open(AppRoute.ImportData("own-tweets"))
    }
    LaunchedEffect(model) { model.fetch(1) }
    // New references from a source (an archive fetch, an X sync, a bookmarks file): the newest page again.
    val total = sourcesState.total
    var lastTotal by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(total) {
        if (lastTotal != null && lastTotal != total) model.refresh()
        lastTotal = total
    }
    // An arrival for a source or the PDF part (Account's "References page", Import's own tweets card and PDF
    // sentence, X notices, the X connect's return): the sheet with "Add from other sources" open at that
    // part; once per arrival, not again on coming back to this screen.
    var anchorUsed by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(anchor) {
        if (anchorUsed || !ReferencesCopy.opensSources(anchor)) return@LaunchedEffect
        anchorUsed = true
        save.openSources(anchor)
    }
    // A link shared from another app (web `?save=`): the sheet with the field filled; nothing is saved before Save.
    val shared by app.sharedLink.collectAsState()
    LaunchedEffect(shared) {
        val link = shared ?: return@LaunchedEffect
        app.sharedLink.value = null
        save.open(link)
    }
    // After a save: the new card on top, a card saved before scrolled to, or its page opened.
    // The cards follow the header ([FIRST_CARD]).
    LaunchedEffect(saving.followUp) {
        when (val f = saving.followUp) {
            is SaveFollowUp.Reveal -> list.animateScrollToItem(FIRST_CARD)
            is SaveFollowUp.ScrollTo -> {
                val index = model.state.value.items.indexOfFirst { it.id == f.id }
                if (index >= 0) list.animateScrollToItem(index + FIRST_CARD)
            }
            is SaveFollowUp.Open -> app.open(AppRoute.Reference(f.id))
            null -> return@LaunchedEffect
        }
        save.followUpTaken()
    }
    if (saving.sheet != null) {
        val user by app.user.collectAsState()
        SaveReferenceSheet(
            save,
            onImportPage = {
                save.close()
                app.open(AppRoute.ImportData())
            },
            referencesOff = SaveLinkCopy.referencesOff(user),
            // "Account" in the references-off line: the switch (web `/account#references`).
            onOpenAccount = {
                save.close()
                app.open(AppRoute.Account("references"))
            },
            holdOpen = sourcesState.newToken != null,
        ) { onCardPlaced ->
            ExternalImportCards(
                app, sources,
                onConnectX = { connectingX = true },
                onPickBookmarks = pickBookmarks,
                onOwnTweets = toOwnTweets,
                onCardPlaced = onCardPlaced,
            )
        }
    }
    // After the sheet, so each shows above it and stays when it closes.
    ExternalImportOverlays(app, sources, connectingX, onConnectXEnded = { connectingX = false }, onOwnTweets = toOwnTweets)
    deleteTarget?.let { target ->
        LooreDialog(ReferencesModel.DELETE_TITLE, { deleteTarget = null }) {
            DialogBodyText(ReferencesModel.DELETE_BODY)
            ChoiceButton("Delete", accent = true) {
                deleteTarget = null
                scope.launch { app.toasts.show(model.delete(target), 3.0) }
            }
            ChoiceButton("Cancel") { deleteTarget = null }
        }
    }
    LazyColumn(
        Modifier.fillMaxSize().background(c.bgDeep).testTag("references"),
        state = list,
        contentPadding = PaddingValues(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 48.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        item(key = "header") {
            // "Log | References" (web `RecordsHeader`): the Log beside it opens the Log.
            org.loore.app.feature.log.RecordsHeader(
                app, org.loore.app.feature.log.Records.REFERENCES,
                Modifier.widthIn(max = 720.dp).fillMaxWidth().padding(bottom = 16.dp),
                // What a reference is, only here (not in the Log's header).
                info = { ReferencesInfo(onImportPage = { app.open(AppRoute.ImportData()) }) },
            ) {
                // Search and the same plus as the Log's, in the same places; both work in every state of the list.
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "⌕",
                        style = LooreType.sans(22f),
                        color = c.textMuted,
                        modifier = Modifier.clickable(role = Role.Button) { searching = true }.padding(8.dp)
                            .semantics { contentDescription = ReferencesCopy.SEARCH }.testTag("references.search"),
                    )
                    HeaderPlus(SaveLinkCopy.TITLE, "references.add") { save.open() }
                }
            }
        }
        when {
            state.loading -> item { LoadingLine("Loading references...") }
            state.error != null -> item { Text(state.error ?: "", style = LooreType.body, color = c.accent) }
            state.items.isEmpty() -> item(key = "empty") {
                // Both links open the sheet with "Add from other sources" open, as the screen showed the sources
                // open on an empty list; the second at its row.
                EmptyReferences(
                    onSave = { save.openSources() },
                    onSources = { save.openSources("sources") },
                    modifier = Modifier.widthIn(max = 720.dp).fillMaxWidth(),
                    clipperInStore = app.user.collectAsState().value?.clipperWebStoreUrl?.isNotEmpty() == true,
                )
            }
        }
        when {
            state.loading || state.error != null || state.items.isEmpty() -> Unit
            else -> {
                items(state.items, key = { it.id }) { item ->
                    Box(Modifier.widthIn(max = 720.dp).fillMaxWidth()) {
                        BubbleCard(
                            BubbleData(id = item.id, content = item.title?.let { "$it\n${item.preview}" } ?: item.preview,
                                username = item.authorName ?: item.authorHandle ?: "", createdAt = item.postedAt ?: item.fetchedAt),
                            onOpen = { app.open(AppRoute.Reference(item.id)) },
                            actions = buildList {
                                item.url?.let { url -> add(BubbleAction("Open source") { app.open(AppRoute.External(url)) }) }
                                add(BubbleAction("Delete", destructive = true) { deleteTarget = item })
                            },
                        )
                    }
                    LaunchedEffect(item.id) { if (item.id == state.items.lastOrNull()?.id) model.loadMore() }
                }
                if (state.loadingMore) item { Text("Loading more...", style = LooreType.body, color = c.textMuted) }
            }
        }
    }
}

/** The list's index of the first card: after the header. */
private const val FIRST_CARD = 1

/**
 * The "?" beside the References heading (Peter, 2026-12-16: "move this text
 * into a popup … Do it as it's done usually"): a tap opens what a reference
 * is, word for word the page's old intro, in a menu anchored under the
 * button; Back or a tap outside closes it, and its "Import page" opens
 * Import. A plain "?" with no ring around it (Peter, 2026-12-17: "make the
 * question mark icon subtler? No circle around it"), muted, in the primary
 * text colour while the menu shows (web `HelpPopover`), in a 28 dp box,
 * which keeps "Log", "References", Search and the plus in one row on a
 * 360 dp phone; Compose widens the touch area of a target that small to
 * 48 dp (as the cards' ⋮). The header puts its "?" on the name's baseline.
 */
@Composable
private fun ReferencesInfo(onImportPage: () -> Unit) {
    val c = Loore.colors
    var open by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    // The "?" keeps its size at every font scale, as an icon does.
    // Smaller and lifted, as an upper index after the title (Peter, 2026-12-18).
    val glyph = with(androidx.compose.ui.platform.LocalDensity.current) { 12.dp.toSp() }
    Box {
        Box(
            Modifier.size(28.dp).clickable(role = Role.Button) { open = true }
                .semantics { contentDescription = ReferencesCopy.INFO }.testTag("references.info"),
            contentAlignment = Alignment.Center,
        ) {
            // TalkBack reads the button's name, not the "?" itself.
            Text(
                "?", style = LooreType.sans(12f).copy(fontSize = glyph),
                color = if (open) c.textPrimary else c.textMuted,
                modifier = Modifier.offset(y = (-9).dp).clearAndSetSemantics {},
            )
        }
        DropdownMenu(
            expanded = open,
            onDismissRequest = { open = false },
            containerColor = c.bgCard,
            modifier = Modifier.widthIn(max = 300.dp).testTag("references.infoMenu"),
        ) {
            Text(
                androidx.compose.ui.text.buildAnnotatedString {
                    append(ReferencesCopy.INTRO_LEAD)
                    withLink(
                        androidx.compose.ui.text.LinkAnnotation.Clickable(
                            "import", androidx.compose.ui.text.TextLinkStyles(androidx.compose.ui.text.SpanStyle(color = c.accent)),
                        ) {
                            open = false
                            onImportPage()
                        },
                    ) { append(ReferencesCopy.INTRO_LINK) }
                    append(ReferencesCopy.INTRO_TAIL)
                },
                style = LooreType.sans(15.2f).copy(lineHeight = 24.sp), color = c.textSecondary,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp).testTag("references.intro"),
            )
        }
    }
}

/** A reference's page (port of `ReferenceDetailView`): the stored text, the link out, ⊕/⊖ and the read toggle. */
@Composable
fun ReferenceScreen(app: AppState, id: Int, fromNode: Int?) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val model = remember(id) { ReferenceModel(app, id, fromNode, scope) }
    val state by model.state.collectAsState()
    LaunchedEffect(model) { model.load() }
    Box(Modifier.fillMaxSize().background(c.bgDeep).testTag("reference")) {
        val item = state.item
        when {
            state.error != null -> ErrorLine(state.error ?: "")
            item == null -> LoadingLine("Loading reference...")
            else -> Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(LooreSpacing.gutter),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(item.sourceLabel.uppercase(), style = LooreType.eyebrow, color = c.accent)
                val byline = listOfNotNull(item.authorName, item.authorHandle?.let { if (item.isTweet) "@$it" else it }).joinToString(" ")
                androidx.compose.foundation.layout.Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    if (byline.isNotEmpty()) {
                        Text(byline, style = LooreType.sans(13.6f), color = c.textMuted, modifier = Modifier.weight(1f))
                    } else {
                        androidx.compose.foundation.layout.Spacer(Modifier.weight(1f))
                    }
                    // Listen (§3.20): the title as a heading, then the text, as the iPhone reads it.
                    val spoken = item.title?.takeIf { it.isNotEmpty() }?.let { "# $it\n${item.content ?: ""}" } ?: (item.content ?: "")
                    // A saved reference has no AI usage of its own: the account's decides new speech;
                    // stored speech plays whatever it is.
                    val listener = app.user.collectAsState().value
                    org.loore.app.feature.listen.SpeakerButton(
                        org.loore.core.audio.ListenTarget.Item(item.id), spoken, voiceMode = listener?.voiceModeEnabled == true,
                        accountAIUsage = listener?.defaultAIUsage, hasTTS = item.hasTTS,
                    )
                }
                item.title?.takeIf { it.isNotEmpty() }?.let { Text(it, style = LooreType.serif(24f, FontWeight.Normal), color = c.textPrimary) }
                Text(item.content ?: item.preview, style = LooreType.serif(18f), color = c.textPrimary)
                item.url?.let { url ->
                    Text(
                        if (item.isTweet) "Twitter ↗" else "Open original ↗",
                        style = LooreType.sans(14f), color = c.accent,
                        modifier = Modifier.clickable(role = Role.Button) { app.open(AppRoute.External(url)) },
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    LooreButton("⊕", { model.setFeedback("good") }, kind = if (item.feedback == "good") ButtonKind.PRIMARY else ButtonKind.OUTLINE)
                    LooreButton("⊖", { model.setFeedback("bad") }, kind = if (item.feedback == "bad") ButtonKind.PRIMARY else ButtonKind.OUTLINE)
                    LooreButton(if (item.readAt != null) "Mark as unread" else "Mark as read", model::toggleRead, enabled = !state.busy)
                }
                Text(item.surfacedLine { LooreDateFormat.date(it) }, style = LooreType.meta, color = c.textMuted)
            }
        }
    }
}
