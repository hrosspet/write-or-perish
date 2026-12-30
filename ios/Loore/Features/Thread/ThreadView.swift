import SwiftUI

/// The thread screen (`/node/<id>`, web `NodeDetail`, map D §1): ancestors,
/// the focal card with its footer and actions, the inline reply form, and
/// the focal node's whole reply tree.
struct ThreadView: View {
    let nodeId: Int
    let awaitLLM: Int?

    @Environment(AppState.self) private var app
    @State private var model: ThreadModel?
    @State private var appearedBefore = false
    @AppStorage(DefaultsKey.autoGenerate) private var autoGenerate = true

    var body: some View {
        Group {
            if let model {
                ThreadContent(model: model, autoGenerate: $autoGenerate)
            } else {
                // The frame or two before `.task` makes the model (the page is sliding in):
                // nothing yet. A node fetched before the page opened (NodePrefetch) then
                // shows at once; any other shows "Loading node..." while it loads.
                Color.clear
            }
        }
        // The whole page, also while loading (the background was only behind the line).
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .loorePageBackground()
        .navigationBarTitleDisplayMode(.inline)
        .navigationTitle(model?.tabTitle ?? "Thread")
        .toolbar { ToolbarItem(placement: .principal) { Text("") } }
        .task {
            if model == nil {
                let m = ThreadModel(nodeId: nodeId, awaitLLM: awaitLLM, app: app)
                model = m
                await m.start()
            }
        }
        .onAppear {
            if appearedBefore, let model { Task { await model.reload() } }
            appearedBefore = true
        }
        .onDisappear { model?.stop() }
    }
}

/// The page of a thread is a plain stack, not one lazy stack as until 2026-12-24:
///
/// - The app hung: a reply that had come while its thread lay under another page was drawn on
///   Back, and with VoiceOver on, or while a UI test read the screen, SwiftUI laid the lazy
///   stack out without end. Seen on an iPhone SE, at some lengths of the entry only;
///   which part of the page does it was not found (`ThreadHangTests`).
/// - A lazy stack guesses the height of the rows it has not drawn from those it has. At the
///   end of a long entry the page jumped back to the entry's beginning (`ThreadOpensTests`).
///
/// The replies below are a lazy stack of their own: with two or more side by side drawn at
/// once, some texts made SwiftUI lay the whole page out again at every letter typed in the
/// reply form (iPhone SE, 47 to 280 ms a letter).
///
/// With many entries above, the page is the one lazy stack it was. All of them drawn at once
/// take too long, and a lazy stack of their own moved the page when it corrected its guess.
/// So the hang is still possible there.
enum ThreadRows {
    /// Heuristic: with 30 rows drawn at once the page's first drawing took 0.36 s in the
    /// simulator (lazy: 0.21 s), with 60 it took 0.9 s.
    static let mostAbove = 30
}

private struct ThreadContent: View {
    @Bindable var model: ThreadModel
    @Binding var autoGenerate: Bool
    @Environment(AppState.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var scrolledToFocal = false
    @State private var formToken = 0
    /// The reply form's action row above the keyboard while its text has focus.
    @State private var pinnedActions = PinnedFormActions()

    private var craftMode: Bool { app.capabilities.craftMode }

    /// Another node of this thread: its page opens once its data is in (no loading page).
    private func openNode(_ id: Int) {
        model.openThread(id, awaitLLM: nil)
    }

    /// The page's rows (`ThreadRows`). The long page has to stay what it was: every row of it a
    /// child of the one lazy stack.
    @ViewBuilder
    private func rows(_ node: NodeDetail) -> some View {
        if model.isLong {
            LazyVStack(alignment: .leading, spacing: 0) {
                sharedBanner
                header(node)
                rowsAbove(node)
                focalLine(node)
                approvalsLine
                focalSection(node)
                HairlineDivider().padding(.vertical, 8)
                rowsBelow(node)
            }
        } else {
            VStack(alignment: .leading, spacing: 0) {
                sharedBanner
                header(node)
                rowsAbove(node)
                focalLine(node)
                approvalsLine
                focalSection(node)
                HairlineDivider().padding(.vertical, 8)
                LazyVStack(alignment: .leading, spacing: 0) { rowsBelow(node) }
            }
        }
    }

    /// Someone else's entry, shared with me (Circles).
    @ViewBuilder
    private var sharedBanner: some View {
        if model.isForeignShared, let audience = model.audience {
            SharedEntryBanner(audience: audience, onLeave: {
                Task { await model.beginLeave() }
            }, onTells: { on in await model.setTells(on) })
            .padding(.bottom, 14)
        }
    }

    private func rowsAbove(_ node: NodeDetail) -> some View {
        ForEach(Array(node.ancestors.enumerated()), id: \.element.id) { index, ancestor in
            BubbleView(data: bubbleData(ancestor, at: index), actions: actions(model.target(ancestor),
                       userId: ancestor.userId, parentUserId: ancestor.parentUserId, nodeType: ancestor.nodeType,
                       humanOwnerUsername: ancestor.humanOwnerUsername,
                       deleted: ancestor.deleted, isSystemPrompt: ancestor.systemPrompt.isSystemPrompt)) {
                openNode(ancestor.id)
            }
            .padding(.vertical, 8)
        }
    }

    private func focalLine(_ node: NodeDetail) -> some View {
        HairlineDivider().padding(.top, node.ancestors.isEmpty ? 0 : 2)
            .id("focal")
    }

    private var approvalsLine: some View {
        ToolApprovalsLine(model: model.approvals)
            .padding(.leading, 8)
            .padding(.top, 8)
    }

    private func rowsBelow(_ node: NodeDetail) -> some View {
        ForEach(ChildRow.flatten(node.children, parentPrivacy: node.privacyLevel)) { row in
            ChildRowView(row: row) { child in
                AnyView(BubbleView(data: bubbleData(child, parentPrivacy: row.parentPrivacy),
                                   actions: actions(model.target(child), userId: child.userId,
                                                    parentUserId: child.parentUserId, nodeType: child.nodeType,
                                                    humanOwnerUsername: child.humanOwnerUsername,
                                                    deleted: child.deleted,
                                                    isSystemPrompt: child.systemPrompt.isSystemPrompt)) {
                    openNode(child.id)
                })
            }
        }
    }

    var body: some View {
        if model.loading {
            LoadingLine(text: "Loading node...")
        } else if let error = model.pageError {
            ScrollView { ErrorLine(text: error).padding(.horizontal, LooreSpacing.gutter) }
        } else if let node = model.node {
            ScrollViewReader { proxy in
                ScrollView {
                    rows(node)
                    .padding(.horizontal, 12)
                    .padding(.top, 8)
                    .padding(.bottom, 48)
                    .looreReadableWidth()
                }
                .scrollDismissesKeyboard(.interactively)
                // The reply form sits 12 + 8 points in from the edge (content, focal section).
                .pinsNodeFormActions(pinnedActions, proxy: proxy, horizontalPadding: 20,
                                     readableWidth: LooreSpacing.maxContentWidth, background: LooreColor.bgDeep)
                .task(id: node.id) {
                    // Once per focal node, after the first layout (web: scrollIntoView, block start).
                    guard !scrolledToFocal, !node.ancestors.isEmpty else { return }
                    scrolledToFocal = true
                    try? await Task.sleep(nanoseconds: 600_000_000)
                    withAnimation(reduceMotion ? nil : LooreMotion.quick) { proxy.scrollTo("focal", anchor: .top) }
                }
            }
            .modifier(ThreadSheets(model: model, autoGenerate: $autoGenerate))
            // With a choice of Glean sources (NEWS_GLEAN_V1) the ⋯ menu and the
            // list beside Glean show what is waiting in each: asked for once the
            // page is in, the last answer kept for every Glean control.
            .task(id: model.gleanSources.count > 1 && model.isOwner) {
                if model.gleanSources.count > 1 && model.isOwner { app.refreshGleanWaiting() }
            }
        }
    }

    private func bubbleData(_ ancestor: AncestorNode, at index: Int) -> BubbleData {
        var data = BubbleData(ancestor)
        data.privateReplyNote = model.showsPrivateReplyNote(ancestorAt: index)
        return data
    }

    private func bubbleData(_ child: TreeNode, parentPrivacy: PrivacyLevel?) -> BubbleData {
        var data = BubbleData(child)
        data.privateReplyNote = model.showsPrivateReplyNote(child, parentPrivacy: parentPrivacy)
        return data
    }

    private func actions(_ target: NodeTarget, userId: Int?, parentUserId: Int?, nodeType: NodeType,
                         humanOwnerUsername: String? = nil,
                         deleted: Bool = false, isSystemPrompt: Bool = false) -> [BubbleAction] {
        var list = [BubbleAction(label: "Reply", kind: .reply) { model.beginReply(target) }]
        if model.ownedByMe(userId: userId, parentUserId: parentUserId, nodeType: nodeType,
                           humanOwnerUsername: humanOwnerUsername) {
            list.append(BubbleAction(label: "Edit") { model.beginEdit(target) })
            list.append(BubbleAction(label: "Delete", destructive: true) { model.beginDelete(target) })
            if model.offersGleanInMenu(owned: true, deleted: deleted, isSystemPrompt: isSystemPrompt,
                                       aiUsage: target.aiUsage) {
                list.append(gleanMenuAction(target.id))
            }
        }
        return list
    }

    /// "Glean for this reflection" (#435): the way to glean in a thread not started
    /// from the Glean card, at any time, on the server's default model. With more
    /// than one source (NEWS_GLEAN_V1) it opens one entry per source, each with
    /// what is waiting there and a check on the user's source: the iPhone's thread
    /// has no Glean group at its top (the web's), so the menu is where the source is
    /// chosen; an entry gleans its source and remembers it. With one source it
    /// gleans that one, as before.
    private func gleanMenuAction(_ id: Int) -> BubbleAction {
        let sources = model.gleanSources
        guard sources.count > 1 else {
            return BubbleAction(label: ThreadModel.gleanMenuLabel) { model.gleanFromMenu(under: id) }
        }
        let chosen = model.userSource
        return BubbleAction(label: ThreadModel.gleanMenuLabel, children: sources.map { source in
            BubbleAction(label: source.name, subtitle: app.gleanWaiting?[source.key],
                         checked: source.key == chosen) {
                model.gleanFromMenu(under: id, source: source.key)
            }
        })
    }

    // MARK: Header

    private func header(_ node: NodeDetail) -> some View {
        AdaptiveStack(spacing: 16, verticalSpacing: 12, alignment: .bottom) {
            Text("Thread")
                .font(LooreFont.serif(28.8, .light, relativeTo: .largeTitle))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            // Voice Mode shows on every owned thread: where AI usage is `none` the
            // Voice screen says why it is closed. Auto-generate keeps the AI-usage
            // rule. Glean is not up here (#435): it is in the action row of a
            // Glean-card thread, else in the entry's ⋯ menu.
            if model.isOwner && !model.isPublicThread && !model.isForeignShared {
                VStack(alignment: .trailing, spacing: 6) {
                    TopRightButton(title: model.voiceLoading ? "Starting…" : "Voice Mode") {
                        Image(systemName: "mic.fill").font(.system(size: 11)).accessibilityHidden(true)
                    } action: { model.startVoice() }
                    .disabled(model.voiceLoading)
                    .accessibilityHint("Continue this conversation by voice")
                    if craftMode && node.aiUsage != .off && !model.accountAIOff {
                        // A circles thread: off and locked; the stored choice is kept
                        // (public threads have no header controls at all).
                        let locked = model.isSharedThread
                        let on = model.autoGenerateActive(autoGenerate)
                        TopRightButton(title: "Auto-generate") {
                            LoorePillSwitch(isOn: on)
                        } action: { autoGenerate.toggle() }
                        .disabled(locked)
                        .opacity(locked ? 0.5 : 1)
                        .accessibilityValue(on ? "On" : "Off")
                        .accessibilityHint(locked ? SharedThread.autoGenerateOffHint
                                           : autoGenerate ? "Auto-generate is on — tap to turn off"
                                           : "Auto-generate is off — tap to turn on")
                        if locked {
                            // Why the switch is dimmed (VoiceOver reads it as the hint).
                            Text(SharedThread.autoGenerateOffHint)
                                .font(LooreFont.sans(11.5, .light))
                                .foregroundStyle(LooreColor.textMuted)
                                .multilineTextAlignment(.trailing)
                                .frame(maxWidth: 200, alignment: .trailing)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityHidden(true)
                        }
                    }
                }
            }
        }
        .padding(.bottom, 12)
    }

    // MARK: Focal section

    @ViewBuilder
    private func focalSection(_ node: NodeDetail) -> some View {
        let showCraftBar = model.showCraftBar(craftMode: craftMode, autoGenerate: autoGenerate)
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .center, spacing: 4) {
                FocalCard(model: model, node: node)
                if model.isOwner {
                    KebabMenu(actions: focalActions(node))
                    .accessibilityIdentifier("thread.focalKebab")
                } else {
                    Color.clear.frame(width: KebabMenu.width)
                }
            }
            .padding(.top, 18)
            .padding(.bottom, 10)
            VStack(alignment: .leading, spacing: 0) {
                NodeFooterView(username: node.authorUsername, createdAt: node.createdAt, childCount: node.childCount,
                               humanOwnerUsername: humanOwner(node), llmModel: node.llmModel, llmLabel: node.llmLabel,
                               byLoore: node.byLoore, origin: node.origin,
                               isPublic: node.privacyLevel == .public) {
                    // A shared entry (Circles): who can read it and its replies.
                    if let audience = model.audience {
                        CircleReadersButton(audience: audience, me: app.user?.username)
                    }
                    Button(action: model.togglePin) {
                        Image(systemName: node.pinnedAt != nil ? "pin.fill" : "pin")
                            .font(.system(size: 11))
                            .foregroundStyle(node.pinnedAt != nil ? LooreColor.accent : LooreColor.textMuted)
                            .frame(minWidth: 24, minHeight: 28)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!model.canPin || model.pinLoading)
                    .opacity(model.canPin ? 1 : 0.35)
                    .accessibilityLabel(model.pinTitle)
                    NodeAudioControls(nodeId: node.id, content: node.content, isPublic: node.privacyLevel == .public,
                                      aiUsage: node.aiUsage, hasTTS: node.hasTTS,
                                      hasRecording: node.hasOriginalAudio,
                                      onTtsGenerated: { model.ttsGenerated() },
                                      ownRecording: app.user?.paymentsEnabled == true && node.hasOriginalAudio
                                          && node.user?.id == app.user?.id)
                }
                if model.focalShowsPrivateReplyNote {
                    PrivateReplyNote()
                }
                if model.isCircleThread {
                    sharedAIReplyArea(node, showControl: showCraftBar && !(model.inReadThread && !model.readReplyAbove))
                } else if showCraftBar && !(model.inReadThread && !model.readReplyAbove) {
                    llmResponseRow(node).padding(.top, 8)
                }
                if model.readActions(craftMode: craftMode) {
                    readRow(node).padding(.top, 8)
                }
                if model.llmTaskNodeId != nil && !showCraftBar && !model.isLLMPending {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.mini).tint(LooreColor.textMuted)
                        Text(model.llmPollStatus == .pending ? "Waiting for AI…" : "Generating…")
                    }
                    .font(LooreFont.sans(12.5, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .padding(.top, 8)
                }
            }
            .padding(.bottom, 10)
            if let length = model.threadLength {
                ThreadLengthNotice(state: length, limitText: model.threadLimitText,
                                   onNewThread: model.startNewThread)
                    .padding(.top, 4)
                    .padding(.bottom, 8)
            }
            NodeFormView(config: inlineConfig(node), onSavedMeanwhile: { result in
                // Under a read reply the server makes the reply itself.
                if !model.isReadReply {
                    Task { await model.inlineReplySavedMeanwhile(result, autoGenerate: $autoGenerate) }
                }
            }) { result in
                formToken += 1
                if model.readReplyMessage {
                    model.readReplySent(result)
                } else {
                    Task { await model.inlineReplySent(result, autoGenerate: $autoGenerate) }
                }
            }
            .id("\(formToken)-\(craftMode)") // a new form when sent or when craft mode flips
            .padding(.top, 4)
            .padding(.bottom, 12)
        }
        .padding(.leading, 8)
    }

    /// AI replies in a shared thread (Circles): for a reader, what happens to
    /// a typed reply and to an AI reply; why no AI reply can be generated,
    /// when AI usage closes it; and the AI-reply control, for every member under
    /// their own nodes (the public rule). An AI reply is its requester's alone until they share it
    /// (Peter, 2026-11-12), so there is no choice of who reads it here.
    private func sharedAIReplyArea(_ node: NodeDetail, showControl: Bool) -> some View {
        let offReason = model.aiReplyOffReason
        return VStack(alignment: .leading, spacing: 10) {
            if model.isForeignShared && !model.isLLMPending {
                Text(model.isOwner ? CirclesWording.foreignSharedNote : CirclesWording.foreignSharedNoteOthers)
                    .font(LooreFont.sans(12.8, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if showControl, let offReason {
                Text(offReason)
                    .font(LooreFont.sans(12.8, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("thread.aiReply.reason")
            }
            if showControl {
                llmResponseRow(node, offReason: offReason, showPicker: craftMode)
            }
        }
        .padding(.top, 8)
    }

    private func focalActions(_ node: NodeDetail) -> [BubbleAction] {
        var list = [
            BubbleAction(label: "Edit") { model.beginEdit(model.target(focal: node)) },
            BubbleAction(label: "Delete", destructive: true) { model.beginDelete(model.target(focal: node)) },
        ]
        if model.offersGleanInMenu(owned: true, deleted: false, isSystemPrompt: node.systemPrompt.isSystemPrompt,
                                   aiUsage: node.aiUsage, pending: model.isLLMPending)
            && !model.readLoading && !NodePrefetch.shared.isPending {
            list.append(gleanMenuAction(model.gleanTarget))
        }
        return list
    }

    private func inlineConfig(_ node: NodeDetail) -> NodeFormConfig {
        var config = NodeFormConfig(parentId: node.id, parentPrivacy: node.privacyLevel,
                                    parentAIUsage: node.replyAIUsage ?? node.aiUsage,
                                    hidePowerFeatures: !craftMode, hideAudioUpload: !craftMode, compact: true,
                                    placeholder: model.readReplyMessage ? "Ask about these picks, or say what you make of them…"
                                        : "Type what's on your mind…")
        config.parentOwned = model.isOwner
        config.parentAudience = model.audience
        config.showsCaretAgain = !model.isLong
        if model.readReplyMessage {
            config.submitOverride = { [model, autoGenerate] submission in
                try await model.submitReadReply(submission, autoGenerate: autoGenerate)
            }
        }
        return config
    }

    /// An AI reply's human owner (walk the ancestors for the nearest user node).
    private func humanOwner(_ node: NodeDetail) -> String? {
        if let human = node.humanOwnerUsername, !human.isEmpty { return human }
        guard node.nodeType == .llm, node.parentUserId != nil else { return nil }
        return node.ancestors.last(where: { $0.nodeType != .llm })?.username
    }

    /// Glean with its model picker (#435): a Glean-card thread, for everyone who
    /// gleans (the read models of both providers; the default is the glean model
    /// set for the user's provider, from `suggested-model?purpose=read`). With more
    /// than one source (NEWS_GLEAN_V1) Glean names its source and a small arrow
    /// beside it lists the sources: [Glean: News ▾ | model ▾].
    private func readRow(_ node: NodeDetail) -> some View {
        // Another node is loading (NodePrefetch): a second press would start a second glean.
        let busy = model.readLoading || model.llmRequesting || model.llmTaskNodeId != nil || NodePrefetch.shared.isPending
        return AdaptiveStack(spacing: 0, verticalSpacing: 6) {
            GleanSourceCell(model: model, busy: busy)
            ModelPicker(nodeId: node.id, selectedModel: $model.readModel, purpose: .read, disabled: busy,
                        onPick: { [model] id in model.readModelPicked(id) })
                .padding(.leading, -1)
            Spacer(minLength: 0)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    /// The AI-reply control. `offReason`: a shared thread where AI usage
    /// closes it (shown disabled; the sentence stands above it). `showPicker`
    /// false leaves the model picker out: the request then names no model,
    /// and the server runs the reply on the user's own (`resolve_chat_model`).
    private func llmResponseRow(_ node: NodeDetail, offReason: String? = nil, showPicker: Bool = true) -> some View {
        let working = model.llmRequesting || model.llmTaskNodeId != nil
        // Another node is loading (NodePrefetch): disabled too, as a second press would
        // start a second reply, but without the button's own spinner.
        let busy = working || NodePrefetch.shared.isPending
        let underReadReply = model.isReadReply && node.llmTaskStatus == .completed
        let off = busy || underReadReply || offReason != nil
        let trailingRadius: CGFloat = showPicker ? 0 : LooreRadius.control
        return AdaptiveStack(spacing: 0, verticalSpacing: 6) {
            Button(action: model.aiReplyPressed) {
                HStack(spacing: 8) {
                    if working { ProgressView().controlSize(.mini).tint(LooreColor.textSecondary) }
                    Text(model.llmRequesting ? "Requesting…"
                         : model.llmTaskNodeId != nil ? (model.llmPollStatus == .pending ? "Waiting for AI…" : "Generating…")
                         : "LLM Response")
                }
                .font(LooreFont.button)
                .foregroundStyle(LooreColor.textSecondary)
                .padding(.vertical, 10)
                .padding(.horizontal, 16)
                .overlay(UnevenRoundedRectangle(topLeadingRadius: LooreRadius.control, bottomLeadingRadius: LooreRadius.control,
                                                bottomTrailingRadius: trailingRadius, topTrailingRadius: trailingRadius)
                    .strokeBorder(LooreColor.border))
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(off)
            .opacity(off ? 0.45 : 1)
            .accessibilityHint(offReason ?? (underReadReply
                               ? "To chat about the gleaning, send your reply first."
                                 + (model.readActions(craftMode: craftMode) ? " To glean again, use Glean." : "")
                               : ""))
            .accessibilityIdentifier("thread.llmResponse")
            if showPicker {
                ModelPicker(nodeId: node.id, selectedModel: $model.selectedModel, disabled: off,
                            onPick: { [model] id in model.modelPicked(id) })
                    .padding(.leading, -1)
            }
            Spacer(minLength: 0)
        }
        .fixedSize(horizontal: false, vertical: true)
    }
}

/// Long threads (#648), above the reply form: from 90 % of the limit a calm
/// notice; at the limit why no AI reply follows here, with the way to a new
/// thread. Writing below still works. No price, no numbers.
struct ThreadLengthNotice: View {
    let state: ThreadLength
    var limitText: String = ThreadLength.limitText
    let onNewThread: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(state == .limit ? limitText : ThreadLength.noticeText)
                .font(LooreFont.sans(14.4, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(4)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(ThreadLength.newThreadLabel, action: onNewThread)
                .buttonStyle(state == .limit ? .loorePrimary : .looreLink)
                .accessibilityIdentifier("thread.newThread")
        }
        .padding(.vertical, 14)
        .padding(.horizontal, 16)
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.small))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.small)
            .strokeBorder(state == .limit ? LooreColor.accent : LooreColor.border))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(state == .limit ? "thread.lengthLimit" : "thread.lengthNotice")
    }
}

/// Glean in the action row (web `GleanSourceGroup`'s name and arrow). The name
/// gleans the source it names, one press as Glean always was. With more than one
/// enabled source (NEWS_GLEAN_V1) a small arrow beside it opens the list of
/// sources, each with what is waiting there (`GET /api/read/sources`, asked when
/// the cell appears and when the list opens; the list never waits for it), the
/// look of the model picker's list. Choosing one makes it Glean's source here and
/// remembers it for the user. With one source there is no arrow and the button
/// reads "Glean", as before.
private struct GleanSourceCell: View {
    @Bindable var model: ThreadModel
    let busy: Bool
    @Environment(AppState.self) private var app
    @State private var open = false

    var body: some View {
        let sources = model.gleanSources
        let several = sources.count > 1
        let current = sources.first { $0.key == model.groupSource }
        HStack(spacing: 0) {
            Button { model.gleanHere() } label: {
                Text(model.readLoading ? "Starting…" : model.readLabel)
                    .font(LooreFont.button)
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineLimit(1)
                    .padding(.vertical, 10)
                    .padding(.leading, 16)
                    .padding(.trailing, several ? 6 : 16)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(busy)
            .accessibilityHint(model.readTitle)
            .accessibilityIdentifier("thread.glean")
            if several {
                Button {
                    open = true
                    app.refreshGleanWaiting()
                } label: {
                    Image(systemName: "chevron.down")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(LooreColor.textMuted)
                        .padding(.leading, 8)
                        .padding(.trailing, 14)
                        .frame(maxHeight: .infinity)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(busy)
                .accessibilityLabel("Glean source: \(current?.name ?? "")")
                .accessibilityHint("Choose what Glean reads")
                .accessibilityIdentifier("thread.gleanSource")
                .popover(isPresented: $open, attachmentAnchor: .rect(.bounds), arrowEdge: .bottom) {
                    GleanSourceList(sources: sources, selected: model.groupSource, waiting: app.gleanWaiting) { key in
                        model.gleanSourceListChose(key)
                        open = false
                    }
                    .presentationCompactAdaptation(.popover)
                }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        // The name and its arrow read as one cell, joined to the picker on the right.
        .overlay(UnevenRoundedRectangle(topLeadingRadius: LooreRadius.control, bottomLeadingRadius: LooreRadius.control)
            .strokeBorder(LooreColor.border))
        .task(id: several) { if several { app.refreshGleanWaiting() } }
    }
}

/// The list of Glean's sources (the model picker's look): the name, what is
/// waiting there in a muted line once the server has said, and a check on the one
/// Glean reads.
struct GleanSourceList: View {
    let sources: [GleanSourceRow]
    let selected: String?
    let waiting: [String: String]?
    let choose: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(sources, id: \.key) { source in
                let isSelected = source.key == selected
                Button { choose(source.key) } label: {
                    HStack(spacing: 16) {
                        Text(source.name)
                            .font(LooreFont.sans(14, .regular))
                            .foregroundStyle(isSelected ? LooreColor.textPrimary : LooreColor.textSecondary)
                        if let line = waiting?[source.key] {
                            Text(line)
                                .font(LooreFont.sans(12.5, .light))
                                .foregroundStyle(LooreColor.textMuted)
                        }
                        Spacer(minLength: 0)
                        Image(systemName: "checkmark")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(LooreColor.accent)
                            .opacity(isSelected ? 1 : 0)
                    }
                    .lineLimit(1)
                    .padding(.vertical, 8)
                    .padding(.horizontal, 12)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(isSelected ? .isSelected : [])
                .accessibilityIdentifier("thread.gleanSource.\(source.key)")
            }
        }
        .padding(6)
        .frame(minWidth: 220, alignment: .leading)
        .background(LooreColor.bgCard)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Glean source")
    }
}

/// The small top-right buttons (Voice Mode, Auto-generate): 160×32.
private struct TopRightButton<Trailing: View>: View {
    let title: String
    @ViewBuilder var trailing: () -> Trailing
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack {
                Text(title)
                Spacer(minLength: 4)
                trailing().frame(width: 32)
            }
            .font(LooreFont.sans(12.5, .light))
            .foregroundStyle(LooreColor.textMuted)
            .padding(.horizontal, 12)
            .padding(.vertical, 4)
            // 160×32 like the web; grows with large text instead of clipping it.
            .frame(minWidth: 160, minHeight: 32)
            .fixedSize()
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).strokeBorder(LooreColor.border))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Focal card

private struct FocalCard: View {
    @Bindable var model: ThreadModel
    let node: NodeDetail
    @Environment(AppState.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if node.systemPrompt.isSystemPrompt, let title = node.systemPrompt.promptTitle {
                FlowLayout(spacing: 6, lineSpacing: 2) {
                    Text(title + (node.systemPrompt.promptVersionNumber.map { " v\($0)" } ?? ""))
                    // The pinned versions, for the prompt's owner. A reader of a
                    // shared prompt gets their own artifacts without versions: no line.
                    if let v = node.systemPrompt.contextArtifacts?.profile?.versionNumber {
                        Text("· Profile v\(v)").opacity(0.7)
                    }
                    if let v = node.systemPrompt.contextArtifacts?.todo?.versionNumber {
                        Text("· TODO v\(v)").opacity(0.7)
                    }
                }
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .padding(.bottom, 9.6)
            }
            if model.isReadReply {
                GleaningsHead(subline: model.gleaningsSubline)
            }
            if model.gleaningEmpty {
                GleaningsEmptyDay(tweetsRead: node.readWindow?.tweets ?? 0)
            }
            if model.isReadReply, let window = node.readWindow {
                ReadWindowLine(window: window)
            }
            // A news or World risks gleaning (NEWS_GLEAN_V1): what it read.
            if let window = node.newsWindow {
                NewsWindowLine(window: window)
            }
            if let window = node.worldRisksWindow {
                WorldRisksWindowLine(window: window)
            }
            content
            // An offer of an errand stands under the reply; under what an errand brought
            // back, Loore's words on it and the rest (A.240).
            if model.hasErrandOffer {
                ErrandOfferView(nodeId: node.id, content: node.content, toolCallsMeta: node.toolCallsMeta)
            }
            if let errandId = model.errandOfResult {
                ErrandUnderResult(errandId: errandId, sections: model.errandParts?.sections ?? [])
            }
            if model.isReadReply && node.llmTaskStatus == .cancelled {
                ReadCancelledLine(reason: node.llmTaskError)
            }
            if !model.isLLMPending && model.isOwner && (node.feedPicksCount ?? 0) > 0
                && !JSRegex.test(node.content, #"\{quote_ext:\d+\}"#) {
                FeedPicksView(nodeId: node.id)
            }
            if !model.isLLMPending && model.isOwner && model.isReadReply && node.llmTaskStatus == .completed {
                ReadReplyTail(nodeId: node.id, unread: model.readPicksUnread, total: model.readPickIds.count,
                              loaded: model.readPicksLoaded) { model.readPicksMarkedAll($0) }
            }
            if let meta = node.toolCallsMeta?.filter({ !$0.isInternal }), !meta.isEmpty {
                ToolCallsDisclosure(meta: meta, detailed: model.isOwner, expanded: $model.toolActionsExpanded)
            }
        }
        .padding(.vertical, 28.8)
        .padding(.leading, 32)
        .padding(.trailing, 28)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.card))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.card).strokeBorder(LooreColor.border))
        .overlay(alignment: .leading) {
            UnevenRoundedRectangle(topLeadingRadius: LooreRadius.card, bottomLeadingRadius: LooreRadius.card)
                .fill(LooreColor.accent).frame(width: 3)
        }
        .accessibilityElement(children: .contain) // its parts keep their own identifiers
        .accessibilityIdentifier("thread.focal")
    }

    @ViewBuilder private var content: some View {
        let partial = ContentSegmenter.partialReplyText(model.streamText)
        if model.isLLMPending && !partial.jsTrimmed.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                QuotedContentView(content: partial, contextArtifacts: node.systemPrompt.contextArtifacts,
                                  artifactsForOwner: model.artifactsForOwner, nodeId: node.id)
                PulsingDots().padding(.vertical, 6).accessibilityLabel("Still writing")
            }
        } else if model.isLLMPending {
            HStack(spacing: 10) {
                Text(model.isBatchWait ? "Processing" : (model.isReadReply ? "Gleaning" : "Thinking"))
                    .font(LooreFont.sansOblique(15.2, .light))
                    .foregroundStyle(LooreColor.textMuted)
                PulsingDots()
            }
            .padding(.vertical, 8)
        } else if model.gleaningFailed {
            GleaningFailed(reason: node.llmTaskError,
                           hint: !(model.isOwner && model.gleanEnabled) ? nil
                               : model.readActions(craftMode: false) ? "Press Glean below to try again."
                               : "To try again, choose “\(ThreadModel.gleanMenuLabel)” in your entry's ⋯ menu.")
        } else {
            let showProposal = model.showProposal
            let text = model.replyText
            let split = showProposal ? ProposalParser.splitProposalText(text, shareOnly: !model.isLLMNode) : nil
            let display = split?.before ?? text
            // A tick above the card (or an errand's parts) edits the whole entry, so it counts over it.
            let displayOffset = display == node.content ? nil : ProposalParser.beforeOffset(display, in: node.content)
            if let parts = node.interrupted, !showProposal {
                // Its two parts are texts of their own, so nothing in them is ticked.
                InterruptedAnswerView(parts: parts) { text, style in
                    QuotedContentView(content: text, quotes: model.quotes,
                                      contextArtifacts: node.systemPrompt.contextArtifacts,
                                      artifactsForOwner: model.artifactsForOwner, nodeId: node.id,
                                      style: style)
                }
            } else if !showProposal || !display.isEmpty {
                QuotedContentView(
                    content: display, quotes: model.quotes, contextArtifacts: node.systemPrompt.contextArtifacts,
                    artifactsForOwner: model.artifactsForOwner, nodeId: node.id,
                    checklist: model.isOwner ? ChecklistActions(toggle: { model.toggleCheckbox($0, checked: $1) },
                                                                add: { model.insertTask(after: $0, $1) }) : nil,
                    checklistText: displayOffset == nil ? nil : node.content,
                    checklistOffset: displayOffset ?? 0,
                    onExternalReadChange: { model.updateExternalRead($0, readAt: $1) },
                    onExternalFeedbackChange: { model.updateExternalFeedback($0, feedback: $1) },
                    onExternalIntroVerdictChange: { model.updateExternalIntroVerdict($0, verdict: $1) },
                    onExternalSavedChange: { model.updateExternalSaved($0, saved: $1) })
            }
            if showProposal {
                ProposalCard(content: node.content, nodeId: node.id, toolCallsMeta: node.toolCallsMeta,
                             shareOnly: !model.isLLMNode, canAct: model.isOwner,
                             onContentChange: model.isOwner ? { model.setContent($0) } : nil,
                             currentContent: { model.node?.content }, pageEdits: model.checklistEdits,
                             onApplied: { model.updateToolMeta($0, $1) })
                if let after = split?.after, !after.isEmpty {
                    QuotedContentView(content: after, quotes: model.quotes,
                                      contextArtifacts: node.systemPrompt.contextArtifacts,
                                      artifactsForOwner: model.artifactsForOwner, nodeId: node.id)
                        .padding(.top, 20)
                }
            }
        }
    }
}

/// A gleaning's head (#435): "Today's gleanings" and, once the picks are in, how
/// many and why (web `.gleanings-head`).
private struct GleaningsHead: View {
    let subline: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(ThreadModel.gleaningsTitle)
                .font(LooreFont.serif(27.2, .regular, relativeTo: .title))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
            if let subline {
                Text(subline)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.bottom, 16)
        .accessibilityIdentifier("thread.gleaningsHead")
    }
}

/// An empty day is a real result: said plainly, in the middle (web `.gleanings-empty`).
private struct GleaningsEmptyDay: View {
    let tweetsRead: Int

    var body: some View {
        VStack(spacing: 6) {
            Text("Nothing worth your time today.")
                .font(LooreFont.serif(25.6, .regular, relativeTo: .title2))
                .foregroundStyle(LooreColor.textPrimary)
            Text(ThreadModel.emptyDayDetail(tweetsRead: tweetsRead))
                .font(LooreFont.sans(14.1, .light))
                .foregroundStyle(LooreColor.textMuted)
        }
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity)
        .padding(.top, 19)
        .padding(.bottom, 22)
        .padding(.horizontal, 8)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("thread.gleaningsEmpty")
    }
}

/// A gleaning that failed (#435): what happened and where to try again, in place
/// of the placeholder text the reply keeps (web `.gleaning-failed`).
private struct GleaningFailed: View {
    let reason: String?
    let hint: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("This gleaning didn't come through.")
                .font(LooreFont.serif(20.8, .regular, relativeTo: .title3))
                .foregroundStyle(LooreColor.textPrimary)
                .padding(.bottom, 2)
            if let reason, !reason.isEmpty {
                Text(reason)
                    .font(LooreFont.sans(14.1, .light))
                    .foregroundStyle(LooreColor.textMuted)
            }
            if let hint {
                Text(hint)
                    .font(LooreFont.sans(14.1, .light))
                    .foregroundStyle(LooreColor.textMuted)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("thread.gleaningFailed")
    }
}

/// Three 5pt dots pulsing in turn (1.2 s cycle, 0.15 s stagger).
struct PulsingDots: View {
    @State private var phase = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            HStack(spacing: 3) {
                ForEach(0..<3, id: \.self) { i in
                    let local = (t - Double(i) * 0.15).truncatingRemainder(dividingBy: 1.2) / 1.2
                    let peak = local < 0.3 ? local / 0.3 : (local < 0.6 ? (0.6 - local) / 0.3 : 0)
                    Circle()
                        .fill(LooreColor.textMuted)
                        .frame(width: 5, height: 5)
                        .opacity(reduceMotion ? 0.6 : 0.3 + 0.7 * max(0, peak))
                        .offset(y: reduceMotion ? 0 : -2 * max(0, peak))
                }
            }
        }
        .frame(height: 9)
    }
}

/// "▸ Actions taken (N)" and the tool-call rows (map D §2.3).
/// `detailed` is true for the reply's owner, whose payload carries every
/// field; anyone else gets `sharedLabel`.
private struct ToolCallsDisclosure: View {
    let meta: [ToolCallMeta]
    var detailed = true
    @Binding var expanded: Bool
    @Environment(AppState.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                expanded.toggle()
            } label: {
                Text("\(expanded ? "▾" : "▸") Actions taken (\(meta.count))")
                    .font(LooreFont.sans(12, .light))
                    .foregroundStyle(LooreColor.textMuted)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Actions taken (\(meta.count))")
            .accessibilityValue(expanded ? "Expanded" : "Collapsed")
            if expanded {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(meta.enumerated()), id: \.offset) { _, tc in
                        row(tc)
                    }
                }
            }
        }
        .padding(.top, 8)
        .overlay(alignment: .top) { HairlineDivider() }
        .padding(.top, 12)
    }

    private func row(_ tc: ToolCallMeta) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            if let approval = tc.approvalLabel(owner: detailed) {
                // Kept for the user's approval, or declined (2026-11-12).
                Text(tc.status == ToolCallMeta.pendingApprovalStatus ? "…" : "–")
                    .accessibilityHidden(true)
                Text("\(tc.approvalActionName) — \(approval)")
            } else {
                Text(tc.status == "success" ? "✓" : "✗")
                    .accessibilityLabel(tc.status == "success" ? "Succeeded:" : "Failed:")
                if detailed {
                    label(tc)
                } else {
                    Text(tc.sharedLabel)
                }
            }
            if detailed, let err = tc["error"]?.stringValue, !err.isEmpty {
                Text(" — \(err)").foregroundStyle(LooreColor.accent)
            }
            Spacer(minLength: 0)
        }
        .font(LooreFont.sans(12.5, .light))
        .foregroundStyle(LooreColor.textSecondary)
        .padding(.vertical, 6)
        .padding(.horizontal, 10)
        .background(LooreColor.bgSurface, in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(LooreColor.border))
    }

    @ViewBuilder private func label(_ tc: ToolCallMeta) -> some View {
        let apply = tc.applyStatus
        let kind = tc["kind"]?.stringValue
        switch tc.name {
        case "propose_todo":
            Text("Todo update proposed" + (apply == "completed" ? " (applied)" : apply == "started" ? " (applying...)"
                                           : apply == "failed" ? " (failed)" : ""))
        case "propose_github_issue":
            Text("Issue proposed" + (apply == "completed" ? " (created)" : apply == "failed" ? " (failed)" : ""))
        case "propose_feedback":
            Text("Feedback proposed" + (apply == "completed" ? " (sent)" : apply == "failed" ? " (failed)" : ""))
        case "propose_share":
            Text("Share proposed" + (apply == "completed" ? " (saved as draft)" : apply == "failed" ? " (failed)" : ""))
        case ErrandText.offerTool:
            errandLabel("Errand offered", tc, after: apply == "dismissed" ? " (set aside)" : "")
        case ErrandText.applyTool:
            if tc.status == "success" { errandLabel("Note for the errand", tc) } else {
                Text("Note for the errand not written")
            }
        case "apply_todo_changes":
            Text(tc.status != "success" ? "Todo apply failed"
                 : apply == "completed" ? "Todo changes applied"
                 : apply == "failed" ? "Todo apply failed" + (tc.applyError.map { ": " + $0 } ?? "")
                 : "Todo apply in progress...")
        case "apply_github_issue":
            Text(tc.status == "success" ? "Issue creation confirmed" : "Issue creation failed")
        case "apply_feedback":
            Text(tc.status == "success" ? "Feedback sent" : "Feedback send failed")
        case "apply_share":
            if tc.status == "success" {
                HStack(spacing: 0) {
                    Text("Share saved as a draft — ")
                    linkButton("Share page") { app.open(.share) }
                }
            } else {
                Text("Share save failed")
            }
        case "update_ai_preferences":
            Text("Preferences updated")
        // The todo list is read with read_artifact since #218; read_todo is
        // the tool before it, still in older replies.
        case "read_todo", "read_artifact" where kind == "todo":
            HStack(spacing: 4) {
                Text("Read")
                linkButton("todo list") { app.open(.todo) }
            }
        case "update_artifact", "read_artifact":
            HStack(spacing: 4) {
                Text(tc.name == "read_artifact" ? "Read artifact" : ((tc["created"]?.boolValue ?? false) ? "Created artifact" : "Updated artifact"))
                if let kind {
                    linkButton(kind, mono: true) { app.open(.artifacts(kind: kind)) }
                }
            }
        case "semantic_search":
            Text("Searched archive & references" + (tc["query"]?.stringValue.map { " — “\($0)”" } ?? ""))
        case "read_full":
            if tc.status != "success" {
                Text("Read in full (failed)")
            } else if kind == "external" {
                if let url = tc["url"]?.stringValue.flatMap(URL.init(string:)) {
                    HStack(spacing: 0) {
                        Text("Read in full — ")
                        linkButton(tc["author_handle"]?.stringValue.map { "@\($0)'s post" } ?? "saved reference") {
                            app.open(.external(url))
                        }
                    }
                } else {
                    Text("Read a saved reference in full")
                }
            } else {
                let ref = tc["ref_id"]?.intValue
                HStack(spacing: 0) {
                    Text("Read in full — ")
                    linkButton("entry #\(ref.map(String.init) ?? "")") {
                        if let ref { NodePrefetch.shared.openThread(ref, app: app) }
                    }
                }
            }
        default:
            Text(tc.name)
        }
    }

    private func errandLabel(_ text: String, _ tc: ToolCallMeta, after: String = "") -> some View {
        HStack(spacing: 0) {
            if let id = tc["errand_id"]?.intValue {
                Text(text + ", ")
                linkButton("open it") { app.open(.errand(id: id)) }
            } else {
                Text(text)
            }
            Text(after)
        }
    }

    private func linkButton(_ title: String, mono: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(mono ? MarkdownFonts.mono(12) : LooreFont.sans(12.5, .light))
                .foregroundStyle(LooreColor.accent)
        }
        .buttonStyle(.plain)
    }
}

extension ToolCallMeta {
    /// The line for someone who is not the reply's owner. The server sends
    /// them each action's name and outcome only (no search query, link,
    /// artifact kind or error), so it names the action and links nowhere:
    /// a todo or share link would open the viewer's own.
    var sharedLabel: String {
        let ok = status == "success"
        switch name {
        case "propose_todo": return "Todo update proposed"
        case "propose_github_issue": return "Issue proposed"
        case "propose_feedback": return "Feedback proposed"
        case "propose_share": return "Share proposed"
        case ErrandText.offerTool: return "Errand offered"
        case ErrandText.applyTool: return ok ? "Note for the errand" : "Note for the errand not written"
        case "apply_todo_changes": return ok ? "Todo changes confirmed" : "Todo apply failed"
        case "apply_github_issue": return ok ? "Issue creation confirmed" : "Issue creation failed"
        case "apply_feedback": return ok ? "Feedback sent" : "Feedback send failed"
        case "apply_share": return ok ? "Share saved as a draft" : "Share save failed"
        case "update_ai_preferences": return "Preferences updated"
        case "update_artifact": return "Wrote an artifact"
        case "read_artifact": return "Read an artifact"
        case "read_todo": return "Read the todo list"
        case "semantic_search": return "Searched archive & references"
        case "read_full": return ok ? "Read in full" : "Read in full (failed)"
        default: return name.isEmpty ? "Action" : name
        }
    }
}

// MARK: - Reply tree

/// One row of the flattened reply tree: a bubble or the rule between siblings.
/// `guides` says, for each ancestor level, whether that level's siblings are
/// indented with a left rule (the web's `RenderChildTree`: only when > 1 sibling).
struct ChildRow: Identifiable {
    enum Kind { case bubble(TreeNode), separator }
    let id: String
    let kind: Kind
    let guides: [Bool]
    /// The privacy of the node this row's bubble answers.
    var parentPrivacy: PrivacyLevel?

    static func flatten(_ nodes: [TreeNode], parentPrivacy: PrivacyLevel? = nil, guides: [Bool] = []) -> [ChildRow] {
        var rows: [ChildRow] = []
        let indented = nodes.count > 1
        for (i, child) in nodes.enumerated() {
            let own = guides + [indented]
            rows.append(ChildRow(id: "n\(child.id)", kind: .bubble(child), guides: own, parentPrivacy: parentPrivacy))
            rows.append(contentsOf: flatten(child.children, parentPrivacy: child.privacyLevel, guides: own))
            if i < nodes.count - 1 {
                rows.append(ChildRow(id: "s\(child.id)", kind: .separator, guides: own, parentPrivacy: parentPrivacy))
            }
        }
        return rows
    }
}

private struct ChildRowView: View {
    let row: ChildRow
    let bubble: (TreeNode) -> AnyView

    /// Indent per nested sibling level: margin, 2pt rule, padding (web 20 + 2 + 10).
    static let margin: CGFloat = 14
    static let padding: CGFloat = 8

    private var isSeparator: Bool {
        if case .separator = row.kind { return true }
        return false
    }

    private var indent: CGFloat {
        row.guides.enumerated().reduce(0) { total, level in
            guard level.element else { return total }
            let last = level.offset == row.guides.count - 1
            return total + (isSeparator && last ? Self.margin : Self.margin + 2 + Self.padding)
        }
    }

    var body: some View {
        Group {
            switch row.kind {
            case .bubble(let node):
                bubble(node).padding(.vertical, 8)
            case .separator:
                HairlineDivider().padding(.vertical, 8)
            }
        }
        .padding(.leading, indent)
        .background(alignment: .leading) {
            HStack(spacing: 0) {
                ForEach(Array(row.guides.enumerated()), id: \.offset) { index, indented in
                    if indented {
                        Color.clear.frame(width: Self.margin)
                        if !(isSeparator && index == row.guides.count - 1) {
                            Rectangle().fill(LooreColor.border).frame(width: 2)
                            Color.clear.frame(width: Self.padding)
                        }
                    }
                }
            }
            .accessibilityHidden(true)
        }
    }
}
