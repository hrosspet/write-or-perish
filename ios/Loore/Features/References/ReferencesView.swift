import SwiftUI

/// The item helpers of `utils/references.js`, over the app's model.
extension ExternalItem {
    var sourceLabel: String { ReferenceUtils.sourceLabel(source: source, url: url) }
    var authorLabel: String? { ReferenceUtils.authorLabel(source: source, handle: authorHandle, name: authorName) }
    var youtubeVideo: ReferenceUtils.YouTubeVideo? { ReferenceUtils.youtubeVideo(source: source, url: url) }
    var bodyWithoutTitle: String { ReferenceUtils.bodyWithoutTitle(title: title, content: content ?? "") }
    var isTweet: Bool { ReferenceUtils.tweetSources.contains(source) }
    var kind: ReferenceUtils.Kind { ReferenceUtils.kind(source: source, url: url) }
    var sourceLine: String { ReferenceUtils.sourceLine(source: source, url: url) }
    var sourceLinkLabel: String { ReferenceUtils.sourceLinkLabel(source: source, url: url) }

    /// `asCardNode`: the Log card shape (title as thread name, posted or fetched date, no replies).
    var cardData: BubbleData {
        BubbleData(id: id, preview: preview, threadName: title, username: authorHandle ?? "",
                   createdAt: postedAt ?? fetchedAt, childCount: 0)
    }
}

/// The saved references, newest saved first (web `ReferencesPage`, map E §4.1).
/// Save a link is in the sheet of the "+" right of the search (Peter,
/// 2026-12-11), the Log's "+" in the same place; "Add from other sources" is a
/// disclosure in that sheet, and what a reference is opens from the "?" beside
/// the title (Peter, 2026-12-16). The header names the Log and References side
/// by side (`RecordsHeader`).
struct ReferencesView: View {
    /// The web hash (`sources`, `x-bookmarks`, `clipper`, `pdf`): opens the "+"
    /// sheet with "Add from other sources" expanded at that part, once per
    /// arrival (not again on coming back to the screen).
    var anchor: String? = nil
    /// The Log tab's page (`RecordsTabRoot`), switched to from the Log's header:
    /// no navigation bar, as the Log, and "Log" switches back in place. Pushed
    /// (from More or a link) it keeps its bar and Back.
    var inLogTab = false
    @Environment(AppState.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var items: [ExternalItem] = []
    /// "Add from other sources" (shown in the sheet): its fetches, syncs and
    /// lines belong to this screen and go on when the sheet closes.
    @State private var sources = ReferenceSourcesModel()
    /// The anchor has opened the sheet.
    @State private var anchorUsed = false
    /// The "?" beside the title: what a reference is.
    @State private var infoShown = false
    @State private var loading = true
    @State private var loadingMore = false
    @State private var error: String?
    @State private var hasMore = false
    @State private var page = 1
    @State private var deleteTarget: ExternalItem?
    @State private var searching = false
    @State private var saveLink = SaveLinkModel()
    /// The sheet's second part: a PDF someone else wrote.
    @State private var pdf = PdfReferenceModel()
    /// The sheet's "Import page" link: the page opens once the sheet has closed.
    @State private var importAfterSheet = false
    /// "Account" in the sheet's references-off line: the switch, after the sheet closes.
    @State private var accountAfterSheet = false
    @State private var xConnected = false
    /// A card to scroll to after a save: a new one just far enough to show it,
    /// one saved before (listed) to the centre.
    @State private var scrollTarget: ScrollRequest?

    private struct ScrollRequest: Equatable {
        var id: Int
        var centred: Bool
    }

    var body: some View {
        ScrollViewReader { proxy in
            list
                .onChange(of: scrollTarget) { _, target in
                    guard let target else { return }
                    withAnimation(reduceMotion ? nil : .default) {
                        proxy.scrollTo(target.id, anchor: target.centred ? .center : nil)
                    }
                    scrollTarget = nil
                }
                .task {
                    if loading { await fetch(1) }
                }
                .task { await openAtAnchor() }
        }
    }

    private var list: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header.padding(.bottom, 24)
                if !loading && error == nil && items.isEmpty {
                    emptyNote
                }
                if loading {
                    LoadingLine(text: "Loading references...")
                } else if let error {
                    Text(error).font(LooreFont.body).foregroundStyle(LooreColor.accent)
                } else if !items.isEmpty {
                    LazyVStack(alignment: .leading, spacing: 16) {
                        ForEach(items) { item in
                            BubbleView(data: item.cardData, actions: actions(item),
                                       tag: item.readAt != nil ? "Read · \(item.sourceLabel)" : item.sourceLabel,
                                       footerOverride: AnyView(ReferenceFooter(item: item))) {
                                app.open(.reference(id: item.id))
                            }
                            .onAppear { if item.id == items.last?.id { loadMoreIfNeeded() } }
                            .accessibilityElement(children: .contain)
                            .accessibilityIdentifier("reference.card.\(item.id)")
                            .id(item.id)
                        }
                        if loadingMore {
                            Text("Loading more...").frame(maxWidth: .infinity).padding(20)
                                .font(LooreFont.body).foregroundStyle(LooreColor.textMuted)
                        } else if hasMore {
                            Button("Load more...") { Task { await fetch(page + 1) } }
                                .buttonStyle(.plain)
                                .font(LooreFont.body).foregroundStyle(LooreColor.textMuted)
                                .frame(maxWidth: .infinity).padding(20)
                        }
                    }
                }
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.top, 24)
            .padding(.bottom, 48)
            .looreReadableWidth(720)
        }
        .scrollDismissesKeyboard(.interactively)
        .loorePageBackground()
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(inLogTab ? .hidden : .automatic, for: .navigationBar)
        .refreshable { await fetch(1) }
        .task { await fetchXStatus() }
        .onChange(of: app.signals.referencesChanged) { _, _ in Task { await fetch(1) } }
        // Disconnect X on Account may have ended the bookmarks connection (#815).
        .onChange(of: app.signals.xBookmarksChanged) { _, _ in Task { await sources.refresh(app) } }
        // A result that comes while the cards are not on screen is also a toast.
        .onChange(of: saveLink.sheetShown && saveLink.sourcesExpanded, initial: true) { _, shown in
            sources.cardsShown = shown
        }
        .looreDialog(isPresented: Binding(get: { deleteTarget != nil }, set: { if !$0 { deleteTarget = nil } })) {
            DeleteConfirmDialog(mode: .reference, onConfirm: { _ in confirmDelete() }, onCancel: { deleteTarget = nil })
        }
        // A new clipper token whose sheet closed under its dialog (the sheet
        // shows it while open): shown here until "Done, I've saved it".
        .looreDialog(isPresented: Binding(get: { sources.newToken != nil && !saveLink.sheetShown }, set: { _ in }),
                     dismissOnBackdropTap: false) {
            if let token = sources.newToken {
                NewTokenDialog(token: token) { sources.closeNewToken() }
            }
        }
        .sheet(isPresented: $searching) {
            SearchView(scope: .external)
        }
        .sheet(isPresented: $saveLink.sheetOpen, onDismiss: {
            sources.sheetClosed()
            if let outcome = saveLink.sheetDismissed() { showSaveOutcome(outcome) }
            if importAfterSheet {
                importAfterSheet = false
                app.open(.importData)
            }
            if accountAfterSheet {
                accountAfterSheet = false
                app.open(.account(anchor: "references"))
            }
        }) {
            SaveReferenceSheet(model: saveLink, xConnected: xConnected, onSave: {
                Task {
                    // Swiped away before Loore answered: shown when it does.
                    if let outcome = await saveLink.saveFromSheet(api: app.api) { showSaveOutcome(outcome) }
                }
            }, pdf: pdf, onSavePdf: {
                Task {
                    guard let answer = await pdf.save(api: app.api) else { return }
                    if let outcome = saveLink.sheetAnswered(answer) { showSaveOutcome(outcome) }
                }
            }, onOpenImport: {
                importAfterSheet = true
                saveLink.sheetOpen = false
            }, referencesOff: SaveLinkCopy.referencesOff(app.user), onOpenAccount: {
                accountAfterSheet = true
                saveLink.sheetOpen = false
            }, sources: sources)
        }
    }

    /// A link that names a part of "Add from other sources" (Account's
    /// "References page", an X notice, X's connect return, `#pdf`) opens the
    /// sheet there, once per arrival.
    private func openAtAnchor() async {
        guard !anchorUsed, let target = SaveSheetTarget.forAnchor(anchor) else { return }
        // After the push: a sheet asked for during it may not show.
        try? await Task.sleep(nanoseconds: 450_000_000)
        guard !Task.isCancelled, !anchorUsed, !saveLink.sheetShown else { return }
        anchorUsed = true
        saveLink.openSheet(at: target)
    }

    /// "Log" and "References" side by side, then search and "+" (Save a
    /// reference, in the accent colour), where the Log has them; the "?" beside
    /// "References" (here only, not on the Log).
    private var header: some View {
        RecordsHeader(current: .references,
                      onSwitch: { app.router.switchRecords(to: $0, inLogTab: inLogTab) },
                      onSearch: { searching = true },
                      onAdd: { saveLink.openSheet() },
                      addIdentifier: "references.add",
                      titleInfo: Self.titleInfo(isPresented: $infoShown))
    }

    static let infoLabel = "What is a reference?"

    /// The "?" of the header and its popover (`ReferencesInfoText`).
    static func titleInfo(isPresented: Binding<Bool>) -> RecordsHeader.TitleInfo {
        RecordsHeader.TitleInfo(label: infoLabel, identifier: "references.info", isPresented: isPresented,
                                content: AnyView(ReferencesInfoText()))
    }

    /// No references yet: where adding one starts. Both links open the "+"
    /// sheet with "Add from other sources" expanded (the screen showed the
    /// sources open on an empty list; the PDF is inside the disclosure): the
    /// first at the field, the second at the disclosure's row.
    private var emptyNote: some View {
        (Text(Self.emptyNoteLead)
         + Text("[\(Self.emptyNoteLink)](loore-app://save-reference)").foregroundColor(LooreColor.accent)
         + Text(Self.emptyNoteMiddle)
         + Text("[\(Self.emptyNoteSourcesLink)](loore-app://reference-sources)").foregroundColor(LooreColor.accent)
         + Text(Self.emptyNoteTail)
         + Text(Self.clipperSentence(storeUrl: app.user?.clipperWebStoreUrl)))
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { url in
                saveLink.openSheet(at: Self.emptyNoteTarget(url))
                return .handled
            })
            .accessibilityIdentifier("references.empty")
    }

    static let emptyNoteLead = "Nothing saved yet. "
    static let emptyNoteLink = "Save a link or a PDF"
    static let emptyNoteMiddle = ", or "
    static let emptyNoteSourcesLink = "add references from other sources"
    static let emptyNoteTail = "."
    /// Shown only while the clipper is in the Chrome Web Store (`clipper_web_store_url` not empty), as on the web;
    /// plain text here, since a phone cannot install it.
    static let clipperLine = "On a computer, the Loore Clipper for Chrome saves the page you are reading with one key press."
    static func clipperSentence(storeUrl: String?) -> String {
        (storeUrl ?? "").isEmpty ? "" : " " + clipperLine
    }
    static var emptyNoteText: String {
        emptyNoteLead + emptyNoteLink + emptyNoteMiddle + emptyNoteSourcesLink + emptyNoteTail
    }

    /// Where each of the empty note's links opens the sheet.
    static func emptyNoteTarget(_ url: URL) -> SaveSheetTarget {
        url.host == "reference-sources" ? .sources : .link
    }

    /// The intro the screen had above the list, word for word.
    static let introLead = "A reference is something written by someone else that you save here, such as a web page, a tweet or a PDF. You can read and search it next to your own writing (the search icon above), and it stays out of your profile. For your own writing, use the "
    static let introLink = "Import page"
    static let introTail = "."

    private func actions(_ item: ExternalItem) -> [BubbleAction] {
        var list: [BubbleAction] = []
        if let link = item.url, let url = URL(string: link) {
            list.append(BubbleAction(label: "Open source") { app.open(.external(url)) })
        }
        list.append(BubbleAction(label: "Delete", destructive: true) { deleteTarget = item })
        return list
    }

    /// The sheet has closed after a save: its toast ("Saved", "Already in your
    /// references", …) on this screen, where it can be seen, and the list's step:
    /// a new reference on top, one saved before scrolled to or opened.
    private func showSaveOutcome(_ outcome: SaveLinkOutcome) {
        if let refusal = outcome.lateRefusalToast {
            // The sheet was closed before Loore answered: its line under the
            // field is not on screen.
            app.toasts.show(refusal, duration: 6)
            return
        }
        if let toast = outcome.toast { app.toasts.show(toast.text, duration: toast.seconds) }
        switch outcome.apply(to: &items) {
        case .none: break
        case .reload(let reveal):
            Task {
                await fetch(1)
                if let reveal, items.contains(where: { $0.id == reveal }) {
                    scrollTarget = ScrollRequest(id: reveal, centred: false)
                }
            }
        case .reveal(let id): scrollTarget = ScrollRequest(id: id, centred: false)
        case .scrollTo(let id): scrollTarget = ScrollRequest(id: id, centred: true)
        case .open(let id): app.open(.reference(id: id))
        }
    }

    /// The note on X bookmarks shows for an account with X connected.
    private func fetchXStatus() async {
        let status: TwitterSyncStatus? = try? await app.api.get(APIPath.twitterStatus)
        xConnected = (status?.connected ?? false) && !(status?.revoked ?? false)
    }

    private func loadMoreIfNeeded() {
        guard hasMore, !loading, !loadingMore else { return }
        Task { await fetch(page + 1) }
    }

    /// `GET /api/external/items?sort=saved&page=N&per_page=20`.
    private func fetch(_ pageNumber: Int) async {
        let first = pageNumber == 1
        if first { if items.isEmpty { loading = true } } else { loadingMore = true }
        defer { loading = false; loadingMore = false }
        do {
            let answer: ExternalItemsPage = try await app.api.get(APIPath.externalItems, query: [
                URLQueryItem(name: "sort", value: "saved"),
                URLQueryItem(name: "page", value: String(pageNumber)),
                URLQueryItem(name: "per_page", value: "20"),
            ])
            items = first ? answer.items : items + answer.items
            hasMore = answer.hasMore
            page = pageNumber
            error = nil
        } catch {
            self.error = "Error loading references."
        }
    }

    private func confirmDelete() {
        guard let target = deleteTarget else { return }
        Task {
            defer { deleteTarget = nil }
            do {
                let _: DeleteReferenceAnswer = try await app.api.delete(APIPath.externalItem(target.id))
                app.toasts.show("Reference deleted", duration: 3)
                items.removeAll { $0.id == target.id }
            } catch {
                app.toasts.show((error as? APIError)?.userMessage(fallback: "Error deleting reference.")
                                ?? "Error deleting reference.", duration: 4)
            }
        }
    }
}

/// What a reference is, and where the person's own writing goes: the intro
/// References had above its list (web `ReferencesPage`'s intro; the app names
/// the search icon, not a shortcut), now in the popover of the "?" beside the
/// title (Peter, 2026-12-16: "move this text into a popup displayed by clicking
/// on the References title … Do it as it's done usually"). "Import page"
/// closes the popover, then opens the page.
struct ReferencesInfoText: View {
    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var openImport = false

    var body: some View {
        ScrollView {
            (Text(ReferencesView.introLead)
             + Text("[\(ReferencesView.introLink)](loore-app://import)").foregroundColor(LooreColor.accent)
             + Text(ReferencesView.introTail))
                .font(LooreFont.sans(15.2, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)
                .environment(\.openURL, OpenURLAction { _ in
                    openImport = true
                    dismiss()
                    return .handled
                })
                .padding(16)
                .accessibilityIdentifier("references.intro")
        }
        .frame(width: 300)
        .frame(maxHeight: 420)
        .onDisappear {
            if openImport { app.open(.importData) }
        }
    }
}

/// `{author} · {yyyy/mm/dd HH:MM} · {host}` (web `ReferenceFooter`); the author
/// opens the account on X for tweets, the host opens the original.
struct ReferenceFooter: View {
    let item: ExternalItem
    @Environment(AppState.self) private var app

    var body: some View {
        HStack(spacing: 6) {
            if let author = item.authorLabel, !author.isEmpty {
                if item.isTweet, let handle = item.authorHandle, let url = URL(string: "https://x.com/\(handle)") {
                    Button(author) { app.open(.external(url)) }
                        .buttonStyle(.plain)
                        .lineLimit(1)
                } else {
                    Text(author).lineLimit(1)
                }
                dot
            }
            Text(LooreDateFormat.dateTime(item.postedAt ?? item.fetchedAt)).lineLimit(1).fixedSize()
            if let link = item.url {
                dot
                Button(Self.host(link) ?? "source") {
                    if let url = URL(string: link) { app.open(.external(url)) }
                }
                .buttonStyle(.plain)
                .lineLimit(1)
            }
        }
        .font(LooreFont.meta)
        .foregroundStyle(LooreColor.textMuted)
        .padding(.top, 12)
    }

    private var dot: some View {
        Text("·").foregroundStyle(LooreColor.border).accessibilityHidden(true)
    }

    /// `new URL(url).hostname` without a leading `www.`.
    static func host(_ link: String) -> String? { ReferenceUtils.host(link) }
}
