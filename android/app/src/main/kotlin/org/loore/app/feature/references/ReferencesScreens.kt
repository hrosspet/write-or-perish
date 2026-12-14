package org.loore.app.feature.references

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.loore.core.feature.ReferencesCopy
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.size
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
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
import org.loore.app.feature.log.BubbleAction
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.state.rememberKept
import org.loore.core.feature.ExternalItem
import org.loore.core.feature.ReferenceModel
import org.loore.core.feature.ReferencesModel
import org.loore.core.feature.SaveFollowUp
import org.loore.core.feature.SaveLinkCopy
import org.loore.core.feature.SaveReferenceModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/**
 * References (port of `ReferencesView.swift`, web `ReferencesPage`): saved
 * references as cards, paged; a card opens its page. The header has Search
 * (references only) and the plus that opens "Save a reference" (Peter,
 * 2026-12-11); a save puts its card on top, or scrolls to or opens one saved
 * before. Under the intro, "Add from other sources" holds the Community
 * Archive, X bookmarks and the clipper (#870; the Import page until
 * 2026-12-10): open when there are no references yet or when [anchor] asks
 * for one of its cards (`sources`, `x-bookmarks`, `clipper`), else closed
 * so the list stays near the top. A link shared into the app opens the
 * sheet with the field filled; `#pdf` opens it too (Import's PDF sentence). The list and the sheet are kept for the
 * sign-in session, so a rotation keeps a typed link and a save answers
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
    // "Add from other sources": null until the first page is in; then open with no references or when the
    // address asks for a source, and after that only the person opens or closes it (web `sourcesOpen`).
    val wantsSources = anchor in ReferencesCopy.SOURCE_ANCHORS
    var sourcesOpen by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf<Boolean?>(null) }
    LaunchedEffect(state.loading, state.error) {
        if (sourcesOpen == null && !state.loading && state.error == null) sourcesOpen = state.items.isEmpty() || wantsSources
    }
    val open = sourcesOpen ?: wantsSources
    // The anchor's card (x-bookmarks, clipper) inside the section, once laid out: scrolled to once per visit.
    val cards = remember { mutableMapOf<String, androidx.compose.ui.layout.LayoutCoordinates>() }
    var section by remember { mutableStateOf<androidx.compose.ui.layout.LayoutCoordinates?>(null) }
    var anchorShown by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    // Not while the first page loads: the section and its cards are not in the list yet.
    LaunchedEffect(open, anchor, state.loading) {
        if (state.loading || !open || anchorShown || !wantsSources) return@LaunchedEffect
        kotlinx.coroutines.delay(500)
        val sectionIndex = list.layoutInfo.visibleItemsInfo.firstOrNull { it.key == "sources" }?.index ?: 2
        val box = section
        val card = cards[anchor]
        val offset = if (box != null && card != null && box.isAttached && card.isAttached) {
            box.localPositionOf(card, androidx.compose.ui.geometry.Offset.Zero).y.toInt()
        } else {
            0
        }
        list.animateScrollToItem(sectionIndex, offset)
        anchorShown = true
    }
    LaunchedEffect(model) { model.fetch(1) }
    // New references from a source (an archive fetch, an X sync, a bookmarks file): the newest page again.
    val sources = rememberKept("import/references") { s ->
        org.loore.core.feature.ImportReferencesModel(app, s, org.loore.app.feature.importdata.importWorkRoot(context))
    }
    val total = sources.state.collectAsState().value.total
    var lastTotal by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(total) {
        if (lastTotal != null && lastTotal != total) model.refresh()
        lastTotal = total
    }
    // `/references#pdf` (Import's PDF sentence, web `PDF_ANCHOR`): Save a reference opens, with its PDF part; once per visit.
    var pdfAsked by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(anchor) {
        if (anchor != "pdf" || pdfAsked) return@LaunchedEffect
        pdfAsked = true
        save.open()
    }
    // A link shared from another app (web `?save=`): the sheet with the field filled; nothing is saved before Save.
    val shared by app.sharedLink.collectAsState()
    LaunchedEffect(shared) {
        val link = shared ?: return@LaunchedEffect
        app.sharedLink.value = null
        save.open(link)
    }
    // After a save: the new card on top, a card saved before scrolled to, or its page opened.
    // The cards follow the header, the intro and the sources ([FIRST_CARD]).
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
        )
    }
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
            else -> {
                // What a reference is, and where the person's own writing goes (Peter, 2026-12-10).
                item(key = "intro") {
                    ReferencesLink(
                        ReferencesCopy.INTRO_LEAD, ReferencesCopy.INTRO_LINK, ReferencesCopy.INTRO_TAIL, "references.intro",
                        { app.open(AppRoute.ImportData()) }, c.textMuted,
                        Modifier.widthIn(max = 720.dp).fillMaxWidth(),
                    )
                }
                if (state.items.isEmpty()) {
                    item(key = "empty") {
                        EmptyReferences(onSave = { save.open() }, modifier = Modifier.widthIn(max = 720.dp).fillMaxWidth())
                    }
                }
                item(key = "sources") {
                    Column(
                        Modifier.widthIn(max = 720.dp).fillMaxWidth().padding(bottom = 16.dp)
                            .onGloballyPositioned { section = it }.testTag("references.sources"),
                    ) {
                        SourcesToggle(open) { sourcesOpen = !open }
                        if (open) {
                            org.loore.app.feature.importdata.ExternalImportSection(
                                app, Modifier.padding(top = 12.dp),
                                onCardPlaced = { key, coordinates -> cards[key] = coordinates },
                            )
                        }
                    }
                }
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

/** The list's index of the first card: after the header, the intro and "Add from other sources". */
private const val FIRST_CARD = 3

/** A line with one link in it (the intro's "Import page"). */
@Composable
private fun ReferencesLink(
    lead: String, link: String, tail: String, tag: String, onLink: () -> Unit,
    color: androidx.compose.ui.graphics.Color, modifier: Modifier = Modifier,
) {
    val c = Loore.colors
    Text(
        androidx.compose.ui.text.buildAnnotatedString {
            append(lead)
            withLink(
                androidx.compose.ui.text.LinkAnnotation.Clickable(
                    tag, androidx.compose.ui.text.TextLinkStyles(androidx.compose.ui.text.SpanStyle(color = c.accent)),
                ) { onLink() },
            ) { append(link) }
            append(tail)
        },
        style = LooreType.sans(15.2f).copy(lineHeight = 24.sp), color = color,
        modifier = modifier.testTag(tag),
    )
}

/** "Add from other sources" with its chevron, turned when open (web `sourcesToggleStyle`). */
@Composable
private fun SourcesToggle(open: Boolean, onToggle: () -> Unit) {
    val c = Loore.colors
    Row(
        Modifier.clickable(role = Role.Button, onClick = onToggle).padding(vertical = 4.dp)
            .semantics { stateDescription = if (open) "Expanded" else "Collapsed" }.testTag("references.sourcesToggle"),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        androidx.compose.material3.Icon(
            org.loore.app.designsystem.LooreGlyphs.chevronRight, contentDescription = null, tint = c.textSecondary,
            modifier = Modifier.size(12.dp).rotate(if (open) 90f else 0f),
        )
        Text(ReferencesCopy.SOURCES, style = LooreType.sans(15.2f), color = c.textSecondary)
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
