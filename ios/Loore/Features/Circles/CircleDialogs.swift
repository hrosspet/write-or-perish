import SwiftUI

// The dialogs of Circles, in the shape of the app's other dialogs (web
// `CircleDialogs.js`, same copy). Present each with `.looreDialog(isPresented:)`.

/// A dialog's main line: sans 300, 1rem, primary.
private struct CircleDialogBody: View {
    let text: String

    var body: some View {
        Text(text)
            .font(LooreFont.sans(16, .light))
            .foregroundStyle(LooreColor.textPrimary)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
    }
}

private struct CircleDialogNote: View {
    let text: String

    var body: some View {
        Text(text)
            .font(LooreFont.sans(14, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// Before a reply is sent into a shared thread: "Send this reply? <names> will
/// see it, with your name." With `aiReply` it stands before an AI reply is
/// generated in the thread whose prompt, written by someone else, reads the
/// requester's own data: the reply is the requester's alone (every AI reply is
/// created private, Peter 2026-11-12), so it names nobody and says what that
/// prompt reads. "Don't ask again in this thread" is remembered by the caller
/// (per thread, per user, on this device; typed replies and AI replies each
/// have their own memory).
struct CircleReplyDialog: View {
    let names: [String]
    var aiReply = false
    /// With `aiReply`: the requester's own artifacts the reply's prompt reads.
    var aiReads: [String] = []
    /// With `aiReply`: the prompt is an older version of Loore's own default.
    var olderDefault = false
    /// `dontAskAgain`
    let onConfirm: (Bool) -> Void
    let onCancel: () -> Void
    @State private var dontAskAgain = false

    static func title(aiReply: Bool) -> String { aiReply ? CirclesWording.aiReplyDialogTitle : "Send this reply?" }

    static func body(names: [String], aiReply: Bool, aiReads: [String] = [], olderDefault: Bool = false) -> String {
        guard aiReply else { return "\(CirclesWording.joinNames(names)) will see it, with your name." }
        return olderDefault ? CirclesWording.aiReplyOlderDefaultDialogBody(aiReads: aiReads)
            : CirclesWording.aiReplyPrivateDialogBody(aiReads: aiReads)
    }

    static func confirmLabel(aiReply: Bool) -> String { aiReply ? CirclesWording.aiReplyDialogConfirm : "Send reply" }

    var body: some View {
        LooreDialogCard(title: Self.title(aiReply: aiReply)) {
            CircleDialogBody(text: Self.body(names: names, aiReply: aiReply, aiReads: aiReads,
                                             olderDefault: olderDefault))
            Button {
                dontAskAgain.toggle()
            } label: {
                HStack(spacing: 12) {
                    Image(systemName: dontAskAgain ? "checkmark.square" : "square")
                        .font(.system(size: 20, weight: .light))
                        .foregroundStyle(dontAskAgain ? LooreColor.accent : LooreColor.textSecondary)
                        .accessibilityHidden(true)
                    Text("Don't ask again in this thread")
                }
                .font(LooreFont.sans(14, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .frame(minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityAddTraits(.isToggle)
            .accessibilityValue(dontAskAgain ? "Checked" : "Not checked")
            .accessibilityIdentifier("circles.dontAskAgain")
            HStack(spacing: 10) {
                Spacer()
                Button("Cancel", action: onCancel).buttonStyle(.looreOutline)
                Button(Self.confirmLabel(aiReply: aiReply)) { onConfirm(dontAskAgain) }
                    .buttonStyle(.looreFilled)
                    .accessibilityIdentifier("circles.replyConfirm")
            }
        }
    }
}

/// Adding a person to a circle: Cancel, "Also show earlier entries" (= also
/// the entries already shared with the circle; the real count is stated),
/// and the emphasized "Add <name>", which is for entries shared from now on.
struct AddCircleMemberDialog: View {
    let name: String
    let circleName: String
    let sharedCount: Int
    var busy = false
    /// `includeExisting`
    let onChoice: (Bool) -> Void
    let onCancel: () -> Void

    /// What each button sends as `include_existing`.
    static let emphasizedIncludesExisting = false
    static let plainIncludesExisting = true

    /// "Also show earlier entries" is offered when there are earlier entries.
    static func offersEarlier(sharedCount: Int) -> Bool { sharedCount > 0 }

    var body: some View {
        LooreDialogCard(title: CirclesWording.addMemberTitle(name: name, circle: circleName)) {
            CircleDialogBody(text: CirclesWording.addMemberBody(name: name, circle: circleName, sharedCount: sharedCount))
            CircleDialogNote(text: CirclesWording.addMemberNote(name: name))
            FlowLayout(spacing: 10, lineSpacing: 10) {
                Button("Cancel", action: onCancel).buttonStyle(.looreOutline)
                if Self.offersEarlier(sharedCount: sharedCount) {
                    Button(CirclesWording.addMemberAlsoEarlier) { onChoice(Self.plainIncludesExisting) }
                        .buttonStyle(.looreOutline)
                        .accessibilityIdentifier("circles.alsoEarlier")
                }
                Button(CirclesWording.addMemberConfirm(name: name)) { onChoice(Self.emphasizedIncludesExisting) }
                    .buttonStyle(.looreFilled)
                    .accessibilityIdentifier("circles.addConfirm")
            }
            .disabled(busy)
        }
    }
}

/// A plain yes/no (delete a circle, remove or hide a person, leave). `note`:
/// a line of small print under the message.
struct CircleConfirmDialog: View {
    let title: String
    let message: String
    var note: String? = nil
    let confirmLabel: String
    var busy = false
    let onConfirm: () -> Void
    let onCancel: () -> Void

    var body: some View {
        LooreDialogCard(title: title) {
            CircleDialogBody(text: message)
            if let note { CircleDialogNote(text: note) }
            FlowLayout(spacing: 10, lineSpacing: 10) {
                Button("Cancel", action: onCancel).buttonStyle(.looreOutline)
                Button(confirmLabel, action: onConfirm)
                    .buttonStyle(.looreFilled)
                    .accessibilityIdentifier("circles.confirm")
            }
            .disabled(busy)
        }
    }
}

// MARK: - Marks

/// Two overlapping rings, stroke only: the mark of a shared entry.
struct CirclesIcon: View {
    var size: CGFloat = 18
    var color: Color = LooreColor.accent

    var body: some View {
        Canvas { context, canvas in
            let scale = canvas.width / 20
            let radius = 5 * scale
            for cx in [7.5, 12.5] {
                let rect = CGRect(x: cx * scale - radius, y: 10 * scale - radius, width: radius * 2, height: radius * 2)
                context.stroke(Path(ellipseIn: rect), with: .color(color), lineWidth: 1.4 * scale)
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

/// A ring around a dot: the banner's mark.
struct SharedMark: View {
    var size: CGFloat = 20
    var color: Color = LooreColor.accent

    var body: some View {
        Canvas { context, canvas in
            let scale = canvas.width / 20
            for radius in [7.5, 2.5] {
                let r = radius * scale
                let rect = CGRect(x: 10 * scale - r, y: 10 * scale - r, width: r * 2, height: r * 2)
                context.stroke(Path(ellipseIn: rect), with: .color(color), lineWidth: 1.4 * scale)
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

/// The circles icon after a shared entry's author and time. A tap lists
/// everyone who can read the entry and its replies: people by name, never the
/// circle's name.
struct CircleReadersButton: View {
    let audience: NodeAudience
    let me: String?
    @State private var showing = false

    var body: some View {
        Button {
            showing.toggle()
        } label: {
            CirclesIcon()
                .frame(minWidth: 32, minHeight: 28)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Who can read this")
        .accessibilityIdentifier("thread.readers")
        .popover(isPresented: $showing, attachmentAnchor: .rect(.bounds), arrowEdge: .top) {
            VStack(alignment: .leading, spacing: 4) {
                Text(CirclesWording.readersListTitle)
                    .font(LooreFont.sans(12, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                ForEach(CirclesWording.readerLines(audience, me: me), id: \.self) { line in
                    Text(line)
                        .font(LooreFont.sans(14, .light))
                        .foregroundStyle(LooreColor.textPrimary)
                }
                if audience.readsOnlyThread {
                    Text(CirclesWording.readsOnlyThread)
                        .font(LooreFont.sans(12.8, .light))
                        .foregroundStyle(LooreColor.textSecondary)
                        .padding(.top, 2)
                        .accessibilityIdentifier("thread.readersList.threadOnly")
                }
            }
            .padding(.vertical, 12)
            .padding(.horizontal, 14)
            .frame(minWidth: 230, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
            .presentationCompactAdaptation(.popover)
            .presentationBackground(LooreColor.bgCardHover)
            .accessibilityIdentifier("thread.readersList")
        }
    }
}

/// The banner over a shared entry, for a reader. `onLeave`: the quiet "Leave"
/// under the sentence (Peter, 2026-11-23); nil shows none. `onTells`: the
/// switch of a thread of two (`ThreadTellsSwitch`).
struct SharedEntryBanner: View {
    let audience: NodeAudience
    var onLeave: (() -> Void)?
    var onTells: ((Bool) async -> Bool)?

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            SharedMark().padding(.top, 2)
            VStack(alignment: .leading, spacing: 0) {
                Text(CirclesWording.sharedBannerText(audience))
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.textPrimary)
                    .lineSpacing(4)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("thread.sharedBannerText")
                if let onTells, CirclesWording.hasTellsSwitch(audience) {
                    ThreadTellsSwitch(other: audience.other ?? "", on: audience.tells ?? false, onChange: onTells)
                }
                if let onLeave {
                    Button(action: onLeave) {
                        Text(CirclesWording.leaveLabel)
                            .font(LooreFont.sans(13, .light))
                            .foregroundStyle(LooreColor.textSecondary)
                            .frame(minWidth: 44, minHeight: 44, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Stop reading this thread and take your name off its readers")
                    .accessibilityIdentifier("thread.leave")
                }
            }
        }
        .padding(.top, 14)
        .padding(.bottom, onLeave == nil ? 14 : 4)
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LooreColor.bgSurface, in: RoundedRectangle(cornerRadius: LooreRadius.small))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.small).strokeBorder(LooreColor.borderHover))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("thread.sharedBanner")
    }
}

/// In the banner of a thread of two: whether Home has a line for the viewer
/// when the other person writes there (web `ThreadTellsSwitch`). Theirs alone;
/// the other person is not told. `onChange` answers whether it worked.
struct ThreadTellsSwitch: View {
    let other: String
    let on: Bool
    let onChange: (Bool) async -> Bool
    @State private var busy = false
    @State var failed = false

    var body: some View {
        FlowLayout(spacing: 6, lineSpacing: 0) {
            Text(CirclesWording.tellsText(other: other, on: on))
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("thread.tellsText")
            Button(action: change) {
                Text(CirclesWording.tellsButton(on: on))
                    .font(LooreFont.sans(12.8, .light))
                    .foregroundStyle(LooreColor.accent)
                    .frame(minWidth: 44, minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(busy)
            .accessibilityIdentifier("thread.tells")
            if failed {
                Text(CirclesWording.tellsFailed)
                    .font(LooreFont.sans(12.8, .light))
                    .foregroundStyle(LooreColor.error)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("thread.tellsFailed")
            }
        }
    }

    private func change() {
        guard !busy else { return }
        busy = true
        failed = false
        Task {
            failed = !(await onChange(!on))
            busy = false
            if failed { AccessibilityNotification.Announcement(CirclesWording.tellsFailed).post() }
        }
    }
}
