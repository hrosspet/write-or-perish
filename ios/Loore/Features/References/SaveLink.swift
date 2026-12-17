import SwiftUI
import UniformTypeIdentifiers

// Save a link (web `SaveLinkField.js`): the field in the sheet the "+" of
// References opens (Peter, 2026-12-11: "There should be a plus instead, which
// would pop up a modal with the input field and save button that is now at the
// top of the page"). The server opens the page, takes its title, author, date
// and readable text, and keeps it as a reference (`POST /api/external/save-link`).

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

    /// With the account's External references switch off (web
    /// `REFERENCES_OFF_*`, the first-visit stories, 2026-12-14): what is saved
    /// is kept, and nothing else said that Loore leaves it out of its searches.
    /// "Account" opens the switch.
    static let referencesOffBefore = "External references are off. What you save here is kept, and Loore "
        + "searches and quotes it only after you turn them on in "
    static let referencesOffLink = "Account"
    static let referencesOffAfter = "."

    /// Only where the switch exists (`external_content_available`) and is off
    /// (web `referencesOff`).
    static func referencesOff(_ user: CurrentUser?) -> Bool {
        guard let user else { return false }
        return user.externalContentAvailable && !user.externalContentEnabled
    }
    static let pasteTheText = "Paste the text"

    /// A refusal that arrived after the sheet was closed, as a toast on
    /// References (web `linkNotSavedMessage`).
    static func notSaved(_ reason: String) -> String { "Could not save the link. \(reason)" }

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

/// What one press of Save in the "Save a reference" sheet came to: the link's
/// Save, or the PDF's "Save as a reference" (`PdfReferenceModel`).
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
    /// A PDF someone else wrote, saved as a new reference (only its beginning
    /// when it was longer than a reference holds).
    case pdfSaved(id: Int?, truncated: Bool)
    /// The same PDF was saved before.
    case pdfAlreadySaved(id: Int?)
    /// The PDF was not saved; the words stay under its part of the sheet.
    case pdfRefused(String)

    /// The toast it shows (a refusal shows none) and for how long. It shows once
    /// the sheet has closed: a toast drawn under the sheet would not be seen.
    var toast: (text: String, seconds: Double)? {
        switch self {
        case .saved: return (SaveLinkCopy.saved, 3)
        case .savedWithoutText(_, let tweet): return (SaveLinkCopy.savedWithoutText(tweet: tweet), 6)
        case .alreadySaved, .pdfAlreadySaved: return (SaveLinkCopy.alreadySaved, 3)
        case .textFilledIn: return (SaveLinkCopy.textFilledIn, 3)
        case .stillWithoutText(_, _, let tweet): return (SaveLinkCopy.stillWithoutText(tweet: tweet), 6)
        case .pdfSaved(_, let truncated):
            return truncated ? (PdfReferenceCopy.truncatedSaved, 6) : (SaveLinkCopy.saved, 3)
        case .refused, .pdfRefused: return nil
        }
    }

    /// Nothing was saved: the sheet stays open with the reason.
    var isRefusal: Bool {
        switch self {
        case .refused, .pdfRefused: return true
        default: return false
        }
    }

    /// A refusal that arrived after the sheet was closed, as the toast that
    /// says it on References (the web's words, 6 s).
    var lateRefusalToast: String? {
        switch self {
        case .refused(let reason): return SaveLinkCopy.notSaved(reason)
        case .pdfRefused(let reason): return PdfReferenceCopy.notSaved(reason)
        default: return nil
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

    /// What the list does once the sheet has closed. A new reference goes on
    /// top of `items` and is brought into view (the list may be scrolled
    /// down); a reference saved before takes the answer's copy and is
    /// scrolled to when listed, else opened. A refusal changes nothing.
    func apply(to items: inout [ExternalItem]) -> SaveLinkFollowUp {
        switch self {
        case .saved(let item), .savedWithoutText(let item, _):
            guard let item else { return .reload(reveal: nil) }
            items.removeAll { $0.id == item.id }
            items.insert(item, at: 0)
            return .reveal(item.id)
        case .pdfSaved(let id, _):
            // The answer holds no card: the first page again, the new one on top.
            return .reload(reveal: id)
        case .alreadySaved, .textFilledIn, .stillWithoutText:
            guard let before = savedBefore, let id = before.id else { return .none }
            guard let index = items.firstIndex(where: { $0.id == id }) else { return .open(id) }
            if let item = before.item { items[index] = item }
            return .scrollTo(id)
        case .pdfAlreadySaved(let id):
            guard let id else { return .none }
            return items.contains(where: { $0.id == id }) ? .scrollTo(id) : .open(id)
        case .refused, .pdfRefused:
            return .none
        }
    }
}

/// The References list's step after a save (`SaveLinkOutcome.apply(to:)`).
enum SaveLinkFollowUp: Equatable {
    case none
    /// The answer had no card: fetch the first page again, then bring this
    /// one into view.
    case reload(reveal: Int?)
    /// A new card on top: scrolled only as far as it takes to show it.
    case reveal(Int)
    /// A listed card saved before: centred, as before the sheet.
    case scrollTo(Int)
    /// Saved before and not in the loaded pages: its page opens.
    case open(Int)
}

/// Where the "Save a reference" sheet opens. The "+" opens it at the field with
/// "Add from other sources" collapsed; a person who arrives to use a part of
/// that disclosure (a link to `/references#x-bookmarks`, Account's "References
/// page", the empty screen's links) gets it expanded at that part (Peter,
/// 2026-12-16).
enum SaveSheetTarget: String, Equatable, Sendable {
    /// The field, with the disclosure expanded (the empty screen's "Save a link or a PDF").
    case link
    /// The disclosure's row (`#sources`; the empty screen's "add references from other sources").
    case sources
    /// The PDF part, first inside the disclosure (`#pdf`).
    case pdf
    /// `#x-bookmarks`, also X's connect return (`?x_connect=…`, `AppRoute`).
    case xBookmarks = "x-bookmarks"
    /// `#clipper`: the share sheet's card on the iPhone, else the clipper's.
    case clipper

    /// References' web hash; nil for none or one the sheet has no part for.
    static func forAnchor(_ anchor: String?) -> SaveSheetTarget? {
        guard let anchor, anchor != SaveSheetTarget.link.rawValue else { return nil }
        return SaveSheetTarget(rawValue: anchor)
    }

    /// The part's scroll id in the sheet; nil for the field, at the top.
    var scrollID: String? { self == .link ? nil : rawValue }
}

/// The field's state: the link, whether a save is under way, a refusal, and
/// the sheet that holds the field.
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
    /// The References "+" sheet is wanted (the `.sheet` binding).
    var sheetOpen = false
    /// The sheet is on screen: from the "+" until it has finished closing.
    private(set) var sheetShown = false
    /// What the sheet's save came to, for the list once the sheet has closed.
    private(set) var pendingOutcome: SaveLinkOutcome?
    /// "Add from other sources" in the sheet is expanded.
    private(set) var sourcesExpanded = false
    /// The sheet's height: medium from the "+"; full when it opens at a part of
    /// "Add from other sources" or the disclosure is expanded, where the cards fit.
    var detent: PresentationDetent = .medium
    /// The part the sheet brings into view once it is shown (taken once).
    private(set) var target: SaveSheetTarget?

    init(link: String = "") { self.link = link }

    /// The "+": the sheet with the field, "Add from other sources" collapsed,
    /// every time. A link typed earlier and not saved is still in it, and so is
    /// a refusal of it.
    func openSheet() {
        pendingOutcome = nil
        sourcesExpanded = false
        target = nil
        detent = .medium
        sheetOpen = true
        sheetShown = true
    }

    /// The sheet with "Add from other sources" expanded, showing `target`.
    func openSheet(at target: SaveSheetTarget) {
        openSheet()
        sourcesExpanded = true
        self.target = target
        detent = .large
    }

    /// The part to bring into view, once.
    func takeTarget() -> SaveSheetTarget? {
        defer { target = nil }
        return target
    }

    /// The disclosure's row. Expanding it also lifts the sheet to full height.
    func toggleSources() {
        sourcesExpanded.toggle()
        if sourcesExpanded { detent = .large }
    }

    /// Save in the sheet: a saved link (new or saved before) closes the sheet
    /// and waits in `pendingOutcome` until it has closed; a refusal keeps the
    /// sheet open with its sentence under the field. Returns the outcome only
    /// when the sheet had already been swiped away before Loore answered: the
    /// screen shows it at once, a refusal too ("Could not save the link. …").
    @discardableResult
    func saveFromSheet(api: APIClient) async -> SaveLinkOutcome? {
        guard let outcome = await save(api: api) else { return nil }
        return sheetAnswered(outcome)
    }

    /// A save in the sheet answered (the link's, or the PDF's). A save closes
    /// the sheet and waits in `pendingOutcome`; a refusal keeps it open. The
    /// outcome comes back only when the sheet was closed before the answer.
    func sheetAnswered(_ outcome: SaveLinkOutcome) -> SaveLinkOutcome? {
        if outcome.isRefusal { return sheetShown ? nil : outcome }
        pendingOutcome = outcome
        sheetOpen = false
        return sheetShown ? nil : takeOutcome()
    }

    /// The sheet has finished closing (`.sheet`'s `onDismiss`): the outcome to
    /// show, once; nil when it closed without a save, or before Loore answered.
    func sheetDismissed() -> SaveLinkOutcome? {
        sheetShown = false
        return takeOutcome()
    }

    private func takeOutcome() -> SaveLinkOutcome? {
        defer { pendingOutcome = nil }
        return pendingOutcome
    }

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
            // At accessibility text sizes Paste and Save go under the field,
            // which would otherwise be squeezed to a few letters.
            AdaptiveStack(spacing: 8, verticalSpacing: 8) {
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
                HStack(spacing: 8) {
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

/// The sheet of the References "+" (web `SaveReferenceModal`): "Save a
/// reference", the link field with Paste and Save, the refusal under it, the X
/// bookmarks note; under a hairline the disclosure "Add from other sources"
/// (Peter, 2026-12-16: "Pls move this menu into the dialog that opens after
/// clicking the plus icon. The dialog should open with the menu collapsed. The
/// choose a pdf should be part of the collapsed menu"): a PDF someone else
/// wrote (`PdfReferencePart`), then the Community Archive, X Bookmarks and
/// share-sheet cards (`ReferenceSourcesSection`). The title bar stays at the
/// top while the rest scrolls, so × is always in reach.
struct SaveReferenceSheet: View {
    @Bindable var model: SaveLinkModel
    var xConnected: Bool
    let onSave: () -> Void
    /// The PDF part; none in a sheet drawn without it (tests).
    var pdf: PdfReferenceModel?
    var onSavePdf: () -> Void = {}
    /// "Import page" in the PDF part and the Community Archive card.
    var onOpenImport: () -> Void = {}
    /// The account's External references switch is off (`SaveLinkCopy.referencesOff`).
    var referencesOff = false
    var onOpenAccount: () -> Void = {}
    /// The cards' state, owned by the References screen; none in a sheet drawn
    /// without them (tests).
    var sources: ReferenceSourcesModel?
    @Environment(AppState.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AccessibilityFocusState private var sourcesRowFocused: Bool
    /// Which picker the one file importer last opened for: the bookmarks JSON
    /// or a PDF (two importers in one sheet may not both work).
    @State private var pickingBookmarks = false

    static let title = "Save a reference"
    static let sourcesTitle = "Add from other sources"

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            SheetTitleBar(title: Self.title) { model.sheetOpen = false }
                .padding([.horizontal, .top], LooreSpacing.lg)
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 28) {
                        VStack(alignment: .leading, spacing: 10) {
                            SaveLinkField(model: model, xConnected: xConnected, onSave: onSave)
                            // Once, under the link field: it holds for the PDF part too.
                            if referencesOff { referencesOffLine }
                        }
                        if pdf != nil || sources != nil { otherSources }
                    }
                    .padding([.horizontal, .bottom], LooreSpacing.lg)
                }
                .scrollDismissesKeyboard(.interactively)
                .task { await bringTargetIntoView(proxy) }
            }
        }
        .background(LooreColor.bgCard.ignoresSafeArea())
        .presentationDetents([.medium, .large], selection: $model.detent)
        .presentationDragIndicator(.visible)
        .fileImporter(isPresented: picking,
                      allowedContentTypes: sources?.pickingJSON == true ? [.json] : [.pdf]) { result in
            guard case .success(let url) = result else { return }
            if pickingBookmarks {
                sources?.importBookmarks(url, app: app)
            } else if let pdf {
                Task { await pdf.picked(.success(url), api: app.api) }
            }
        }
        .onChange(of: sources?.pickingJSON == true) { _, json in if json { pickingBookmarks = true } }
        .onChange(of: pdf?.choosing == true) { _, choosing in if choosing { pickingBookmarks = false } }
        // A new clipper token's dialog over the sheet; the sheet cannot be
        // swiped away under it. If the sheet closes anyway (a link save that
        // answered), References shows the dialog again.
        .looreDialog(isPresented: Binding(get: { sources?.newToken != nil }, set: { _ in }),
                     dismissOnBackdropTap: false) {
            if let token = sources?.newToken {
                NewTokenDialog(token: token) { sources?.closeNewToken() }
            }
        }
        .interactiveDismissDisabled(sources?.newToken != nil)
    }

    /// The PDF part's picker or the bookmarks JSON's.
    private var picking: Binding<Bool> {
        Binding(get: { pdf?.choosing == true || sources?.pickingJSON == true },
                set: { shown in
                    guard !shown else { return }
                    if let pdf { pdf.choosing = false }
                    if let sources { sources.pickingJSON = false }
                })
    }

    /// A rule, the disclosure's row, and, expanded, the PDF part and the cards.
    private var otherSources: some View {
        VStack(alignment: .leading, spacing: 16) {
            Rectangle().fill(LooreColor.border).frame(height: 1).accessibilityHidden(true)
            sourcesRow
                .id(SaveSheetTarget.sources.rawValue)
            if model.sourcesExpanded {
                if let pdf {
                    PdfReferencePart(model: pdf, onSave: onSavePdf, onOpenImport: onOpenImport)
                        .padding(.bottom, 8)
                        .id(SaveSheetTarget.pdf.rawValue)
                }
                if let sources {
                    ReferenceSourcesSection(model: sources, onOpenImport: onOpenImport)
                }
            }
        }
    }

    /// The look of the row the References screen had.
    private var sourcesRow: some View {
        let open = model.sourcesExpanded
        return Button {
            withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.2)) { model.toggleSources() }
        } label: {
            HStack(spacing: 8) {
                Text(Self.sourcesTitle)
                    .font(LooreFont.sans(15.2, .regular))
                    .foregroundStyle(LooreColor.textSecondary)
                Image(systemName: "chevron.right")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(LooreColor.textMuted)
                    .rotationEffect(.degrees(open ? 90 : 0))
                    .accessibilityHidden(true)
            }
            .padding(.vertical, 6)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityValue(open ? "Expanded" : "Collapsed")
        .accessibilityIdentifier("references.sources")
        .accessibilityFocused($sourcesRowFocused)
    }

    /// Opened at a part of the disclosure: that part is scrolled to the top
    /// once the sheet is up and the cards have taken their place; at the row,
    /// VoiceOver moves there too.
    private func bringTargetIntoView(_ proxy: ScrollViewProxy) async {
        guard let target = model.takeTarget(), let id = target.scrollID else { return }
        try? await Task.sleep(nanoseconds: 500_000_000)
        guard !Task.isCancelled else { return }
        withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(id, anchor: .top) }
        if target == .sources { sourcesRowFocused = true }
    }

    private var referencesOffLine: some View {
        (Text(SaveLinkCopy.referencesOffBefore)
         + Text("[\(SaveLinkCopy.referencesOffLink)](loore-app://account)").foregroundColor(LooreColor.accent)
         + Text(SaveLinkCopy.referencesOffAfter))
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { _ in
                onOpenAccount()
                return .handled
            })
            .accessibilityIdentifier("saveLink.referencesOff")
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
