import SwiftUI
import UIKit

// The parts of an errand that stand under a reply, on the Voice screen and on the
// errand's own page (web `ErrandOffer`, `ErrandJudgement`, `errand.css`).

/// A link or quiet button among an errand's buttons (web `.errand-link`), in a row
/// tall enough to be pressed.
struct ErrandLinkStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(configuration.isPressed ? LooreColor.accentHover : LooreColor.accent)
            .multilineTextAlignment(.leading)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
            .opacity(isEnabled ? 1 : 0.5)
    }
}

/// An errand's buttons (web `.errand-button`): outlined, "Send it" filled.
extension ButtonStyle where Self == LooreButtonStyle {
    static var errand: LooreButtonStyle {
        LooreButtonStyle(kind: .primary, font: LooreFont.sans(15.2, .regular))
    }
    static var errandSend: LooreButtonStyle {
        LooreButtonStyle(kind: .filled, font: LooreFont.sans(15.2, .regular))
    }
}

/// Buttons and links beside each other, wrapping.
struct ErrandRow<Content: View>: View {
    @ViewBuilder var content: () -> Content

    var body: some View {
        FlowLayout(spacing: 24, lineSpacing: 6) { content() }
    }
}

/// What a press that did not work says.
struct ErrandProblem: View {
    let text: String?

    var body: some View {
        if let text {
            Text(text)
                .font(LooreFont.sans(16, .light))
                .foregroundStyle(LooreColor.textPrimary)
                .lineSpacing(4)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 10)
                .accessibilityIdentifier("errand.problem")
        }
    }
}

// MARK: - The offer

/// The offer at the end of a reply: its sentence, "Write the note" and "Not now".
/// Nothing goes out from here. `stay`: a voice session goes on, so the note is a link
/// instead of the next screen.
struct ErrandOfferView: View {
    let nodeId: Int
    let content: String
    let toolCallsMeta: [ToolCallMeta]?
    var stay = false

    @Environment(AppState.self) private var app
    @State private var press = ErrandPress()
    /// A press here counts until another reply takes this one's place, or the reply is
    /// read again.
    @State private var pressed: Pressed?

    struct Pressed: Equatable {
        var nodeId: Int
        var errandId: Int?
    }

    /// What the offer shows: whether it waits for an answer, and its errand's id.
    struct Standing: Equatable {
        var waiting: Bool
        var errandId: Int?
    }

    static func standing(_ offer: ToolCallMeta, nodeId: Int, pressed: Pressed?, deleted: Set<Int>) -> Standing {
        let mine = pressed?.nodeId == nodeId ? pressed : nil
        let known = mine?.errandId ?? offer["errand_id"]?.intValue
        let errandId = known.flatMap { deleted.contains($0) ? nil : $0 }
        return Standing(waiting: known == nil && mine == nil && offer.applyStatus == "pending_approval",
                        errandId: errandId)
    }

    var body: some View {
        let line = ErrandText.splitOffer(content).line
        if let offer = ErrandText.offer(toolCallsMeta), !line.isEmpty {
            let now = Self.standing(offer, nodeId: nodeId, pressed: pressed, deleted: app.errands.deleted)
            VStack(alignment: .leading, spacing: 0) {
                if now.waiting { HairlineDivider().padding(.bottom, 18) }
                Text(line)
                    .font(LooreFont.sans(16, .light))
                    .foregroundStyle(LooreColor.textPrimary)
                    .lineSpacing(5)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                    .accessibilityIdentifier("errand.offer")
                if now.waiting {
                    ErrandRow {
                        Button("Write the note") { write() }
                            .buttonStyle(.errand)
                            .accessibilityIdentifier("errand.write")
                        Button("Not now") { setAside() }
                            .buttonStyle(ErrandLinkStyle())
                            .accessibilityIdentifier("errand.notNow")
                    }
                    .disabled(press.busy)
                    .padding(.top, 12)
                }
                if let errandId = now.errandId {
                    OpenErrandButton(id: errandId)
                }
                ErrandProblem(text: press.problem)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 22)
        }
    }

    private func write() {
        Task {
            await press.run {
                let errand: Errand = try await app.api.post(APIPath.errands, json: ["node_id": .int(nodeId)])
                pressed = Pressed(nodeId: nodeId, errandId: errand.id)
                if !stay { app.open(.errand(id: errand.id)) }
            }
        }
    }

    private func setAside() {
        Task {
            await press.run {
                let _: EmptyResponse = try await app.api.post(APIPath.errandsAside, json: ["node_id": .int(nodeId)])
                pressed = Pressed(nodeId: nodeId)
            }
        }
    }
}

struct OpenErrandButton: View {
    let id: Int
    var title = "Open the errand"
    @Environment(AppState.self) private var app

    var body: some View {
        Button(title) { app.open(.errand(id: id)) }
            .buttonStyle(ErrandLinkStyle())
            .accessibilityIdentifier("errand.open")
    }
}

/// On the Voice screen, under the player: the offer of the last reply; after a spoken
/// yes, which has the note written and sends nothing, the way to the note.
struct VoiceErrandSlot: View {
    let content: String?
    let nodeId: Int?
    let toolCallsMeta: [ToolCallMeta]?
    @Environment(AppState.self) private var app

    var body: some View {
        if let content, let nodeId {
            Group {
                if ErrandText.offer(toolCallsMeta) != nil {
                    ErrandOfferView(nodeId: nodeId, content: content, toolCallsMeta: toolCallsMeta, stay: true)
                } else if let id = ErrandText.writtenAfterYes(toolCallsMeta), !app.errands.deleted.contains(id) {
                    OpenErrandButton(id: id).padding(.top, 14)
                }
            }
            .frame(maxWidth: 620)
        }
    }
}

// MARK: - What it means, and the person's word on it

/// Loore's own words, directly under the answer and set apart from what the web said:
/// read alone, an answer that doesn't know the person misleads more often than not.
struct ErrandMeaning<Content: View>: View {
    @ViewBuilder var content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("What this means for you")
                .font(LooreFont.serif(21.6, .regular, relativeTo: .title2))
                .foregroundStyle(LooreColor.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            content()
        }
        .padding(.leading, 18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .leading) {
            Rectangle().fill(LooreColor.accent).frame(width: 2).accessibilityHidden(true)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("errand.meaning")
    }
}

/// The letter or message it brought, for wherever it is to be sent from.
struct CopyDraftButton: View {
    let draft: String

    var body: some View {
        if !draft.isEmpty { CopyButton(title: "Copy the draft", text: draft, identifier: "errand.copyDraft") }
    }
}

/// Copies `text` and says so.
struct CopyButton: View {
    let title: String
    let text: String
    let identifier: String
    @State private var copied = false

    var body: some View {
        HStack(spacing: 11) {
            Button(title) {
                UIPasteboard.general.string = text
                copied = true
                UIAccessibility.post(notification: .announcement, argument: "Copied.")
            }
            .buttonStyle(ErrandLinkStyle())
            .accessibilityIdentifier(identifier)
            if copied {
                Text("Copied.")
                    .font(LooreFont.sans(14.1, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .accessibilityIdentifier("errand.copied")
            }
        }
    }
}

/// "That's what I needed", or "Send it again" with what is missing: most people want
/// their own town or their own paper looked at next. It goes into a new note that is
/// read before it is sent, like the first.
struct ErrandJudgement: View {
    let errand: Errand
    let onChange: (Errand) -> Void

    @Environment(AppState.self) private var app
    @State private var press = ErrandPress()
    @State private var open = false
    @State private var missing = ""
    /// The new note that is there already, changed: it is not written over.
    @State private var newer: Int?
    @FocusState private var focused: Bool

    var body: some View {
        if let next = errand.nextId, !app.errands.deleted.contains(next) {
            OpenErrandButton(id: next, title: "You sent it again: open that errand")
        } else if open {
            form
        } else {
            buttons
        }
    }

    private var buttons: some View {
        VStack(alignment: .leading, spacing: 0) {
            FlowLayout(spacing: 24, lineSpacing: 12) {
                if errand.state == .back {
                    if errand.fine {
                        Text("This is what you needed.")
                            .font(LooreFont.sans(16, .light))
                            .foregroundStyle(LooreColor.textSecondary)
                            .frame(minHeight: 40)
                            .accessibilityIdentifier("errand.isFine")
                    } else {
                        Button("That's what I needed") { fine() }
                            .buttonStyle(.errand)
                            .accessibilityIdentifier("errand.fine")
                    }
                }
                Button(errand.state == .back ? "Send it again with what is missing" : "Send it again") {
                    open = true
                    focused = true
                }
                .buttonStyle(.errand)
                .accessibilityIdentifier("errand.again")
            }
            .disabled(press.busy)
            ErrandProblem(text: press.problem)
        }
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("What is missing?")
                .font(LooreFont.sans(16, .light))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Text("Your own town, a sentence from a paper you have, a date. It is added to the note, and you read the note before it goes.")
                .font(LooreFont.sans(14.7, .light))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(4)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 4)
                .padding(.bottom, 12)
            TextField("", text: $missing, axis: .vertical)
                .lineLimit(4...)
                .focused($focused)
                .errandField(focused: focused) { focused = true }
                .accessibilityLabel("What is missing?")
                .accessibilityIdentifier("errand.missing")
            ErrandRow {
                Button("Add it to the note") { again() }
                    .buttonStyle(.errand)
                    .keyboardShortcut(.return, modifiers: .command)
                    .accessibilityIdentifier("errand.addMissing")
                Button("Cancel") { open = false }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.cancelMissing")
            }
            .disabled(press.busy)
            .padding(.top, 14)
            ErrandProblem(text: press.problem)
            if press.problem != nil, let newer { OpenErrandButton(id: newer, title: "Open the new note") }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func fine() {
        Task { await press.run { onChange(try await app.api.post(APIPath.errand(errand.id, "fine"))) } }
    }

    private func again() {
        Task {
            await press.run {
                do {
                    let new: Errand = try await app.api.post(APIPath.errand(errand.id, "again"),
                                                             json: ["missing": .string(missing)])
                    focused = false
                    app.open(.errand(id: new.id))
                } catch let error as APIError {
                    newer = error.code == "newer" ? error.body?.extra["errand_id"]?.intValue : nil
                    throw error
                }
            }
        }
    }
}

extension View {
    /// A text field of an errand's (web `.errand-question input`).
    func errandField(focused: Bool, onTap: @escaping () -> Void) -> some View {
        font(LooreFont.sans(16, .light))
            .foregroundStyle(LooreColor.textPrimary)
            .lineSpacing(4)
            .padding(.vertical, 11)
            .padding(.horizontal, 13)
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .topLeading)
            .background(LooreColor.bgInput, in: RoundedRectangle(cornerRadius: 4))
            .overlay(RoundedRectangle(cornerRadius: 4)
                .strokeBorder(focused ? LooreColor.accent : LooreColor.borderHover))
            .contentShape(Rectangle())
            .onTapGesture(perform: onTap)
    }
}

// MARK: - Under the result, in the session

/// A long part of what came back, folded under its heading.
struct ErrandFold<Content: View>: View {
    let title: String
    @State var open = false
    @ViewBuilder var content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button { open.toggle() } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(open ? "▾" : "▸").accessibilityHidden(true)
                    Text(title).multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }
                .font(LooreFont.sans(16, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .frame(minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(title)
            .accessibilityValue(open ? "Expanded" : "Collapsed")
            .accessibilityIdentifier("errand.fold.\(title)")
            if open { content().padding(.bottom, 10) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// What stands under the answer in the session: Loore's words, the rest of the entry
/// (`sections`, from `ErrandText.resultParts`), the person's word on it. When the
/// errand is gone or errands are off, only the rest.
struct ErrandUnderResult: View {
    let errandId: Int
    var sections: [ErrandText.Section] = []

    @Environment(AppState.self) private var app
    @State private var errand: Errand?

    /// What stands in the place of Loore's words.
    enum Words: Equatable { case none, writing, said(String) }

    static func words(_ errand: Errand?, sections: [ErrandText.Section]) -> Words {
        guard !sections.isEmpty, let errand else { return .none }
        guard errand.state == .back else { return .writing }
        return errand.meaning.isEmpty ? .none : .said(errand.meaning)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            switch Self.words(errand, sections: sections) {
            case .none: EmptyView()
            case .writing:
                ErrandMeaning {
                    Text("Loore is writing it.")
                        .font(LooreFont.sans(16, .regular))
                        .foregroundStyle(LooreColor.textPrimary)
                }
                .padding(.top, 18)
            case .said(let words):
                ErrandMeaning { MarkdownView(markdown: words) }.padding(.top, 18)
            }
            ForEach(Array(sections.enumerated()), id: \.element.id) { index, section in
                if section.title.isEmpty {
                    let afterFold = index > 0 && !sections[index - 1].title.isEmpty
                    if afterFold { HairlineDivider() }
                    MarkdownView(markdown: section.text).padding(.top, 14).padding(.bottom, 6)
                } else {
                    HairlineDivider().padding(.top, index > 0 && sections[index - 1].title.isEmpty ? 10 : 0)
                    ErrandFold(title: section.title) { MarkdownView(markdown: section.text) }
                }
            }
            if let errand, errand.state == .back {
                VStack(alignment: .leading, spacing: 8) {
                    HairlineDivider().padding(.bottom, 10)
                    ErrandJudgement(errand: errand) { self.errand = $0 }
                    ErrandRow {
                        CopyDraftButton(draft: errand.result?.draft ?? "")
                        OpenErrandButton(id: errand.id, title: "The note, and what it looked at")
                    }
                }
                .padding(.top, 14)
            }
        }
        .task(id: errandId) { await load() }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("errand.underResult")
    }

    private func load() async {
        if errand?.id != errandId { errand = nil }
        while !Task.isCancelled {
            do {
                errand = try await app.api.get(APIPath.errand(errandId), poll: true)
            } catch let error as APIError where error.isNotFound {
                errand = nil // deleted, or errands are off
                return
            } catch {
                // No connection: asked again below.
            }
            guard errand == nil || errand?.state == .away else { return }
            await Poller.sleep(3, wake: .foreground)
        }
    }
}
