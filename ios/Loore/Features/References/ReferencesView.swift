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

/// The saved references, newest saved first (web `ReferencesPage`, map E §4.1):
/// the intro, "Add from other sources" and the list. Save a link is in the sheet
/// of the "+" right of the search (Peter, 2026-12-11), the Log's "+" in the same place.
struct ReferencesView: View {
    /// The web hash (`sources`, `x-bookmarks`, `clipper`): opens "Add from
    /// other sources" and scrolls to that part once the list has loaded.
    var anchor: String? = nil
    @Environment(AppState.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var items: [ExternalItem] = []
    /// "Add from other sources": nil until the first load, then open when the
    /// list is empty or a link named a part of it; after that only taps change it,
    /// so a first save does not close it.
    @State private var sourcesOpen: Bool?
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
                    guard sourcesOpen == nil else { return }
                    sourcesOpen = items.isEmpty || anchor != nil
                    guard let anchor else { return }
                    // The section's cards take their place first (as Import's anchor did).
                    try? await Task.sleep(nanoseconds: 500_000_000)
                    withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(anchor, anchor: .top) }
                }
        }
    }

    private var list: some View {
        ScrollView {
            // The top part is not lazy: the sources section keeps polling while it
            // is scrolled out of view (a lazy stack would make it disappear).
            VStack(alignment: .leading, spacing: 16) {
                header.padding(.bottom, 24)
                intro
                if !loading && error == nil && items.isEmpty {
                    emptyNote
                }
                sources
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
        .refreshable { await fetch(1) }
        .task { await fetchXStatus() }
        .onChange(of: app.signals.referencesChanged) { _, _ in Task { await fetch(1) } }
        .looreDialog(isPresented: Binding(get: { deleteTarget != nil }, set: { if !$0 { deleteTarget = nil } })) {
            DeleteConfirmDialog(mode: .reference, onConfirm: { _ in confirmDelete() }, onCancel: { deleteTarget = nil })
        }
        .sheet(isPresented: $searching) {
            SearchView(scope: .external)
        }
        .sheet(isPresented: $saveLink.sheetOpen, onDismiss: {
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
            })
        }
    }

    /// H2 "References" with a rule the title's width, then search and "+" (Save
    /// a reference, in the accent colour), where the Log has them. When the
    /// row is wider than the page (the largest text sizes on a 375 pt phone),
    /// the icons go under the title, at the right, instead of pushing the page
    /// past its margins.
    private var header: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .center) {
                headerTitle
                Spacer()
                headerIcons
            }
            VStack(alignment: .leading, spacing: 8) {
                headerTitle
                HStack {
                    Spacer()
                    headerIcons
                }
            }
        }
    }

    private var headerTitle: some View {
        VStack(alignment: .leading, spacing: 12.8) {
            Text("References")
                .font(LooreFont.pageTitle)
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Rectangle().fill(LooreColor.accent.opacity(0.5)).frame(height: 1)
        }
        .fixedSize()
    }

    private var headerIcons: some View {
        HStack(spacing: 0) {
            PageHeaderIconButton(systemName: "magnifyingglass", label: "Search your references") { searching = true }
                .keyboardShortcut("k", modifiers: .command)
            PageHeaderIconButton(systemName: "plus", label: SaveReferenceSheet.title, color: LooreColor.accent) {
                saveLink.openSheet()
            }
            .accessibilityIdentifier("references.add")
        }
        .padding(-8)
    }

    /// No references yet: where adding one starts, since the field is no
    /// longer on the page.
    /// As on the web: "Save a link or a PDF" opens the "+" sheet.
    private var emptyNote: some View {
        (Text(Self.emptyNoteLead)
         + Text("[\(Self.emptyNoteLink)](loore-app://save-reference)").foregroundColor(LooreColor.accent)
         + Text(Self.emptyNoteTail))
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { _ in
                saveLink.openSheet()
                return .handled
            })
            .accessibilityIdentifier("references.empty")
    }

    static let emptyNoteLead = "Nothing saved yet. "
    static let emptyNoteLink = "Save a link or a PDF"
    static let emptyNoteTail = ", or add references from the sources below."
    static var emptyNoteText: String { emptyNoteLead + emptyNoteLink + emptyNoteTail }

    /// What a reference is, and where the person's own writing goes (web
    /// `ReferencesPage`'s intro; the app names the search icon, not a shortcut).
    private var intro: some View {
        (Text("A reference is something written by someone else that you save here, such as a web page, a tweet or a PDF. You can read and search it next to your own writing (the search icon above), and it stays out of your profile. For your own writing, use the ")
         + Text("[Import page](loore-app://import)").foregroundColor(LooreColor.accent)
         + Text("."))
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { _ in
                app.open(.importData)
                return .handled
            })
            .accessibilityIdentifier("references.intro")
    }

    /// "Add from other sources": a row that opens the Community Archive, X
    /// bookmarks and clipper cards (`ReferenceSourcesSection`).
    private var sources: some View {
        let open = sourcesOpen ?? false
        return VStack(alignment: .leading, spacing: 16) {
            Button {
                withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.2)) { sourcesOpen = !open }
            } label: {
                HStack(spacing: 8) {
                    Text("Add from other sources")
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
            if open {
                ReferenceSourcesSection()
            }
        }
        .id("sources")
    }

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
