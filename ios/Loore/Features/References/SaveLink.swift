import SwiftUI

// Save a link (web `SaveLinkField.js`): a field at the top of References.
// The server opens the page, takes its title, author, date and readable
// text, and keeps it as a reference (`POST /api/external/save-link`).

/// The words of Save a link; the web says the same.
enum SaveLinkCopy {
    static let placeholder = "Paste a link"
    static let saved = "Saved"
    static let savedWithoutText = savedWithoutText(tweet: false)
    static let alreadySaved = "Already in your references"
    /// Saved before without text, and the text is in now.
    static let textFilledIn = "Saved. The text is in now."
    static let unreachable = "Loore could not be reached. Try again."
    static let xBookmarksNote = "For tweets, bookmarking on X also works: bookmarks come in every night."
    static let pasteTheText = "Paste the text"

    static func savedWithoutText(tweet: Bool) -> String {
        "Saved the link. Loore could not read this \(tweet ? "tweet" : "page"); open it to paste the text."
    }

    static func stillWithoutText(tweet: Bool) -> String {
        "Already in your references. Loore still could not read this \(tweet ? "tweet" : "page"); open it to paste the text."
    }

    /// On a reference that has no text (`ReferenceDetailView`).
    static func textMissingNote(tweet: Bool) -> String {
        "Loore could not read this \(tweet ? "tweet" : "page")."
    }
}

/// `POST /api/external/save-link`: 201 new, 200 already saved.
struct SaveLinkAnswer: Decodable, Equatable, Sendable {
    var created: Bool
    var updated: Bool
    var id: Int?
    var source: String?
    /// The saved reference has no text: Loore could not read the page.
    var textMissing: Bool
    /// Why Loore could not read it (`not_html`, `too_short`, `tweet_unavailable`, …).
    var reason: String?
    /// The reference as the list shows it.
    var item: ExternalItem?

    enum CodingKeys: String, CodingKey {
        case created, updated, id, source, reason, item
        case textMissing = "text_missing"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        created = c.tolerant(.created, default: false)
        updated = c.tolerant(.updated, default: false)
        id = c.flexibleInt(.id)
        source = c.tolerant(.source)
        textMissing = c.tolerant(.textMissing, default: false)
        reason = c.tolerant(.reason)
        item = c.tolerant(.item)
    }
}

/// What one press of Save came to.
enum SaveLinkOutcome: Equatable {
    case saved(ExternalItem?)
    case savedWithoutText(ExternalItem?, tweet: Bool)
    /// Saved before, nothing changed.
    case alreadySaved(id: Int?, item: ExternalItem?)
    /// Saved before without text; this save filled it in.
    case textFilledIn(id: Int?, item: ExternalItem?)
    /// Saved before without text, and still without it.
    case stillWithoutText(id: Int?, item: ExternalItem?, tweet: Bool)
    /// Nothing saved; the words stay under the field.
    case refused(String)

    /// The toast it shows (a refusal shows none) and for how long.
    var toast: (text: String, seconds: Double)? {
        switch self {
        case .saved: return (SaveLinkCopy.saved, 3)
        case .savedWithoutText(_, let tweet): return (SaveLinkCopy.savedWithoutText(tweet: tweet), 6)
        case .alreadySaved: return (SaveLinkCopy.alreadySaved, 3)
        case .textFilledIn: return (SaveLinkCopy.textFilledIn, 3)
        case .stillWithoutText(_, _, let tweet): return (SaveLinkCopy.stillWithoutText(tweet: tweet), 6)
        case .refused: return nil
        }
    }

    /// A reference saved before (scrolled to when listed, else opened).
    var savedBefore: (id: Int?, item: ExternalItem?)? {
        switch self {
        case .alreadySaved(let id, let item), .textFilledIn(let id, let item),
             .stillWithoutText(let id, let item, _):
            return (id, item)
        default:
            return nil
        }
    }
}

/// The field's state: the link, whether a save is under way, and a refusal.
@MainActor
@Observable
final class SaveLinkModel {
    var link: String {
        didSet { if link != oldValue { refusal = nil } }
    }
    private(set) var saving = false
    /// Why the last link was not saved (not a link, a private address, a
    /// limit); shown until the link changes.
    private(set) var refusal: String?

    init(link: String = "") { self.link = link }

    var canSave: Bool { !saving && !link.jsTrimmed.isEmpty }

    /// The system paste control's strings: the link in the first one.
    func paste(_ strings: [String]) {
        guard let first = strings.first else { return }
        link = Self.link(fromPasted: first)
    }

    /// The first http(s) link in pasted text ("Look at this https://…"),
    /// else the text itself, trimmed (the server says what is not a link).
    nonisolated static func link(fromPasted text: String) -> String {
        let trimmed = text.jsTrimmed
        if trimmed.range(of: #"^https?://\S+$"#, options: [.regularExpression, .caseInsensitive]) != nil {
            return trimmed
        }
        guard let range = trimmed.range(of: #"https?://[^\s<>"']+"#, options: [.regularExpression, .caseInsensitive])
        else { return trimmed }
        var found = String(trimmed[range])
        while let last = found.last, ".,;:!?)]}'\"".contains(last) { found.removeLast() }
        return found
    }

    /// Sends the link. Clears the field after a save; keeps it with the
    /// refusal otherwise.
    func save(api: APIClient) async -> SaveLinkOutcome? {
        guard canSave else { return nil }
        let url = link.jsTrimmed
        saving = true
        refusal = nil
        defer { saving = false }
        do {
            let answer: SaveLinkAnswer = try await api.post(APIPath.saveLink, json: .object(["url": .string(url)]))
            link = ""
            return Self.outcome(of: answer)
        } catch {
            let message = Self.refusalMessage(for: error)
            refusal = message
            return .refused(message)
        }
    }

    nonisolated static func outcome(of answer: SaveLinkAnswer) -> SaveLinkOutcome {
        let tweet = ReferenceUtils.tweetSources.contains(answer.source ?? "")
        if answer.created {
            return answer.textMissing ? .savedWithoutText(answer.item, tweet: tweet) : .saved(answer.item)
        }
        let id = answer.id ?? answer.item?.id
        if answer.textMissing { return .stillWithoutText(id: id, item: answer.item, tweet: tweet) }
        if answer.updated { return .textFilledIn(id: id, item: answer.item) }
        return .alreadySaved(id: id, item: answer.item)
    }

    /// The server's own words for a refusal, as a sentence; without an
    /// answer, that Loore could not be reached.
    nonisolated static func refusalMessage(for error: Error) -> String {
        guard let message = (error as? APIError)?.serverMessage?.jsTrimmed, !message.isEmpty else {
            return SaveLinkCopy.unreachable
        }
        return message.last.map { ".!?".contains($0) } == true ? message : message + "."
    }
}

/// The field, its Paste and Save buttons, the refusal, and the note on X
/// bookmarks for an account with X connected.
struct SaveLinkField: View {
    @Bindable var model: SaveLinkModel
    var xConnected: Bool
    var onSave: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                TextField("", text: $model.link, prompt: loorePrompt(SaveLinkCopy.placeholder))
                    .textFieldStyle(LooreTextFieldStyle())
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                    .submitLabel(.done)
                    .onSubmit(onSave)
                    .disabled(model.saving)
                    .opacity(model.saving ? 0.6 : 1)
                    .accessibilityLabel(SaveLinkCopy.placeholder)
                    .accessibilityIdentifier("saveLink.field")
                // The system paste control: it reads the clipboard only when
                // tapped, so iOS asks no permission (`UIPasteboard` read on
                // appear would).
                PasteButton(payloadType: String.self) { strings in
                    Task { @MainActor in model.paste(strings) }
                }
                .labelStyle(.titleOnly)
                .buttonBorderShape(.roundedRectangle(radius: LooreRadius.small))
                .tint(LooreColor.accent)
                .disabled(model.saving)
                .accessibilityIdentifier("saveLink.paste")
                Button(model.saving ? "Saving…" : "Save", action: onSave)
                    .buttonStyle(SaveLinkButtonStyle(dimmed: !model.canSave && !model.saving))
                    .disabled(!model.canSave)
                    .accessibilityIdentifier("saveLink.save")
            }
            if let refusal = model.refusal {
                Text(refusal)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("saveLink.refusal")
            }
            if xConnected {
                Text(SaveLinkCopy.xBookmarksNote)
                    .font(LooreFont.sans(12.8, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

/// The web's accent-filled Save button.
private struct SaveLinkButtonStyle: ButtonStyle {
    /// Nothing to save yet (not while saving: "Saving…" stays bright).
    var dimmed: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(14.4, .regular))
            .foregroundStyle(LooreColor.bgDeep)
            .lineLimit(1)
            .fixedSize()
            .padding(.vertical, 12)
            .padding(.horizontal, 16)
            .background(configuration.isPressed ? LooreColor.accentHover : LooreColor.accent,
                        in: RoundedRectangle(cornerRadius: LooreRadius.small))
            .opacity(dimmed ? 0.5 : 1)
    }
}
