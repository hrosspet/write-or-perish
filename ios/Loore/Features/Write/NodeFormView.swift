import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// The writing form (web `NodeForm`): text, server draft, craft-mode privacy
/// and AI-usage selectors, Send / Discard draft / Record / Upload, and the
/// dialog chain before a save. The host owns what happens after a send.
struct NodeFormView: View {
    let config: NodeFormConfig
    /// What was sent is saved, and the form stays for what was written since (#1014).
    var onSavedMeanwhile: (NodeFormResult) -> Void = { _ in }
    let onSuccess: (NodeFormResult) -> Void
    @Environment(AppState.self) private var app
    @State private var model: NodeFormModel?
    /// Tells the model when the form went away for good, as it does its dictation (#753).
    @State private var lifetime: DictationLifetime?

    var body: some View {
        Group {
            if let model {
                NodeFormBody(model: model)
            } else {
                Color.clear.frame(height: config.compact ? 90 : 120)
            }
        }
        .onAppear {
            if model == nil {
                let m = NodeFormModel(config: config, app: app)
                model = m
                lifetime = DictationLifetime { m.closed() }
                // Not tied to a view task: a re-render must not cancel the draft load.
                Task { await m.start() }
            }
            model?.onSuccess = onSuccess
            model?.onSavedMeanwhile = onSavedMeanwhile
        }
        .onDisappear {
            model?.formDisappeared()
        }
        // The parent was edited above the form (made public or private, its AI
        // usage changed): the reply follows, keeping its text.
        .onChange(of: config.parentPrivacy) { _, level in
            if let level { model?.parentPrivacyChanged(level) }
        }
        .onChange(of: config.parentAIUsage) { _, usage in
            if let usage, let model { Task { await model.parentAIUsageChanged(usage) } }
        }
        // Default privacy or AI usage changed in Account while the form was
        // kept: an untouched new entry follows them.
        .onChange(of: app.user?.defaultPrivacyLevel) { _, _ in model?.followAccountDefaults() }
        .onChange(of: app.user?.defaultAIUsage) { _, _ in model?.followAccountDefaults() }
    }
}

private struct NodeFormBody: View {
    @Bindable var model: NodeFormModel
    @Environment(AppState.self) private var app
    @Environment(\.pinnedFormActions) private var pinHost
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @FocusState private var focused: Bool
    @State private var pickingFile = false
    /// The form's dictation, kept here so the Record button can move to the
    /// pinned row and back without ending it (PinnedFormActions.swift).
    @State private var slot = DictationSlot()
    /// The box's frame (read when the text gains focus and when deciding to scroll).
    @State private var editorGeometry = EditorGeometry()
    @State private var caretLook: Task<Void, Never>?
    @State private var caretTap: Task<Void, Never>?
    /// Where the box stands (its top, in screen points) while the text has
    /// focus: its height is measured from there
    /// (`NodeFormActionPlacement.focusedBoxMaxHeight`). Noted when the text
    /// gains focus, and set to where the form's own scroll puts the box
    /// (`keepEditorInView`); never read from the screen during that scroll
    /// (on an iPhone SE's screen, a top read while the box was still moving
    /// gave it a height between the two rules, different on each run).
    @State private var boxTop: CGFloat?

    private var config: NodeFormConfig { model.config }
    private var editorID: NodeFormEditorID { NodeFormEditorID(form: ObjectIdentifier(model)) }
    /// The visible part of the scroll view holding the form, while the text has focus.
    private var focusedViewport: CGRect? { focused ? pinHost?.viewport : nil }

    /// Test identifiers: "nodeForm.text.edit", ".inline" (thread) or ".new".
    private var idSuffix: String { config.isEdit ? "edit" : config.compact ? "inline" : "new" }

    /// The action row is above the keyboard (pinned) while the text has focus.
    private var pinned: Bool {
        NodeFormActionPlacement.pinned(focused: focused, hostAvailable: pinHost != nil, voiceOver: voiceOver,
                                       space: pinHost?.space, rowHeight: pinHost?.rowHeight ?? 0,
                                       lineHeight: NodeFormActionPlacement.editorLineHeight)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let note = model.recordingNote {
                Text(note)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 8)
                    .accessibilityIdentifier("nodeForm.recordingNote")
            }
            editor
            notices
            olderDraftBox
            if model.showsSelectors {
                PrivacySelectorView(privacy: Binding(get: { model.privacy }, set: { model.choosePrivacy($0) }),
                                    aiUsage: Binding(get: { model.aiUsage }, set: { model.chooseAIUsage($0) }),
                                    disabled: model.loading,
                                    lockPrivacy: model.lockPrivacy,
                                    trainRefused: config.edit?.trainRefused ?? false,
                                    accountAIOff: model.accountAIOff)
            }
            if model.showsAgenticToggles {
                LabeledPillToggle(label: "Agentic Reply", isOn: $model.useAgenticPrompt,
                                  onText: "AI will include your profile, recent entries, todos and preferences as context.",
                                  offText: "No agentic context. AI replies only see this entry.",
                                  disabled: model.loading)
                // A public or circles entry: shown off and locked; the stored choice is kept.
                LabeledPillToggle(label: "Auto-generate",
                                  isOn: Binding(get: { model.autoGenerateOn }, set: { model.useAutoGenerate = $0 }),
                                  onText: "AI will reply automatically after you submit.",
                                  offText: model.autoGenerateLocked ? SharedThread.autoGenerateLockedFormText
                                      : "No AI reply. You can click LLM Response on the created node later.",
                                  disabled: model.loading,
                                  lockedHint: model.autoGenerateLocked ? SharedThread.autoGenerateOffHint : nil)
            }
            statusLines
            if let file = model.uploadedFile {
                HStack {
                    Text("\(file.name) (\(String(format: "%.2f", Double(file.size) / 1024 / 1024)) MB)")
                        .lineLimit(1)
                    Spacer()
                    Button("Remove") { model.uploadedFile = nil }
                        .buttonStyle(LooreButtonStyle(kind: .outline, font: LooreFont.sans(13, .regular)))
                }
                .font(LooreFont.sans(13.6, .regular))
                .foregroundStyle(LooreColor.textSecondary)
                .padding(.vertical, 8)
                .padding(.horizontal, 12)
                .background(LooreColor.bgSurface, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(LooreColor.border))
                .padding(.top, 8)
            }
            // While the text has focus, the notice and the row are drawn above
            // the keyboard instead (PinnedFormActions.swift).
            if !pinned {
                NodeFormActionBlock(model: model, slot: slot, idSuffix: idSuffix, send: send, upload: upload,
                                    host: pinHost)
                    .padding(.top, 8)
            }
        }
        .onChange(of: pinned) { _, isPinned in
            if isPinned {
                pinHost?.pin(PinnedFormRow(owner: ObjectIdentifier(model), model: model, slot: slot, idSuffix: idSuffix,
                                           send: send, upload: upload))
            } else {
                pinHost?.unpin(owner: ObjectIdentifier(model))
            }
        }
        // The text gained focus: the box is measured from where it stands. The
        // keyboard came, went or changed (the visible part changes with it):
        // the box is brought wholly into view.
        .onChange(of: focusedViewport) { old, viewport in
            if viewport == nil {
                boxTop = nil
            } else if old == nil {
                let frame = editorGeometry.frame
                boxTop = frame.height > 0 ? frame.minY : nil
            }
            keepEditorInView()
        }
        .onAppear { model.whileWriting = { [weak model] in UITextView.looreChange({ model?.content }, $0) } }
        .onDisappear { pinHost?.unpin(owner: ObjectIdentifier(model)) }
        // "Save audio" of a dictation: presented from the form, which stays
        // while the Record button moves.
        .sheet(isPresented: $slot.sharing, onDismiss: { slot.removeSharedFile() }) {
            if let file = slot.sharedFile { ShareSheet(items: [file]) }
        }
        .looreDialog(isPresented: Binding(get: { model.dialog != nil }, set: { if !$0 { model.cancelDialog() } })) {
            switch model.dialog {
            case .tts?:
                RegenerateTtsDialog(onChoice: model.answerTts, onCancel: model.cancelDialog)
            case .scope?:
                ApplyToRepliesDialog(
                    privacyChanged: model.openedPrivacy != nil && model.privacy != model.openedPrivacy,
                    aiUsageChanged: model.openedAIUsage != nil && model.aiUsage != model.openedAIUsage,
                    onChoice: model.answerScope, onCancel: model.cancelDialog)
            case .publicReply?:
                PublicReplyDialog(onConfirm: model.answerPublicReply, onCancel: model.cancelDialog)
            case .split?:
                SplitContentDialog(charCount: model.pendingPaste?.jsLength ?? model.content.jsLength,
                                   onConfirm: model.confirmSplit, onCancel: model.cancelSplit)
            case .discard?:
                DeleteConfirmDialog(mode: .draft, onConfirm: { _ in model.answerDiscard() },
                                    onCancel: model.cancelDialog)
            case .quotesNotPublic(let refusal)?:
                QuotesNotPublicDialog(refusal: refusal, onOpen: model.openQuoted, onClose: model.cancelDialog)
            case nil:
                EmptyView()
            }
        }
        .fileImporter(isPresented: $pickingFile, allowedContentTypes: [.audio, .mpeg4Movie, .movie]) { result in
            if case .success(let url) = result { model.pickFile(url) }
        }
    }

    private var editor: some View {
        let binding = Binding<String>(
            get: { model.content },
            set: { new in
                let old = model.content
                model.content = new
                model.contentChanged(from: old, to: new)
            })
        let usualMinHeight = NodeFormActionPlacement.usualMinHeight(compact: config.compact,
                                                                    screenHeight: UIScreen.main.bounds.height)
        // While the text has focus its box fits in the visible part of the
        // scroll view; a longer text fills the box and scrolls inside it
        // (PinnedFormActions.swift).
        let lineHeight = NodeFormActionPlacement.editorLineHeight
        let focusedMax = focusedViewport.map {
            NodeFormActionPlacement.focusedBoxMaxHeight(compact: config.compact, viewport: $0, boxTop: boxTop,
                                                        lineHeight: lineHeight)
        }
        let boxMinHeight = NodeFormActionPlacement.boxMinHeight(usual: usualMinHeight, focusedMax: focusedMax)
        return TextField("", text: binding,
                         prompt: loorePrompt(config.placeholder ?? "What's present for you right now..."),
                         axis: .vertical)
            // Only a least: the most is a height (`textMaxHeight`), as SwiftUI
            // leaves the line spacing out of an upper line limit.
            .lineLimit(NodeFormActionPlacement.leastLines(compact: config.compact, focusedMax: focusedMax,
                                                          lineHeight: lineHeight)...)
            .font(LooreFont.sans(16.8, .light))
            .foregroundStyle(LooreColor.textPrimary)
            .lineSpacing(NodeFormActionPlacement.editorLineSpacing)
            .focused($focused)
            // An edit form waits until it has read the entry (#799 review), and the box for the text
            // of a recording that is being recovered. What was sent waits for the entry's page.
            .disabled((!config.isEdit && model.uploadedFile != nil) || !model.ready || model.isRecoveringAudio
                || model.isGone)
            .frame(maxHeight: NodeFormActionPlacement.textMaxHeight(compact: config.compact, focusedMax: focusedMax,
                                                                    lineHeight: lineHeight, boxMinHeight: boxMinHeight),
                   // This frame fills the box: a text shorter than it starts at the top.
                   alignment: .topLeading)
            .padding(.vertical, NodeFormActionPlacement.editorVerticalPadding / 2)
            .padding(.horizontal, 16)
            .frame(minHeight: boxMinHeight, alignment: .topLeading)
            .background(LooreColor.bgInput, in: RoundedRectangle(cornerRadius: LooreRadius.small))
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.small)
                .strokeBorder(focused ? LooreColor.accentDim : LooreColor.border))
            .contentShape(Rectangle())
            .onTapGesture { tapped(at: $0.y - NodeFormActionPlacement.editorVerticalPadding / 2) }
            // The scroll target: the box and the margin above and below it, so
            // a scroll that brings the box into view leaves its border clear of
            // the top bar and the pinned row (`editorScroll`).
            .background {
                Color.clear
                    .id(editorID)
                    .padding(.vertical, -NodeFormActionPlacement.viewportMargin)
            }
            // Its frame, kept out of SwiftUI's state (a scroll redraws
            // nothing), and known before the text gains focus.
            .onGeometryChange(for: CGRect.self, of: { $0.frame(in: .global) }, action: { frame in
                editorGeometry.frame = frame
            })
            .onGeometryChange(for: CGFloat.self, of: { $0.size.height }, action: { _ in
                keepEditorInView()
            })
            .accessibilityLabel(config.placeholder ?? "What's present for you right now...")
            .accessibilityIdentifier("nodeForm.text.\(idSuffix)")
    }

    /// The place's draft could not be asked for (web `DraftNotCheckedNotice`).
    @ViewBuilder private var notices: some View {
        if model.draftNotChecked, !model.isGone {
            Text("Loore couldn't check for an earlier draft here. It tries again by itself, and you can write meanwhile.")
                .font(LooreFont.sans(13.6, .light))
                .foregroundStyle(LooreColor.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 10)
                .accessibilityIdentifier("nodeForm.draftNotChecked")
        }
    }

    /// Another draft of the place, under the editor (web `OlderDraftBox`): to copy from or to
    /// discard. An edit older than the entry's last change (#761) can also be used, while the
    /// form's text is untouched.
    @ViewBuilder private var olderDraftBox: some View {
        if let older = model.olderDraft, let note = model.olderDraftNote {
            VStack(alignment: .leading, spacing: 8) {
                Text(note)
                    .font(LooreFont.sans(12.8, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
                ReadingText(text: older.content, font: LooreUIFont.sans(13.6, .light), color: LooreColor.textSecondaryUI)
                    .padding(12)
                    .overlay(RoundedRectangle(cornerRadius: LooreRadius.small)
                        .strokeBorder(LooreColor.border, style: StrokeStyle(lineWidth: 1, dash: [4])))
                    .accessibilityLabel(config.isEdit ? "Your unsaved edit" : "Older draft")
                    .accessibilityIdentifier("nodeForm.olderDraft")
                HStack(spacing: 8) {
                    if model.canUseOlderDraft {
                        Button("Use my edit") { model.useOlderDraft() }
                            .buttonStyle(.looreOutline)
                            .accessibilityIdentifier("nodeForm.olderDraft.use")
                    }
                    Button("Copy") {
                        UIPasteboard.general.string = older.content
                        app.toasts.show("Copied your text")
                    }
                    .buttonStyle(.looreOutline)
                    Button("Discard") { model.discardOlderDraft() }
                        .buttonStyle(.looreOutline)
                        .accessibilityIdentifier("nodeForm.olderDraft.discard")
                }
            }
            .padding(.top, 12)
        }
    }

    /// A recording that waits in this place (#389, A.247): the person is asked before its text
    /// comes into the box.
    private func recordingOffer(_ offer: RecordingOffer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(offer.title)
                .font(LooreFont.serif(16, .light, italic: true, relativeTo: .title3))
                .foregroundStyle(LooreColor.textSecondary)
            if let note = offer.note {
                Text(note).foregroundStyle(LooreColor.textMuted)
            }
            FlowLayout(spacing: 8, lineSpacing: 8) {
                Button(offer.goOn) { model.takeRecording() }
                    .accessibilityIdentifier("nodeForm.recording.take")
                Button(offer.dismiss) { model.dismissRecording() }
                    .accessibilityIdentifier("nodeForm.recording.dismiss")
            }
            .buttonStyle(.looreOutline)
            .disabled(model.isDiscardingRecording)
        }
        .fixedSize(horizontal: false, vertical: true)
        .modifier(StatusBox())
    }

    @ViewBuilder private var statusLines: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let offer = model.offer {
                recordingOffer(offer)
            }
            if model.isRecoveringAudio {
                Text(NodeFormModel.recovering)
                    .foregroundStyle(LooreColor.textSecondary)
                    .modifier(StatusBox())
            }
            if let problem = model.offerProblem {
                Text(problem).foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("nodeForm.recording.problem")
            }
            if !model.isOnline {
                Text("You're offline").font(LooreFont.sans(13.6, .regular)).foregroundStyle(LooreColor.textMuted)
            }
            if let error = model.error {
                Text(error).font(LooreFont.sans(14.4, .regular)).foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                if model.newerVersion {
                    // Refused for a newer version (#799): the text to apply again.
                    Button("Copy my text") {
                        UIPasteboard.general.string = model.content
                        app.toasts.show("Copied your text")
                    }
                    .buttonStyle(.looreOutline)
                    .accessibilityIdentifier("nodeForm.copyMine")
                }
            }
            if !model.content.jsTrimmed.isEmpty, !model.isGone {
                if model.writing.isSaving {
                    Text("Saving...").foregroundStyle(LooreColor.accent)
                } else if let saved = model.writing.lastSaved {
                    Text("Draft saved \(Writing.timeAgo(saved))").foregroundStyle(LooreColor.textMuted)
                }
            }
        }
        .font(LooreFont.sans(13.6, .light))
        .padding(.top, 4)
    }

    private func send() {
        focused = false
        Task { await model.submit() }
    }

    /// Scrolls the focused text's box, with the margin around it, wholly into
    /// the visible part of its scroll view when it is not, and measures the
    /// box from where that scroll puts it (the review of PR 947: measured
    /// from where it stood before the scroll, it ended short of the pinned
    /// row). Asked only when the visible part changes (the keyboard), the
    /// text gains focus or changes height; a frame later, so the text's new
    /// frame is in.
    private func keepEditorInView() {
        guard focused, let host = pinHost else { return }
        showCaretAgain()
        DispatchQueue.main.async {
            let frame = editorGeometry.frame
            guard focused, let viewport = host.viewport,
                  let anchor = NodeFormActionPlacement.editorScroll(editor: frame, viewport: viewport)
            else { return }
            boxTop = NodeFormActionPlacement.boxTopAfterScroll(editor: frame, viewport: viewport, anchor: anchor)
            host.scroll?(editorID, anchor)
        }
    }

    /// The text view guesses the height of a long text until all of it is laid out. Its own
    /// scroll to the caret as it gains focus can go by a guess that is too low and end below
    /// it, a line or two of the text under the box's end (issue 948; in a thread, 6 of 25
    /// openings with a long draft). So once the focus and the box have settled the text is
    /// laid out in full and the caret shown again. Heuristic: after 0.3 s.
    private func showCaretAgain() {
        guard config.showsCaretAgain else { return }
        caretLook?.cancel()
        caretLook = Task {
            try? await Task.sleep(nanoseconds: 300_000_000)
            guard !Task.isCancelled, focused else { return }
            UIApplication.shared.sendAction(#selector(UITextView.looreShowCaret), to: nil, from: nil, for: nil)
        }
    }

    /// A tap in the box beside the text gives the text view the focus, with the caret at the start.
    /// Below the last line it belongs at the end (issue 1059). The text view has the focus a moment
    /// later. Heuristic: looked for during half a second.
    /// - Parameter y: from the text view's top.
    private func tapped(at y: CGFloat) {
        focused = true
        caretTap?.cancel()
        caretTap = Task {
            for _ in 0..<30 {
                if Task.isCancelled || UITextView.looreTapped(model.content, at: y) { return }
                try? await Task.sleep(nanoseconds: 16_000_000)
            }
        }
    }

    private func upload() {
        if model.uploadPressed() { pickingFile = true }
    }
}

/// The box of a line about a recording, under the text.
private struct StatusBox: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(.vertical, 8)
            .padding(.horizontal, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(LooreColor.bgSurface, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(LooreColor.border))
    }
}

/// What was sent is saved, and the form stays for what was written since (web `SavedMeanwhileNotice`).
/// Just above Send: the person is typing when it comes, and the keyboard's row covers what stands under the text.
struct NodeFormSavedNotice: View {
    let model: NodeFormModel
    let saved: Writing.SavedMeanwhile

    var body: some View {
        Group {
            if model.config.isEdit {
                Text("What you sent is saved. Send saves this change too.")
            } else {
                (Text("What you sent is saved as ")
                 + Text("[an entry](loore-app://entry)").foregroundColor(LooreColor.accent)
                 + Text(". Send saves this text as a new one."))
                    .environment(\.openURL, OpenURLAction { _ in
                        // A form in a sheet closes first; its text is a draft.
                        if let entry = saved.entry { model.openQuoted(entry) }
                        return .handled
                    })
            }
        }
        .font(LooreFont.sans(13.6, .light))
        .foregroundStyle(LooreColor.textPrimary)
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityIdentifier("nodeForm.savedMeanwhile")
    }
}

/// "This entry will be public." just above Send (Peter, 2026-12-11).
struct NodeFormPrivacyNotice: View {
    let text: String

    var body: some View {
        Text(text)
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("nodeForm.privacyNotice")
    }
}

/// The form's actions, in the form or pinned above the keyboard.
/// Send keeps its words; the other actions are icons (#398), so the row fits
/// a phone. When it does not (large text, a recording's extra buttons), the
/// buttons wrap onto another row instead of squeezing their labels.
struct NodeFormActionRow: View {
    let model: NodeFormModel
    let slot: DictationSlot
    let idSuffix: String
    let send: () -> Void
    let upload: () -> Void

    var body: some View {
        FlowLayout(spacing: 8, lineSpacing: 8) {
            Button(action: send) {
                Text(model.sendLabel)
            }
            .buttonStyle(.loorePrimary)
            .disabled(model.loading || model.isGone || !model.isOnline || model.isRecordingBusy)
            .keyboardShortcut(.return, modifiers: .command)
            .accessibilityIdentifier("nodeForm.send.\(idSuffix)")
            if !model.config.isEdit {
                DictationButton(model: model, slot: slot)
                if !model.config.hideAudioUpload {
                    Button(action: upload) {
                        ButtonIcon(systemName: "paperclip")
                    }
                    .buttonStyle(.looreIcon)
                    .disabled(model.isRecordingBusy || model.isGone || !model.aiOn || !model.isOnline)
                    .accessibilityLabel("Upload audio or video")
                    .accessibilityHint(model.audioDisabledReason ?? "")
                    .accessibilityIdentifier("nodeForm.upload")
                }
            }
            // Last in the row, so that its appearing moves no other button:
            // a press aimed at Record must not land on it (A.241).
            if model.hasDraft {
                Button { model.discardPressed() } label: { ButtonIcon(systemName: "trash") }
                    .buttonStyle(.looreIcon)
                    .disabled(model.loading || model.isRecoveringAudio)
                    .accessibilityLabel("Discard draft")
                    .accessibilityIdentifier("nodeForm.discardDraft")
            }
        }
    }
}

/// Dictation into the writing form (M3): the streaming recorder in
/// `Features/Voice/StreamingMicButton.swift` drives `model.dictation*`; the
/// dictation itself is the form's (`slot`).
struct DictationButton: View {
    let model: NodeFormModel
    let slot: DictationSlot

    var body: some View {
        StreamingMicButton(model: model, slot: slot)
    }
}

extension UITextView {
    @MainActor private static weak var looreFocused: UITextView?

    @objc fileprivate func looreIsFocused() { Self.looreFocused = self }

    @MainActor private static func looreField() -> UITextView? {
        looreFocused = nil
        UIApplication.shared.sendAction(#selector(looreIsFocused), to: nil, from: nil, for: nil)
        return looreFocused
    }

    /// - Returns: false while the field with this text doesn't have the focus yet.
    @MainActor fileprivate static func looreTapped(_ text: String, at y: CGFloat) -> Bool {
        guard let field = looreField(), field.text == text else { return false }
        field.looreCaretToEnd(tappedAt: y)
        return true
    }

    /// Below the last line only: a tap on the text is the text view's own.
    func looreCaretToEnd(tappedAt y: CGFloat) {
        guard bounds.minY + y > caretRect(for: endOfDocument).maxY else { return }
        selectedTextRange = textRange(from: endOfDocument, to: endOfDocument)
    }

    /// The words of a dictation come into a text that the person may be writing in (A.247). The field
    /// they write in gets them at once and not with SwiftUI's next update, as a key pressed in between
    /// would put the older text back, and its caret stays at its letter.
    @MainActor
    fileprivate static func looreChange(_ text: () -> String?, _ change: () -> (Int) -> Int) {
        // Not another field, nor one with a word that is still being put together (Japanese, for one).
        let field = looreField().flatMap { $0.text == text() && $0.markedTextRange == nil ? $0 : nil }
        let caret = field?.selectedRange
        let place = change()
        guard let field, let caret, let text = text(), field.text != text else { return }
        field.textStorage.setAttributedString(NSAttributedString(string: text, attributes: field.typingAttributes))
        let from = place(caret.location)
        field.selectedRange = NSRange(location: from, length: place(NSMaxRange(caret)) - from)
    }

    /// Sent to whichever text has the focus (`NodeFormBody.showCaretAgain`).
    @objc fileprivate func looreShowCaret() {
        if let manager = textLayoutManager { manager.ensureLayout(for: manager.documentRange) }
        setNeedsLayout()
        layoutIfNeeded()
        scrollRangeToVisible(selectedRange)
    }
}
