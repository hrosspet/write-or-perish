package org.loore.app.feature.thread

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.DialogButtons
import org.loore.app.designsystem.ErrorLine
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.errand.ErrandAgreed
import org.loore.app.feature.errand.ErrandOffer
import org.loore.app.feature.errand.ErrandUnderResult
import org.loore.app.feature.log.BubbleAction
import org.loore.app.feature.log.BubbleCard
import org.loore.app.feature.log.BubbleData
import org.loore.app.feature.log.KebabMenu
import org.loore.app.feature.write.NodeForm
import org.loore.app.feature.write.PinnedFormActions
import org.loore.app.feature.write.PinnedFormActionsHost
import org.loore.app.feature.write.NodeFormSheet
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.QuotedContent
import org.loore.app.markdown.SpokenOverAnswer
import org.loore.app.state.SessionModels
import org.loore.core.feature.Errands
import org.loore.core.feature.NodeFormConfig
import org.loore.core.feature.NodeTarget
import org.loore.core.feature.ThreadModel
import org.loore.core.model.AIUsage
import org.loore.core.model.AncestorNode
import org.loore.core.model.ChildRow
import org.loore.core.model.NodeDetail
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.SharedThread
import org.loore.core.model.ThreadLength
import org.loore.core.model.TreeNode
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.state.AppState
import org.loore.core.text.BubblePreview
import org.loore.core.text.LooreDateFormat

/** What a card shows for an ancestor and a reply (`BubbleData(AncestorNode)`, `BubbleData(TreeNode)`). */
fun BubbleData.Companion.of(n: AncestorNode) = BubbleData(
    id = n.id, content = n.spokenOver?.saidOnly ?: n.content, preview = n.preview, deleted = n.deleted, username = n.username ?: "",
    llmModel = n.llmModel, byLoore = n.byLoore, createdAt = n.createdAt, childCount = n.childCount, promptKey = n.systemPrompt.promptKey,
    isPublic = n.privacyLevel == PrivacyLevel.PUBLIC,
)

fun BubbleData.Companion.of(n: TreeNode) = BubbleData(
    id = n.id, content = n.spokenOver?.saidOnly ?: n.content, deleted = n.deleted, inaccessible = n.inaccessible, username = n.username ?: "",
    llmModel = n.llmModel, byLoore = n.byLoore, origin = n.origin, createdAt = n.createdAt, childCount = n.childCount,
    promptKey = n.systemPrompt.promptKey, isPublic = n.privacyLevel == PrivacyLevel.PUBLIC,
)

/**
 * The focal card's author: the model for an AI reply, "Loore" for a message
 * Loore prepared (`by_loore`, web `NodeFooter`'s `byLoore`), else the author.
 */
internal fun focalAuthorName(node: org.loore.core.model.NodeDetail): String =
    (if (node.byLoore) "Loore" else node.llmModel)?.takeIf { it.isNotEmpty() } ?: node.authorUsername

/** Where the page sits: its tab and stack index (its forms are kept under them). */
data class ThreadPage(val tab: AppTab, val index: Int)

/**
 * A thread (`ThreadView.swift`): the ancestors as cards, the focal card with
 * its footer and actions, the AI reply row and the thread's length, the
 * inline reply form, and the reply tree, a level indented only when it has
 * siblings. Kebabs hold Reply, and Edit and Delete for the owner; Reply and
 * Edit open sheets. Other nodes open without a loading page (NodePrefetch).
 */
@Composable
fun ThreadScreen(
    model: ThreadModel,
    app: AppState,
    models: SessionModels,
    page: ThreadPage,
    openNode: (Int) -> Unit,
    onLink: (String) -> Unit,
    severalGleanSources: Boolean,
) {
    val state by model.state.collectAsState()
    val c = Loore.colors
    var appearedBefore by rememberSaveable { mutableStateOf(false) }
    DisposableEffect(model) {
        model.appeared(again = appearedBefore)
        appearedBefore = true
        // Review B4: a pending reply's polling and stream stop while the app is in the
        // background (foreground-only work, as on the iPhone) and pick up again on return.
        var backgrounded = false
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            when (event) {
                androidx.lifecycle.Lifecycle.Event.ON_STOP -> {
                    backgrounded = true
                    model.stop()
                }
                androidx.lifecycle.Lifecycle.Event.ON_START -> if (backgrounded) {
                    backgrounded = false
                    model.appeared(again = true)
                }
                else -> {}
            }
        }
        val process = androidx.lifecycle.ProcessLifecycleOwner.get().lifecycle
        process.addObserver(observer)
        onDispose {
            process.removeObserver(observer)
            model.stop()
        }
    }
    val node = state.node
    Box(Modifier.fillMaxSize().background(c.bgDeep).testTag("thread")) {
        when {
            state.pageError != null -> ErrorLine(state.pageError ?: "")
            node != null -> ThreadContent(model, app, models, page, node, state, openNode, onLink, severalGleanSources)
            else -> LoadingLine("Loading node...")
        }
    }
    ThreadSheets(model, app, models, state)
}

@Composable
private fun ThreadContent(
    model: ThreadModel,
    app: AppState,
    models: SessionModels,
    page: ThreadPage,
    node: NodeDetail,
    state: ThreadModel.State,
    openNode: (Int) -> Unit,
    onLink: (String) -> Unit,
    severalGleanSources: Boolean,
) {
    val listState = rememberLazyListState()
    var scrolledToFocal by rememberSaveable(node.id) { mutableStateOf(false) }
    val user by app.user.collectAsState()
    val craftMode = app.capabilities.craftMode
    val autoGenerate by model.autoGenerate.collectAsState()
    // Header, ancestors and the approvals line, then the focal card at this index.
    val focalIndex = 2 + node.ancestors.size
    LaunchedEffect(node.id) {
        if (scrolledToFocal || node.ancestors.isEmpty()) return@LaunchedEffect
        scrolledToFocal = true
        delay(600)
        listState.animateScrollToItem(focalIndex)
    }
    val c = Loore.colors
    val pinHost = remember { PinnedFormActions() }
    // The list ends at the keyboard, so the inline reply form is not under it; while its text has focus,
    // the row with Send is pinned under the list, above the keyboard (PinnedFormActions). The row lines up
    // with the form: the list's 12 dp on each side of the focal column (at most 760 dp), and the form's own 8 dp.
    PinnedFormActionsHost(
        pinHost, Modifier.fillMaxSize(), background = c.bgDeep,
        rowPadding = PaddingValues(start = 20.dp, end = 12.dp), rowMaxWidth = 784.dp,
    ) {
        LazyColumn(
            Modifier.fillMaxSize(),
            state = listState,
            contentPadding = PaddingValues(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 48.dp),
        ) {
            item(key = "header") { Header(model, node, craftMode, autoGenerate) }
            itemsIndexed(node.ancestors, key = { _, a -> "a${a.id}" }) { index, ancestor ->
                Box(Modifier.padding(vertical = 8.dp).widthIn(max = 760.dp)) {
                    BubbleCard(
                        BubbleData.of(ancestor).copy(privateReplyNote = model.showsPrivateReplyNote(index)),
                        onOpen = { openNode(ancestor.id) },
                        actions = actions(model, model.target(ancestor),
                            model.ownedByMe(ancestor.userId, ancestor.parentUserId, ancestor.nodeType) && !ancestor.deleted,
                            ancestor.systemPrompt.isSystemPrompt),
                        severalGleanSources = severalGleanSources,
                    )
                }
            }
            item(key = "approvals") { ToolApprovalsLine(model.approvals) }
            item(key = "focal") {
                Column(Modifier.widthIn(max = 760.dp)) {
                    HairlineDivider(Modifier.padding(top = if (node.ancestors.isEmpty()) 0.dp else 2.dp))
                    FocalSection(model, node, state, onLink, app, models)
                    ReplyActions(model, models, node, state, craftMode, autoGenerate)
                    ThreadLengthNotice(model)
                    if (user != null && !model.isLLMPending) {
                        val key = models.pageFormKey(page.tab, page.index, node.id, "inline/$craftMode")
                        NodeForm(
                            key = key,
                            config = NodeFormConfig(
                                parentId = node.id, parentPrivacy = node.privacyLevel, parentOwned = model.isOwner,
                                parentAudience = node.audience,
                                replyAIUsage = node.replyAIUsage ?: node.aiUsage,
                                hidePowerFeatures = !craftMode, compact = true, placeholder = "Type what's on your mind…",
                            ),
                            app = app,
                            models = models,
                            onSuccess = { result ->
                                models.dropForm(key)
                                models.scope.launch { model.inlineReplySent(result) }
                            },
                            onSavedMeanwhile = { result -> models.scope.launch { model.inlineReplySavedMeanwhile(result) } },
                            modifier = Modifier.padding(start = 8.dp, top = 8.dp),
                        )
                    }
                    HairlineDivider(Modifier.padding(vertical = 8.dp))
                }
            }
            itemsIndexed(rows(state), key = { _, r -> r.key }) { _, row -> ReplyRow(model, row, openNode, severalGleanSources) }
        }
    }
}

private fun rows(state: ThreadModel.State): List<ChildRow> = state.rows

/**
 * "Thread", Voice Mode, and the Auto-generate switch in craft mode (locked off
 * in shared threads). What has no room beside the title stands below it.
 */
@Composable
private fun Header(model: ThreadModel, node: NodeDetail, craftMode: Boolean, autoGenerate: Boolean) {
    val c = Loore.colors
    FlowRow(
        Modifier.padding(start = 8.dp, bottom = 12.dp).widthIn(max = 760.dp).fillMaxWidth(),
        horizontalArrangement = Arrangement.End,
        verticalArrangement = Arrangement.spacedBy(4.dp),
        itemVerticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            "Thread", style = LooreType.serif(28.8f), color = c.textPrimary,
            modifier = Modifier.weight(1f).semantics { heading() },
        )
        // Voice Mode shows on every owned thread that is not public: where AI
        // usage is None the Voice screen says why it is closed (the iPhone's rule).
        if (model.isOwner && !model.isPublicThread) {
            val starting by model.voiceLoading.collectAsState()
            LooreButton(
                if (starting) "Starting…" else "Voice Mode",
                model::startVoice,
                kind = ButtonKind.OUTLINE,
                enabled = !starting,
                style = LooreType.sans(13f),
                modifier = Modifier
                    .padding(end = 8.dp)
                    .semantics { contentDescription = "Voice Mode. Continue this conversation by voice" }
                    .testTag("thread.voiceMode"),
            )
        }
        // Not while the account is None (Peter, 2026-12-14): nothing would be asked for.
        if (craftMode && model.isOwner && node.aiUsage != AIUsage.OFF && !model.accountAIOff) {
            val locked = model.isSharedThread
            Column(horizontalAlignment = Alignment.End, modifier = Modifier.alpha(if (locked) 0.5f else 1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Auto-generate", style = LooreType.sans(13f), color = c.textSecondary)
                    Switch(
                        checked = model.autoGenerateActive(autoGenerate),
                        onCheckedChange = { model.setAutoGenerate(it) },
                        enabled = !locked,
                        colors = SwitchDefaults.colors(checkedTrackColor = c.accent, checkedThumbColor = c.bgDeep),
                        modifier = Modifier.padding(start = 8.dp).testTag("thread.autoGenerate"),
                    )
                }
                if (locked) Text(SharedThread.AUTO_GENERATE_OFF_HINT, style = LooreType.meta, color = c.textMuted)
            }
        }
    }
}

/** A card's kebab: Reply for everyone; Edit and Delete for its owner. */
private fun actions(model: ThreadModel, target: NodeTarget, owned: Boolean, isSystemPrompt: Boolean = false): List<BubbleAction> = buildList {
    add(BubbleAction("Reply") { model.beginReply(target) })
    if (owned) {
        add(BubbleAction("Edit") { model.beginEdit(target) })
        add(BubbleAction("Delete", destructive = true) { model.beginDelete(target) })
    }
    if (model.offersGleanInMenu(owned, deleted = false, isSystemPrompt = isSystemPrompt, aiUsage = target.aiUsage)) {
        add(BubbleAction(ThreadModel.GLEAN_MENU_LABEL) { model.gleanFromMenu(target.id) })
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun FocalSection(
    model: ThreadModel,
    node: NodeDetail,
    state: ThreadModel.State,
    onLink: (String) -> Unit,
    app: AppState,
    models: SessionModels,
) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.card)
    Column(Modifier.padding(start = 8.dp)) {
        Row(verticalAlignment = Alignment.Top) {
            Column(
                Modifier
                    .weight(1f)
                    .padding(top = 18.dp, bottom = 10.dp)
                    .background(c.bgCard, shape)
                    .border(1.dp, c.border, shape)
                    .drawBehind {
                        // The focal card's 3dp accent left border.
                        drawRect(c.accent, topLeft = Offset.Zero, size = Size(3.dp.toPx(), size.height))
                    }
                    .padding(start = 32.dp, end = 28.dp, top = 28.8.dp, bottom = 28.8.dp)
                    .testTag("thread.focal"),
            ) {
                val prompt = node.systemPrompt
                if (prompt.isSystemPrompt && prompt.promptTitle != null) {
                    FlowRow(Modifier.padding(bottom = 9.6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val meta = LooreType.sans(12.8f)
                        Text(prompt.promptTitle + (prompt.promptVersionNumber?.let { " v$it" } ?: ""), style = meta, color = c.textMuted)
                        prompt.profileVersion?.let { Text("· Profile v$it", style = meta, color = c.textMuted.copy(alpha = 0.7f)) }
                        prompt.todoVersion?.let { Text("· TODO v$it", style = meta, color = c.textMuted.copy(alpha = 0.7f)) }
                    }
                }
                // An offer of an errand (A.240) stands under the reply, not in its text. Of what an errand
                // brought back the answer stands here; Loore's words on it and the rest follow below it.
                val offered = model.isLLMNode && !model.isLLMPending && Errands.offer(node.toolCallsMeta, node.content) != null
                val errandResult = if (model.isOwner) Errands.ofResult(node.toolCallsMeta) else null
                val errandParts = if (errandResult != null) Errands.resultParts(node.toolCallsMeta, node.content) else null
                val replyText = if (offered) Errands.splitOffer(node.content).rest else errandParts?.lead ?: node.content
                // The owner's checklists tick in place (#795).
                val toggle: ((String, Boolean) -> Unit)? = if (model.isOwner) { label, checked -> model.toggleCheckbox(label, checked) } else null
                // Reference cards in the text: their owner's actions, in this reply.
                val me by app.user.collectAsState()
                val quoteHost = androidx.compose.runtime.remember(me?.id, node.id) {
                    org.loore.app.markdown.QuoteHost(app.api, app.toasts, me?.id, node.id) { itemId ->
                        app.router.push(AppRoute.Reference(itemId, node.id))
                    }
                }
                androidx.compose.runtime.CompositionLocalProvider(
                    org.loore.app.markdown.LocalTaskToggle provides toggle,
                    org.loore.app.markdown.LocalQuoteHost provides quoteHost,
                ) {
                        if (model.isReadReply && !model.isLLMPending) GleaningHead(model, node)
                    if (model.isLLMPending) {
                        PendingReply(model, state)
                    } else if (model.showProposal) {
                        // The reply's own words around its proposal card (`splitProposalText`).
                        val (before, after) = org.loore.core.feature.ProposalParser.splitProposalText(replyText, shareOnly = !model.isLLMNode)
                        if (before.isNotEmpty()) {
                            QuotedContent(content = before, style = MarkdownStyle.focal, onLink = onLink,
                                shareGuidance = prompt.shareGuidance, externalGuidance = prompt.externalContentGuidance, quotes = state.quotes)
                        }
                        ProposalCard(model, node, app, models, onLink)
                        if (after.isNotEmpty()) {
                            QuotedContent(content = after, style = MarkdownStyle.focal, onLink = onLink,
                                shareGuidance = prompt.shareGuidance, externalGuidance = prompt.externalContentGuidance, quotes = state.quotes)
                        }
                    } else {
                        val answer: @Composable (String, Boolean) -> Unit = { text, isNeverSaid ->
                            QuotedContent(
                                content = text,
                                style = MarkdownStyle.focal.copy(neverSaid = isNeverSaid),
                                onLink = onLink,
                                shareGuidance = prompt.shareGuidance,
                                externalGuidance = prompt.externalContentGuidance,
                                quotes = state.quotes,
                                context = prompt.contextArtifacts,
                            )
                        }
                        val parts = node.spokenOver
                        if (parts != null) SpokenOverAnswer(parts, text = answer) else answer(replyText, false)
                    }
                }
                if (offered) ErrandOffer(node.id, node.content, node.toolCallsMeta, app, models)
                if (model.isOwner && !model.isLLMPending) ErrandAgreed(node.toolCallsMeta, app)
                if (errandResult != null) ErrandUnderResult(errandResult, errandParts?.sections ?: emptyList(), app, onLink)
            }
            if (model.isOwner && !model.isLLMPending) {
                Box(Modifier.padding(top = 18.dp)) {
                    KebabMenu(buildList {
                        add(BubbleAction("Edit") { model.beginEdit(model.target(node)) })
                        add(BubbleAction("Delete", destructive = true) { model.beginDelete(model.target(node)) })
                        if (model.offersGleanInMenu(true, false, node.systemPrompt.isSystemPrompt, node.aiUsage, model.isLLMPending)) {
                            add(BubbleAction(ThreadModel.GLEAN_MENU_LABEL) { model.gleanFromMenu(model.gleanTarget) })
                        }
                    })
                }
            } else {
                Box(Modifier.width(26.dp))
            }
        }
        // Author · via · date · replies; then Pin and the private-reply note.
        FlowRow(Modifier.padding(bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            val meta = LooreType.meta
            val name = focalAuthorName(node)
            Text(name, style = meta, color = c.textMuted)
            node.origin?.takeIf { it.isNotEmpty() }?.let {
                Text("·", style = meta, color = c.border)
                Text("via $it", style = meta, color = c.textMuted)
            }
            Text("·", style = meta, color = c.border)
            Text(LooreDateFormat.dateTime(node.createdAt), style = meta, color = c.textMuted)
            Text("·", style = meta, color = c.border)
            Text(if (node.childCount == 1) "1 reply" else "${node.childCount} replies", style = meta, color = c.textMuted)
        }
        Row(Modifier.padding(bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            if (model.isOwner && node.privacyLevel != PrivacyLevel.PRIVATE) {
                LooreButton(
                    if (node.pinnedAt != null) "Unpin" else "Pin",
                    model::togglePin,
                    kind = ButtonKind.QUIET,
                    enabled = model.canPin && !state.pinLoading,
                    modifier = Modifier.semantics { contentDescription = model.pinTitle }.testTag("thread.pin"),
                )
            }
            // The speaker and download buttons (the iPhone's NodeAudioControls, §3.20).
            val user = app.user.collectAsState().value
            val isPublic = node.privacyLevel == PrivacyLevel.PUBLIC
            val ownRecording = user?.paymentsEnabled == true && node.hasOriginalAudio && node.user?.id == user.id
            // Speech or a recording already stored plays and downloads whatever the AI usage
            // (Peter, 2026-12-14); off only where no new speech may be made and nothing is stored.
            org.loore.app.feature.listen.SpeakerButton(
                org.loore.core.audio.ListenTarget.Node(node.id), node.content, voiceMode = user?.voiceModeEnabled == true,
                isPublic = isPublic, aiUsage = node.aiUsage, ownRecording = ownRecording,
                accountAIUsage = user?.defaultAIUsage, hasTTS = node.hasTTS, hasRecording = node.hasOriginalAudio,
                onTtsGenerated = model::ttsGenerated,
            )
            org.loore.app.feature.listen.DownloadAudioButton(
                node.id, voiceMode = user?.voiceModeEnabled == true, isPublic = isPublic, aiUsage = node.aiUsage, ownRecording = ownRecording,
                hasTTS = node.hasTTS, hasRecording = node.hasOriginalAudio,
            )
            if (model.focalShowsPrivateReplyNote) {
                Text(SharedThread.PRIVATE_REPLY_NOTE, style = LooreType.meta, color = c.textMuted)
            }
        }
    }
}

/** A reply being written: its text so far without quote markers or share fences, else what it is doing. */
@Composable
private fun PendingReply(model: ThreadModel, state: ThreadModel.State) {
    val c = Loore.colors
    val text = BubblePreview.stripQuoteMarkers(state.streamText)
        .lines().filterNot { it.trimStart().startsWith(":::") }.joinToString("\n").trim()
    Column(Modifier.testTag("thread.pending")) {
        if (text.isNotEmpty()) Text(text, style = LooreType.sans(16.8f), color = c.textPrimary)
        val doing = if (model.isBatchWait) "Processing" else if (model.isReadReply) "Gleaning" else "Thinking"
        Text(if (text.isEmpty()) "$doing…" else "…", style = LooreType.sans(14f, FontWeight.Normal), color = c.accent,
            modifier = Modifier.padding(top = 8.dp))
    }
}

/** The AI reply row: LLM Response for its owner, or what the pending reply is doing. */
@Composable
private fun ReplyActions(
    model: ThreadModel,
    models: SessionModels,
    node: NodeDetail,
    state: ThreadModel.State,
    craftMode: Boolean,
    autoGenerate: Boolean,
) {
    val c = Loore.colors
    val inFlight by model.llmRequestsInFlight.collectAsState()
    Row(Modifier.padding(start = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        when {
            model.isLLMPending -> Text("Generating…", style = LooreType.sans(13.6f), color = c.textMuted)
            state.llmRequesting || node.id in inFlight -> Text("Waiting for AI…", style = LooreType.sans(13.6f), color = c.textMuted)
            model.showCraftBar(craftMode, autoGenerate) -> {
                LooreButton("LLM Response", model::llmResponsePressed, kind = ButtonKind.PRIMARY,
                    modifier = Modifier.testTag("thread.llmResponse"))
                ModelPickerButton(
                    catalog = models.modelCatalog,
                    nodeId = node.id,
                    selected = state.selectedModel,
                    onSuggested = model::modelSuggested,
                    onPick = model::modelPicked,
                )
            }
        }
    }
    // Glean with its own picker (read models only), on every turn of a Glean-card thread and the Glean entry.
    if (model.readActions()) {
        val readLoading by model.readLoading.collectAsState()
        val readModel by model.readModel.collectAsState()
        val user by models.app.user.collectAsState()
        Row(Modifier.padding(start = 8.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            ThreadGleanButton(model, models.app, enabled = !readLoading)
            ModelPickerButton(
                catalog = models.modelCatalog,
                nodeId = model.gleanTarget,
                selected = readModel,
                onSuggested = model::readModelSuggested,
                onPick = model::readModelPicked,
                purpose = org.loore.core.feature.ModelPurpose.READ,
                refreshKey = user?.profileBothProviders to user?.profileProvider,
            )
        }
    }
}

/** A gleaning's head (`ReadReplyViews.swift`): "Today's gleanings", the count line or the empty day, the read state. */
@Composable
private fun GleaningHead(model: ThreadModel, node: NodeDetail) {
    val c = Loore.colors
    Column(Modifier.padding(bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        when {
            model.gleaningFailed -> {
                Text("This gleaning didn't come through.", style = LooreType.serif(20f), color = c.textPrimary)
                node.llmTaskError?.takeIf { it.isNotEmpty() }?.let { Text(it, style = LooreType.sans(13.6f), color = c.textMuted) }
            }
            model.gleaningEmpty -> {
                Text("Nothing worth your time today.", style = LooreType.serif(20f), color = c.textPrimary)
                val tweets = (node.readWindow?.get("tweets") as? kotlinx.serialization.json.JsonPrimitive)?.content?.toIntOrNull() ?: 0
                Text(ThreadModel.emptyDayDetail(tweets), style = LooreType.sans(13.6f), color = c.textMuted)
            }
            model.gleaningDone -> {
                Text(ThreadModel.GLEANINGS_TITLE, style = LooreType.serif(20f), color = c.textPrimary)
                model.gleaningsSubline?.let { Text(it, style = LooreType.sans(13.6f), color = c.textMuted) }
                val ids = model.readPickIds
                ThreadModel.readStateText(model.readPicksUnread, ids.size, model.readPicksLoaded)?.let { line ->
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(line, style = LooreType.sans(13f), color = c.textSecondary)
                        if (model.readPicksUnread > 0 && model.isOwner) {
                            LooreButton("Mark all as read", model::markAllPicksRead, kind = ButtonKind.LINK)
                        }
                    }
                }
            }
        }
    }
}

/** How close the next AI reply is to the thread's limit (#648): the notice, or the limit with a new thread. */
@Composable
private fun ThreadLengthNotice(model: ThreadModel) {
    val c = Loore.colors
    val length = model.threadLength ?: return
    Column(
        Modifier.padding(start = 8.dp, top = 10.dp).fillMaxWidth()
            .border(1.dp, c.border, RoundedCornerShape(LooreRadius.small)).padding(14.dp)
            .testTag("thread.length"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            if (length == ThreadLength.LIMIT) model.threadLimitText else ThreadLength.NOTICE_TEXT,
            style = LooreType.sans(14f), color = c.textSecondary,
        )
        LooreButton(ThreadLength.NEW_THREAD_LABEL, model::startNewThread)
    }
}

/** A reply row: its card or a separator, indented by its level's guides with their rules. */
@Composable
private fun ReplyRow(model: ThreadModel, row: ChildRow, openNode: (Int) -> Unit, severalGleanSources: Boolean) {
    val c = Loore.colors
    Row(Modifier.widthIn(max = 760.dp).height(IntrinsicSize.Min)) {
        row.guides.forEachIndexed { index, indented ->
            if (indented) {
                Box(Modifier.width(ChildRow.MARGIN.dp))
                if (!(row.isSeparator && index == row.guides.size - 1)) {
                    Box(Modifier.width(ChildRow.RULE.dp).fillMaxHeight().background(c.border))
                    Box(Modifier.width(ChildRow.PADDING.dp))
                }
            }
        }
        val node = row.node
        Box(Modifier.weight(1f).padding(vertical = 8.dp)) {
            if (node == null) {
                HairlineDivider(Modifier.height(1.dp))
            } else {
                BubbleCard(
                    BubbleData.of(node).copy(privateReplyNote = model.showsPrivateReplyNote(node, row.parentPrivacy)),
                    onOpen = { openNode(node.id) },
                    actions = actions(model, model.target(node),
                        model.ownedByMe(node.userId, node.parentUserId, node.nodeType) && !node.deleted && !node.inaccessible,
                        node.systemPrompt.isSystemPrompt),
                    severalGleanSources = severalGleanSources,
                )
            }
        }
    }
}

/** The page's sheets and dialogs: Reply, Edit Text, the prompt question, Delete (`ThreadSheets.swift`). */
@Composable
private fun ThreadSheets(model: ThreadModel, app: AppState, models: SessionModels, state: ThreadModel.State) {
    val craftMode = app.capabilities.craftMode
    ToolApprovalDialog(model.approvals, models.scope)
    state.replyTarget?.let { target ->
        NodeFormSheet(
            title = "Reply",
            key = "sheet/reply/${target.id}",
            config = NodeFormConfig(
                parentId = target.id, parentPrivacy = target.privacy, replyAIUsage = target.aiUsage,
                hidePowerFeatures = !craftMode,
            ),
            app = app,
            models = models,
            onSuccess = model::replySent,
            onClose = model::cancelReply,
        )
    }
    val editing = state.editTarget
    if (editing != null && state.showEditForm) {
        NodeFormSheet(
            title = "Edit Text",
            key = "sheet/edit/${editing.id}",
            config = NodeFormConfig(
                edit = NodeFormConfig.Edit(
                    nodeId = editing.id, initialContent = editing.content, initialPrivacy = editing.privacy,
                    initialAIUsage = editing.aiUsage, detachPrompt = editing.hasPromptArtifact,
                    hasGeneratedTTS = editing.hasTTS, hasChildren = editing.hasChildren, trainRefused = editing.trainRefused,
                ),
            ),
            app = app,
            models = models,
            onSuccess = { result -> models.scope.launch { model.editSaved(result) } },
            onClose = model::cancelEdit,
            onSavedMeanwhile = { result -> models.scope.launch { model.editSavedMeanwhile(result) } },
        )
    }
    if (state.showPromptEditConfirm) {
        LooreDialog("Edit prompt for this thread only?", model::cancelEdit) {
            DialogBodyText("This changes the system prompt in this conversation only. Future threads won't be affected, and updates to your prompt template won't reach this thread anymore.")
            Text("To edit the template for all future threads, go to Prompts.", style = LooreType.sans(13.1f), color = Loore.colors.textMuted)
            LooreButton("Prompts", {
                model.cancelEdit()
                app.open(AppRoute.Prompts)
            }, kind = ButtonKind.LINK)
            DialogButtons {
                LooreButton("Cancel", model::cancelEdit)
                LooreButton("Edit for this thread", model::confirmPromptEdit, kind = ButtonKind.PRIMARY)
            }
        }
    }
    val deleting = state.deleteTarget
    if (deleting != null) {
        LooreDialog("Delete node?", model::cancelDelete, dismissible = !state.deleteChecking) {
            if (deleting.hasChildren) {
                DialogBodyText("This node has replies. Choose how to handle them:")
                ChoiceButton("Delete this node only", "Replies stay; this node becomes a placeholder.", enabled = !state.deleteChecking) {
                    model.confirmDelete(withDescendants = false)
                }
                ChoiceButton("Delete this node and all my replies", "Other users' replies are kept (they own them).",
                    accent = true, enabled = !state.deleteChecking) { model.confirmDelete(withDescendants = true) }
            } else {
                DialogBodyText("Content and edit history will be removed.")
                ChoiceButton("Delete", accent = true, enabled = !state.deleteChecking) { model.confirmDelete(withDescendants = false) }
            }
            ChoiceButton("Cancel", enabled = !state.deleteChecking, onClick = model::cancelDelete)
        }
    }
    if (state.pendingPromptDelete != null) {
        val listedIn = if (model.threadRootIsPublic) "your public page" else "your Log"
        LooreDialog("Delete the system prompt too?", model::cancelDelete) {
            DialogBodyText("After this, nothing is left in the session but its system prompt, and $listedIn would list the session by the prompt's text.")
            ChoiceButton("Also delete the system prompt", "The whole session leaves $listedIn.", accent = true) {
                model.confirmPromptDelete(includePrompt = true)
            }
            ChoiceButton("Keep the system prompt", "You can continue the session from it.") { model.confirmPromptDelete(includePrompt = false) }
            ChoiceButton("Cancel", onClick = model::cancelDelete)
        }
    }
}
