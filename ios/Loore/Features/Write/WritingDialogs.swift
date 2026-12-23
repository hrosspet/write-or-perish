import SwiftUI

// The web's writing and deletion dialogs, same copy (map D §4.5–§4.9, §7).
// Present each with `.looreDialog(isPresented:)`.

/// Per-entry character cap (`SplitContentDialog.NODE_CHAR_CAP`).
let nodeCharCap = 100_000

/// "Regenerate audio?" (edit of an entry with generated TTS whose text changed).
struct RegenerateTtsDialog: View {
    let onChoice: (Bool) -> Void
    let onCancel: () -> Void

    var body: some View {
        LooreDialogCard(title: "Regenerate audio?") {
            DialogBodyText(text: "This entry has generated audio that won't match your edits. Keep the existing audio, or regenerate it (it'll be created fresh the next time you play it).")
            VStack(spacing: 8) {
                ChoiceButton(title: "Regenerate audio",
                             subtitle: "Removes the outdated audio; new audio is generated on next play.",
                             tone: .accent) { onChoice(true) }
                ChoiceButton(title: "Keep existing audio", subtitle: "Saves your edits; the current audio stays as-is.",
                             tone: .primary) { onChoice(false) }
                ChoiceButton(title: "Cancel", action: onCancel)
            }
        }
    }
}

/// "Apply to replies too?" (privacy / AI usage changed on an entry with replies).
struct ApplyToRepliesDialog: View {
    let privacyChanged: Bool
    let aiUsageChanged: Bool
    /// One of Loore's replies, not an entry.
    var isReply = false
    /// Other people may have replied below it: theirs don't change.
    var othersReply = false
    let onChoice: (Bool) -> Void
    let onCancel: () -> Void

    private var what: String {
        if privacyChanged && aiUsageChanged { return "privacy and AI usage" }
        return privacyChanged ? "privacy" : "AI usage"
    }

    var body: some View {
        let it = isReply ? "reply" : "entry"
        LooreDialogCard(title: "Apply to replies too?") {
            DialogBodyText(text: "You changed the \(what) of \(isReply ? "a reply" : "an entry") that has replies.")
            VStack(spacing: 8) {
                ChoiceButton(title: "Only this \(it)", subtitle: "Replies keep their current settings.",
                             tone: .primary) { onChoice(false) }
                ChoiceButton(title: "This \(it) and the replies below it",
                             subtitle: DeleteWords.yoursAndLoores + (othersReply ? " Other people's replies don't change." : ""),
                             tone: .accent) { onChoice(true) }
                ChoiceButton(title: "Cancel", action: onCancel)
            }
        }
    }
}

/// "Long entry": above the cap, a new entry can be split into connected entries.
struct SplitContentDialog: View {
    let charCount: Int
    let onConfirm: () -> Void
    let onCancel: () -> Void

    static func parts(_ count: Int) -> Int { max(2, Int((Double(count) / Double(nodeCharCap)).rounded(.up))) }

    var body: some View {
        let parts = Self.parts(charCount)
        LooreDialogCard(title: "Long entry") {
            DialogBodyText(text: "This text is \(jsLocaleNumber(charCount)) characters — above the \(jsLocaleNumber(nodeCharCap))-character limit for a single entry. It can be saved as ~\(parts) connected entries: they read as one continuous text and stay together in the thread.")
            VStack(spacing: 8) {
                ChoiceButton(title: "Split into ~\(parts) connected entries",
                             subtitle: "Split happens on line breaks — no line is cut in half.",
                             tone: .accent, action: onConfirm)
                ChoiceButton(title: "Cancel", action: onCancel)
            }
        }
    }
}

/// "This reply will be public" (a reply under a public node), with "Don't show this again".
struct PublicReplyDialog: View {
    let onConfirm: () -> Void
    let onCancel: () -> Void
    @State private var dontShowAgain = false

    var body: some View {
        LooreDialogCard(title: "This reply will be public") {
            DialogBodyText(text: "You're responding in a public thread, so your reply will be visible to everyone — including people who aren't signed in. To think about this privately instead, quote it into one of your own threads.")
            Button {
                dontShowAgain.toggle()
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: dontShowAgain ? "checkmark.square" : "square")
                        .font(.system(size: 15, weight: .light))
                        .accessibilityHidden(true)
                    Text("Don't show this again")
                }
                .accessibilityAddTraits(.isToggle)
                .accessibilityValue(dontShowAgain ? "On" : "Off")
                .font(LooreFont.sans(13.1, .light))
                .foregroundStyle(LooreColor.textMuted)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityValue(dontShowAgain ? "Checked" : "Not checked")
            HStack(spacing: 10) {
                Spacer()
                Button("Cancel", action: onCancel).buttonStyle(.looreOutline)
                Button("Publish reply") {
                    if dontShowAgain { UserDefaults.standard.set("true", forKey: DefaultsKey.publicReplyAck) }
                    onConfirm()
                }
                .buttonStyle(.looreFilled)
            }
        }
    }
}

/// "Not public yet" (web `QuotesNotPublicDialog`): something about to be public
/// quotes an entry that isn't, and nothing was saved. One row per quoted entry;
/// an entry the user can open is tappable. OK returns to the form.
struct QuotesNotPublicDialog: View {
    let refusal: QuotesNotPublic
    let onOpen: (Int) -> Void
    let onClose: () -> Void

    var body: some View {
        LooreDialogCard(title: "Not public yet") {
            DialogBodyText(text: refusal.message)
            VStack(spacing: 8) {
                ForEach(refusal.quoted) { quoted in
                    if quoted.canOpen {
                        Button { onOpen(quoted.id) } label: { row(quoted) }
                            .buttonStyle(.plain)
                            .accessibilityHint("Opens the quoted entry")
                            .accessibilityIdentifier("quotesNotPublic.open.\(quoted.id)")
                    } else {
                        row(quoted)
                    }
                }
            }
            HStack {
                Spacer()
                Button("OK", action: onClose)
                    .buttonStyle(.looreOutline)
                    .accessibilityIdentifier("quotesNotPublic.ok")
            }
        }
    }

    private func row(_ quoted: QuotesNotPublic.Quoted) -> some View {
        Text(quoted.rowText)
            .font(LooreFont.sans(13.8, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(3)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 10)
            .padding(.horizontal, 12)
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(LooreColor.border))
            .contentShape(Rectangle())
    }
}

/// The delete dialog's variants (web `DeleteConfirmDialog`).
struct DeleteConfirmDialog: View {
    enum Mode: Equatable {
        /// `isReply`: one of Loore's replies, not an entry. `othersReply`: other
        /// people may have replied, so the dialog says that theirs stay.
        case single(hasChildren: Bool, isReply: Bool, othersReply: Bool)
        case thread(othersReply: Bool)
        /// A reply pinned in somebody else's thread, from its Log card: the
        /// reply and what stands below it, not the thread.
        case pinned
        /// A saved reference (References list and page).
        case reference
        /// A custom artifact with all its versions (#603). `unsavedEdits`: its
        /// page holds edits that go with it.
        case artifact(title: String, unsavedEdits: Bool)
        /// The follow-up when the delete would leave only the system prompt.
        case prompt(listedIn: String)
    }

    let mode: Mode
    /// withDescendants (single/thread) or includePrompt (prompt).
    let onConfirm: (Bool) -> Void
    let onCancel: () -> Void

    var body: some View {
        switch mode {
        case .prompt(let listedIn):
            LooreDialogCard(title: "Delete the system prompt too?") {
                DialogBodyText(text: "Nothing else is left in this session. If you keep the system prompt, \(listedIn) shows the session by its text.")
                VStack(spacing: 8) {
                    ChoiceButton(title: "Also delete the system prompt", subtitle: "The whole session leaves \(listedIn).",
                                 tone: .accent) { onConfirm(true) }
                    ChoiceButton(title: "Keep the system prompt", subtitle: "You can continue the session from it.",
                                 tone: .primary) { onConfirm(false) }
                    ChoiceButton(title: "Cancel", action: onCancel)
                }
            }
        case .reference:
            LooreDialogCard(title: "Delete reference?") {
                DialogBodyText(text: "It leaves your saved references and search. The original stays where it is.")
                VStack(spacing: 8) {
                    ChoiceButton(title: "Delete", tone: .accent) { onConfirm(false) }
                        .accessibilityIdentifier("reference.confirmDelete")
                    ChoiceButton(title: "Cancel", action: onCancel)
                }
            }
        case .artifact(let title, let unsavedEdits):
            LooreDialogCard(title: "Delete artifact?") {
                DialogBodyText(attributed: Self.artifactBody(title: title, unsavedEdits: unsavedEdits))
                VStack(spacing: 8) {
                    ChoiceButton(title: "Delete", tone: .accent) { onConfirm(false) }
                        .accessibilityIdentifier("artifact.confirmDelete")
                    ChoiceButton(title: "Cancel", action: onCancel)
                        .accessibilityIdentifier("artifact.cancelDelete")
                }
            }
        case .thread(let othersReply):
            LooreDialogCard(title: "Delete the whole thread?") {
                DialogBodyText(text: DeleteWords.threadBody(othersReply: othersReply))
                VStack(spacing: 8) {
                    ChoiceButton(title: "Delete thread", tone: .accent) { onConfirm(true) }
                    ChoiceButton(title: "Cancel", action: onCancel)
                }
            }
        case .pinned:
            LooreDialogCard(title: DeleteWords.title(isReply: true)) {
                DialogBodyText(text: DeleteWords.pinnedBody)
                VStack(spacing: 8) {
                    ChoiceButton(title: "Delete", tone: .accent) { onConfirm(true) }
                    ChoiceButton(title: "Cancel", action: onCancel)
                }
            }
        case .single(let hasChildren, let isReply, let othersReply) where hasChildren:
            LooreDialogCard(title: DeleteWords.title(isReply: isReply)) {
                DialogBodyText(text: "There are replies below it.")
                VStack(spacing: 8) {
                    ChoiceButton(title: "Delete only this \(isReply ? "reply" : "entry")",
                                 subtitle: DeleteWords.onlyThis(isReply: isReply),
                                 tone: .primary) { onConfirm(false) }
                    ChoiceButton(title: "Delete it and the replies below it",
                                 subtitle: DeleteWords.withReplies(othersReply: othersReply), tone: .accent) { onConfirm(true) }
                    ChoiceButton(title: "Cancel", action: onCancel)
                }
            }
        case .single(_, let isReply, _):
            LooreDialogCard(title: DeleteWords.title(isReply: isReply)) {
                DialogBodyText(text: "The text is deleted, with its earlier versions.")
                VStack(spacing: 8) {
                    ChoiceButton(title: "Delete", tone: .accent) { onConfirm(false) }
                    ChoiceButton(title: "Cancel", action: onCancel)
                }
            }
        }
    }
}

/// The words around deleting an entry (web `utils/deleteWords`, A.243). What
/// the person wrote is an "entry", what Loore wrote a "reply"; other people are
/// named only where they can read along.
enum DeleteWords {
    static let failed = "This could not be deleted. Please try again."
    static let yoursAndLoores = "Yours and Loore's."

    static func title(isReply: Bool) -> String { "Delete this \(isReply ? "reply" : "entry")?" }

    static func onlyThis(isReply: Bool) -> String {
        "The replies stay, and they may repeat what it said. The \(isReply ? "reply" : "entry") shows as deleted."
    }

    static func withReplies(othersReply: Bool) -> String {
        yoursAndLoores + (othersReply ? " What other people wrote stays." : "")
    }

    /// The dialog for a card of the Log. `cards`: another card of the same
    /// thread can be one that others read. A card without a level shows
    /// somebody else's reply; a public reply that has no card is not known here.
    static func logMode(_ card: LogCard?, among cards: [LogCard]) -> DeleteConfirmDialog.Mode {
        guard let card else { return .thread(othersReply: false) }
        guard card.canRename else { return .pinned }
        return .thread(othersReply: ([card] + cards).contains {
            $0.threadRootId == card.threadRootId && $0.privacyLevel != .private
        })
    }

    static func threadBody(othersReply: Bool) -> String {
        "Everything you wrote in it is deleted, and so are Loore's replies."
            + (othersReply ? " What other people wrote stays, and above it your entries show as deleted." : "")
    }

    static let pinnedBody =
        "This reply and everything below it is deleted, yours and Loore's. What other people wrote stays."

    /// "Deleted, with 3 replies and the system prompt." `scheduled`: every
    /// entry the server took, the one asked for and the prompt among them.
    static func note(scheduled: Int, promptDeleted: Bool) -> String {
        let replies = scheduled - 1 - (promptDeleted ? 1 : 0)
        var parts: [String] = []
        if replies > 0 { parts.append("\(replies) repl\(replies == 1 ? "y" : "ies")") }
        if promptDeleted { parts.append("the system prompt") }
        return parts.isEmpty ? "Deleted." : "Deleted, with \(parts.joined(separator: " and "))."
    }

    /// Whether other people's replies can stand under an entry: others can read
    /// it, or one of the replies below it on the page, or one of these is
    /// somebody else's.
    static func othersMayReply(privacy: PrivacyLevel?, replies: [TreeNode] = [], me: Int?) -> Bool {
        if let privacy, privacy != .private { return true }
        return replies.contains { reply in
            (!reply.inaccessible && isSomebodyElses(reply.userId, type: reply.nodeType, model: reply.llmModel, me: me))
                || othersMayReply(privacy: reply.privacyLevel, replies: reply.children, me: me)
        }
    }

    /// The same for an ancestor of the entry the page shows: it comes without
    /// its replies, and the page holds the ones that lead here.
    static func othersMayReply(to ancestor: AncestorNode, on page: NodeDetail?, me: Int?) -> Bool {
        if othersMayReply(privacy: ancestor.privacyLevel, me: me) { return true }
        guard let page, let at = page.ancestors.firstIndex(where: { $0.id == ancestor.id }) else { return false }
        return page.ancestors[(at + 1)...].contains {
            othersMayReply(privacy: $0.privacyLevel, me: me)
                || isSomebodyElses($0.userId, type: $0.nodeType, model: $0.llmModel, me: me)
        } || isSomebodyElses(page.user?.id, type: page.nodeType, model: page.llmModel, me: me)
            || othersMayReply(privacy: page.privacyLevel, replies: page.children, me: me)
    }

    private static func isSomebodyElses(_ writer: Int?, type: NodeType, model: String?, me: Int?) -> Bool {
        guard type != .llm, model == nil, let me, let writer else { return false }
        return writer != me
    }
}

extension DeleteConfirmDialog {
    /// "**<title>** is deleted, with its earlier versions. Loore no longer
    /// reads it." (web `DeleteConfirmDialog` "artifact"; like node
    /// deletion, nothing about the 30 days before the rows are purged).
    static func artifactBody(title: String, unsavedEdits: Bool) -> AttributedString {
        var text = DialogBodyText.strong(title)
        text += AttributedString(" is deleted, with its earlier versions. Loore no longer reads it.")
        if unsavedEdits { text += AttributedString(" Your unsaved edits go with it.") }
        return text
    }
}

/// "Rename thread" (Log cards): 120 characters; empty clears the name.
struct RenameThreadDialog: View {
    let currentName: String
    let fallbackTitle: String
    let saving: Bool
    let onSave: (String) -> Void
    let onCancel: () -> Void
    @State private var value = ""
    @FocusState private var focused: Bool

    private var unchanged: Bool { value.jsTrimmed == currentName.jsTrimmed }

    var body: some View {
        LooreDialogCard(title: "Rename thread") {
            TextField("", text: $value, prompt: loorePrompt(fallbackTitle.isEmpty ? "Thread name" : fallbackTitle))
                .textFieldStyle(LooreTextFieldStyle(isFocused: focused))
                .focused($focused)
                .disabled(saving)
                .submitLabel(.done)
                .onSubmit(save)
                .onChange(of: value) { _, new in
                    if new.jsLength > 120 { value = new.jsPrefix(120) }
                }
                .accessibilityLabel("Thread name")
            Text("Shown on this thread's Log card. Leave it empty to show the entry's own title.")
                .font(LooreFont.sans(13.1, .light))
                .foregroundStyle(LooreColor.textMuted)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Spacer()
                Button("Cancel", action: onCancel).buttonStyle(.looreOutline)
                Button(saving ? "Saving…" : "Save", action: save)
                    .buttonStyle(.loorePrimary)
                    .disabled(saving || unchanged)
            }
        }
        .onAppear {
            value = currentName
            focused = true
        }
    }

    private func save() {
        guard !saving, !unchanged else { return }
        onSave(value.jsTrimmed)
    }
}

/// "Edit prompt for this thread only?" (editing a prompt-rooted system node).
struct PromptEditConfirmDialog: View {
    let onConfirm: () -> Void
    let onCancel: () -> Void
    let onOpenPrompts: () -> Void

    var body: some View {
        LooreDialogCard(title: "Edit prompt for this thread only?") {
            DialogBodyText(text: "This changes the system prompt in this conversation only. Future threads won't be affected, and updates to your prompt template won't reach this thread anymore.")
            HStack(spacing: 4) {
                Text("To edit the template for all future threads, go to")
                Button("Prompts", action: onOpenPrompts)
                    .buttonStyle(.plain)
                    .foregroundStyle(LooreColor.accent)
                    .underline()
                Text(".")
            }
            .font(LooreFont.sans(13.1, .light))
            .foregroundStyle(LooreColor.textMuted)
            HStack(spacing: 12) {
                Spacer()
                Button("Cancel", action: onCancel).buttonStyle(.looreOutline)
                Button("Edit for this thread", action: onConfirm).buttonStyle(.loorePrimary)
                Spacer()
            }
        }
    }
}
