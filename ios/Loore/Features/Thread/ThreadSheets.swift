import SwiftUI

/// The thread's modals: Reply and Edit Text forms, the prompt-edit confirm,
/// and the delete dialogs (map D §4.7–4.8).
struct ThreadSheets: ViewModifier {
    @Bindable var model: ThreadModel
    @Binding var autoGenerate: Bool
    @Environment(AppState.self) private var app

    func body(content: Content) -> some View {
        content
            .sheet(item: $model.replyTarget) { target in
                NodeFormSheet(title: "Reply",
                              config: NodeFormConfig(parentId: target.id, parentPrivacy: target.privacy,
                                                     parentAIUsage: target.replyAIUsage ?? target.aiUsage,
                                                     hidePowerFeatures: !app.capabilities.craftMode)) { result in
                    model.replyTarget = nil
                    if let id = result.id { model.openThread(id, awaitLLM: nil) }
                } onClose: {
                    model.replyTarget = nil
                }
            }
            .sheet(isPresented: $model.showEditForm, onDismiss: { model.editTarget = nil }) {
                if let target = model.editTarget {
                    NodeFormSheet(title: "Edit Text", config: NodeFormConfig(
                        edit: .init(nodeId: target.id, initialContent: target.content, initialPrivacy: target.privacy,
                                    initialAIUsage: target.aiUsage, detachPrompt: target.hasPromptArtifact,
                                    hasGeneratedTTS: target.hasTTS, hasChildren: target.hasChildren,
                                    isAIReply: target.isAIReply,
                                    trainRefused: target.trainRefused)), onSavedMeanwhile: { result in
                        Task { await model.editSavedMeanwhile(result) }
                    }) { result in
                        Task { await model.editSaved(result, autoGenerate: $autoGenerate) }
                    } onClose: {
                        model.showEditForm = false
                    }
                }
            }
            .looreDialog(isPresented: $model.showAIReplyDialog) {
                CircleReplyDialog(names: model.aiReplyNames, aiReply: true, aiReads: model.aiReplyReads,
                                  olderDefault: model.aiReplyOlderDefault,
                                  onConfirm: { model.aiReplyConfirmed(dontAskAgain: $0) },
                                  onCancel: { model.showAIReplyDialog = false })
            }
            // Write tool calls waiting for approval: one reply's calls per dialog.
            .looreDialog(isPresented: Binding(get: { model.approvals.shownGroup != nil },
                                              set: { if !$0 { model.approvals.later() } })) {
                if let group = model.approvals.shownGroup {
                    ToolApprovalDialog(group: group, model: model.approvals)
                }
            }
            // A reader leaves the thread (Peter, 2026-11-23).
            .looreDialog(isPresented: Binding(get: { model.leavePlan != nil },
                                              set: { if !$0 { model.leavePlan = nil } })) {
                if let plan = model.leavePlan {
                    CircleConfirmDialog(title: CirclesWording.leaveThreadTitle,
                                        message: CirclesWording.leaveThreadBody(plan),
                                        note: CirclesWording.leaveThreadNote(plan),
                                        confirmLabel: CirclesWording.leaveLabel, busy: model.leaving,
                                        onConfirm: { Task { await model.confirmLeave() } },
                                        onCancel: { model.leavePlan = nil })
                }
            }
            .looreDialog(isPresented: $model.showPromptEditConfirm) {
                PromptEditConfirmDialog(
                    onConfirm: {
                        model.showPromptEditConfirm = false
                        // Let the dialog's cover go before the sheet comes.
                        Task {
                            try? await Task.sleep(nanoseconds: 450_000_000)
                            model.showEditForm = true
                        }
                    },
                    onCancel: {
                        model.showPromptEditConfirm = false
                        model.editTarget = nil
                    },
                    onOpenPrompts: {
                        model.showPromptEditConfirm = false
                        model.editTarget = nil
                        app.open(.prompts)
                    })
            }
            .looreDialog(isPresented: Binding(get: { model.deleteTarget != nil || model.showPromptDeleteDialog },
                                               set: { if !$0 {
                                                   model.deleteTarget = nil
                                                   model.showPromptDeleteDialog = false
                                                   model.pendingPromptDelete = nil
                                               } })) {
                if model.showPromptDeleteDialog {
                    DeleteConfirmDialog(mode: .prompt(listedIn: model.threadRootIsPublic ? "your public page" : "your Log"),
                                        onConfirm: { model.confirmPromptDelete(includePrompt: $0) },
                                        onCancel: {
                                            model.showPromptDeleteDialog = false
                                            model.pendingPromptDelete = nil
                                        })
                } else {
                    DeleteConfirmDialog(mode: .single(hasChildren: model.deleteTarget?.hasChildren ?? false),
                                        onConfirm: { model.confirmDelete(withDescendants: $0) },
                                        onCancel: { model.deleteTarget = nil })
                    .disabled(model.deleteChecking)
                }
            }
    }
}

/// A writing form in a sheet (web `NodeFormModal`): serif title, × close,
/// swipe down to dismiss. Unsaved text survives in the server draft.
struct NodeFormSheet: View {
    let title: String
    let config: NodeFormConfig
    var onSavedMeanwhile: (NodeFormResult) -> Void = { _ in }
    let onSuccess: (NodeFormResult) -> Void
    let onClose: () -> Void

    /// A node opened from the form (a quoted entry in "Not public yet") shows
    /// with this sheet closed.
    private var sheetConfig: NodeFormConfig {
        var config = config
        config.leaveForNode = onClose
        return config
    }

    /// The form's action row above the keyboard while its text has focus.
    @State private var pinnedActions = PinnedFormActions()

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    SheetTitleBar(title: title, onClose: onClose)
                    NodeFormView(config: sheetConfig, onSavedMeanwhile: onSavedMeanwhile, onSuccess: onSuccess)
                }
                .padding(LooreSpacing.lg)
            }
            .scrollDismissesKeyboard(.interactively)
            .pinsNodeFormActions(pinnedActions, proxy: proxy, horizontalPadding: LooreSpacing.lg,
                                 background: LooreColor.bgCard)
        }
        .background(LooreColor.bgCard.ignoresSafeArea())
        .presentationDragIndicator(.visible)
    }
}

/// The title row of the app's form sheets (web modal header): serif title, ×.
struct SheetTitleBar: View {
    let title: String
    let onClose: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(title)
                .font(LooreFont.serif(22.4, .light, relativeTo: .title2))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Spacer()
            Button(action: onClose) {
                Text("×").font(LooreFont.sans(24, .light)).foregroundStyle(LooreColor.textMuted)
                    .frame(width: 36, height: 36)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Close")
            .keyboardShortcut(.cancelAction)
        }
    }
}

/// The focal footer's speaker (listen) and download buttons (web `SpeakerIcon` +
/// `DownloadAudioIcon`, M3): shown with voice mode or on a public node; at 35 %
/// and inert only where no new speech may be made and nothing is stored (speech
/// or a recording already made plays, Peter 2026-12-14); audio plays in the
/// global mini-player.
struct NodeAudioControls: View {
    let nodeId: Int
    let content: String
    let isPublic: Bool
    let aiUsage: AIUsage
    let hasTTS: Bool
    /// A recording of it is stored (`has_original_audio`).
    var hasRecording = false
    /// New TTS was generated from the speaker (web sets `has_tts` on the node).
    var onTtsGenerated: (() -> Void)?
    /// The user's own recording, playable without voice mode (#438).
    var ownRecording = false

    var body: some View {
        SpeakerButton(target: .node(nodeId), content: content, isPublic: isPublic, aiUsage: aiUsage,
                      ownRecording: ownRecording, hasTTS: hasTTS, hasRecording: hasRecording,
                      onTtsGenerated: onTtsGenerated)
        DownloadAudioButton(nodeId: nodeId, isPublic: isPublic, aiUsage: aiUsage, hasTTS: hasTTS,
                            hasRecording: hasRecording, ownRecording: ownRecording)
    }
}
