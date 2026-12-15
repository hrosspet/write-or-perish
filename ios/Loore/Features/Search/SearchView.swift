import SwiftUI

/// Search results (map E §3): nodes, and for semantic search also saved references.
struct SearchResult: Decodable, Identifiable, Sendable {
    var kind: String?
    var rawId: Int
    var preview: String?
    var snippet: String?
    var nodeType: String?
    var createdAt: Date?
    var username: String?
    var childCount: Int
    var score: Double?
    var source: String?
    var authorHandle: String?
    var title: String?
    var externalURL: String?

    var id: String { "\(kind ?? "node")-\(rawId)" }
    var isReference: Bool { kind == "external" }

    enum CodingKeys: String, CodingKey {
        case kind, preview, snippet, username, score, source, title
        case rawId = "id"
        case nodeType = "node_type"
        case createdAt = "created_at"
        case childCount = "child_count"
        case authorHandle = "author_handle"
        case externalURL = "external_url"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        rawId = try c.decode(Int.self, forKey: .rawId)
        kind = c.tolerant(.kind)
        preview = c.tolerant(.preview)
        snippet = c.tolerant(.snippet)
        nodeType = c.tolerant(.nodeType)
        createdAt = c.tolerant(.createdAt)
        username = c.tolerant(.username)
        childCount = c.tolerant(.childCount, default: 0)
        score = c.tolerant(.score)
        source = c.tolerant(.source)
        authorHandle = c.tolerant(.authorHandle)
        title = c.tolerant(.title)
        externalURL = c.tolerant(.externalURL)
    }

    /// `utils/references.js` labels (the web has no URL here, so never "Video").
    var sourceLabel: String {
        let labels = ["web_clip": "Page", "twitter_bookmark": "Tweet", "community_archive": "Archive tweet",
                      "read_pick": "Archive tweet"]
        return labels[source ?? ""] ?? source ?? ""
    }

    var authorLabel: String? {
        guard let handle = authorHandle, !handle.isEmpty else { return nil }
        return source == "web_clip" ? handle : "@\(handle)"
    }
}

/// An answer of `/api/search` or `/api/search/semantic`. A keyword search with
/// words is a scan of part of the archive (`KeywordSearchModel`): it carries
/// `exhausted`, `next_cursor`, `searched_back_to` and, when rows could not be
/// read, `unreadable`; its `total` is only the number of results in that answer.
/// A search by dates only and a search by meaning have none of these (nil, 0).
struct SearchResponse: Decodable, Sendable {
    var results: [SearchResult]
    var total: Int
    var hasMore: Bool
    var exhausted: Bool?
    var nextCursor: String?
    var searchedBackTo: Date?
    var unreadable: Int

    enum CodingKeys: String, CodingKey {
        case results, total, exhausted, unreadable
        case hasMore = "has_more"
        case nextCursor = "next_cursor"
        case searchedBackTo = "searched_back_to"
    }

    init(results: [SearchResult] = [], total: Int = 0, hasMore: Bool = false, exhausted: Bool? = nil,
         nextCursor: String? = nil, searchedBackTo: Date? = nil, unreadable: Int = 0) {
        self.results = results
        self.total = total
        self.hasMore = hasMore
        self.exhausted = exhausted
        self.nextCursor = nextCursor
        self.searchedBackTo = searchedBackTo
        self.unreadable = unreadable
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        results = c.tolerant(.results, default: [])
        total = c.tolerant(.total, default: 0)
        hasMore = c.tolerant(.hasMore, default: false)
        exhausted = c.tolerant(.exhausted)
        nextCursor = c.tolerant(.nextCursor)
        searchedBackTo = c.tolerant(.searchedBackTo)
        unreadable = c.tolerant(.unreadable, default: 0)
    }
}

/// Search snippets arrive with `<mark>` around matches; the server escapes the
/// text itself (`&lt;`, `&amp;`, ...). Keep the text, highlight the marked runs,
/// decode the entities, and drop any other tag.
enum SearchSnippet {
    struct Run: Equatable {
        var text: String
        var marked: Bool
    }

    static func runs(_ html: String) -> [Run] {
        var runs: [Run] = []
        var marked = false
        for part in JSRegex.splitKeepingCaptures(html, #"(<\s*/?\s*[A-Za-z][^>]*>)"#) {
            if part.hasPrefix("<"), JSRegex.test(part, #"^<\s*/?\s*[A-Za-z][^>]*>$"#) {
                let name = JSRegex.firstMatch(part.lowercased(), #"^<\s*(/?)\s*([a-z0-9]+)"#)
                if name?[2] == "mark" { marked = name?[1] != "/" }
                if name?[2] == "br" { runs.append(Run(text: "\n", marked: marked)) }
                continue
            }
            guard !part.isEmpty else { continue }
            let text = decodeEntities(part)
            if let last = runs.last, last.marked == marked {
                runs[runs.count - 1].text += text
            } else {
                runs.append(Run(text: text, marked: marked))
            }
        }
        return runs
    }

    static func decodeEntities(_ s: String) -> String {
        s.replacingOccurrences(of: "&lt;", with: "<").replacingOccurrences(of: "&gt;", with: ">")
            .replacingOccurrences(of: "&quot;", with: "\"").replacingOccurrences(of: "&#39;", with: "'")
            .replacingOccurrences(of: "&#x27;", with: "'").replacingOccurrences(of: "&nbsp;", with: " ")
            .replacingOccurrences(of: "&amp;", with: "&")
    }

    static func attributed(_ html: String) -> AttributedString {
        var out = AttributedString()
        for run in runs(html) {
            var piece = AttributedString(run.text)
            if run.marked {
                piece.backgroundColor = LooreColor.accentGlow
                piece.foregroundColor = LooreColor.accent
            }
            out += piece
        }
        return out
    }
}

/// What search the account gets (#684). Search by meaning sends the search words
/// to an embedding model, so an account whose Default AI usage is None has none
/// (Peter, 2026-11-13); the server refuses it with `ai_usage_none`. Admins keep
/// their keyword search. Web `SearchModal`.
enum SearchAccess: Equatable {
    /// Search by meaning (and an admin's Keyword switch).
    case semantic
    /// An admin whose account is set to None: keyword search only.
    case keywordOnly
    /// The sheet says why there is no search.
    case needsAI
    /// The account keeps its background work with this provider (its id) and search
    /// data would be computed by OpenAI, so there is no search by meaning: the sheet says so. The server
    /// refuses the search with `search_one_provider`.
    case oneProvider(String)

    static let title = "Search needs AI"
    static let body = "Search needs AI to find things by meaning. Your Default AI usage is set to None, "
        + "so Loore keeps your entries away from AI. You can change it in Account settings."

    static let oneProviderCode = "search_one_provider"
    static let oneProviderTitle = "Search is off"

    /// The web's `searchOneProviderText`; the setting is on the web's Account page.
    static func oneProviderBody(_ provider: String) -> String {
        let names = ["anthropic": "Anthropic", "openai": "OpenAI"]
        let own = names[provider] ?? "your default model's provider"
        return "Search by meaning is off for this account, in the app and in the AI's search of your "
            + "archive. Search data would be computed by OpenAI, and you chose to keep your background work "
            + "with \(own). You can change this under Background tasks in Account settings on loore.org."
    }

    /// No user loaded yet: search by meaning, which the server refuses if it must.
    static func decide(accountAIUsage: AIUsage?, isAdmin: Bool, keptToProvider: String? = nil) -> SearchAccess {
        if let accountAIUsage, !accountAIUsage.allowsAI {
            return isAdmin ? .keywordOnly : .needsAI
        }
        if let keptToProvider, !keptToProvider.isEmpty {
            return isAdmin ? .keywordOnly : .oneProvider(keptToProvider)
        }
        return .semantic
    }

    /// The provider id of the server's one-provider refusal (403 `search_one_provider`).
    static func oneProviderRefusal(_ error: Error) -> String? {
        guard let api = error as? APIError, api.code == oneProviderCode else { return nil }
        return api.body?.extra["provider"]?.stringValue ?? "unknown"
    }

    /// The server's refusal (403 `ai_usage_none`): the setting changed elsewhere.
    static func isRefusal(_ error: Error) -> Bool {
        (error as? APIError)?.code == VoiceAIBlock.code
    }
}

/// The search sheet (web `SearchModal`): search by meaning with a 300 ms
/// debounce (every semantic search is billed), an admin-only Semantic/Keyword
/// switch, a date range. Keyword search starts from the keyboard's Search key and
/// goes further back on "Search further" (`KeywordSearchModel`).
struct SearchView: View {
    enum Scope { case archive, external }
    let scope: Scope

    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var chosenSemantic = true
    @State private var refused = false
    @State private var refusedProvider: String?
    @State private var showDates = false
    @State private var from: Date?
    @State private var to: Date?
    // Search by meaning.
    @State private var results: [SearchResult] = []
    @State private var loading = false
    @State private var hasSearched = false
    // Keyword search.
    @State private var keyword: KeywordSearchModel
    @FocusState private var focused: Bool

    /// `keyword`: a keyword search to show instead of a new one (tests draw its states).
    init(scope: Scope, keyword: KeywordSearchModel? = nil) {
        self.scope = scope
        _keyword = State(initialValue: keyword ?? KeywordSearchModel())
    }

    private var external: Bool { scope == .external }

    private var access: SearchAccess {
        SearchAccess.decide(accountAIUsage: app.user?.defaultAIUsage, isAdmin: app.capabilities.isAdmin,
                            keptToProvider: app.user?.searchKeptToProvider ?? refusedProvider)
    }

    /// The provider the notice names, when that is why there is no search.
    private var keptToProvider: String? {
        if case .oneProvider(let provider) = access { return provider }
        return nil
    }

    private var searchOff: Bool { refused || access == .needsAI || keptToProvider != nil }

    /// Search by meaning: the admin's choice, never for an account set to None.
    private var semantic: Bool { chosenSemantic && access == .semantic }

    var body: some View {
        if let provider = keptToProvider, !refused, access != .needsAI {
            oneProviderView(provider)
        } else if searchOff {
            needsAIView
        } else {
            searchSheet
        }
    }

    /// In place of the search box and its results (web `SearchNeedsAi`).
    private var needsAIView: some View {
        VStack(spacing: 0) {
            Text(SearchAccess.title)
                .font(LooreFont.serif(19.2, .light, italic: true, relativeTo: .title2))
                .foregroundStyle(LooreColor.textMuted)
                .padding(.bottom, 16)
                .accessibilityAddTraits(.isHeader)
            Text(SearchAccess.body)
                .font(LooreFont.sans(14.4, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .frame(maxWidth: 340)
                .padding(.bottom, 24)
                .accessibilityIdentifier("search.needsAI")
            Button("Account settings") {
                dismiss()
                app.open(.account(anchor: VoiceAIBlock.accountAnchor))
            }
            .buttonStyle(LooreButtonStyle(kind: .link))
            .accessibilityIdentifier("search.needsAI.account")
            Spacer(minLength: 0)
        }
        .multilineTextAlignment(.center)
        .padding(.top, 40)
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(LooreColor.bgCard.ignoresSafeArea())
        .presentationDragIndicator(.visible)
    }

    /// In place of the search box and its results, for an account that keeps to a
    /// provider other than the search model's. The setting is on the web.
    private func oneProviderView(_ provider: String) -> some View {
        VStack(spacing: 0) {
            Text(SearchAccess.oneProviderTitle)
                .font(LooreFont.serif(19.2, .light, italic: true, relativeTo: .title2))
                .foregroundStyle(LooreColor.textMuted)
                .padding(.bottom, 16)
                .accessibilityAddTraits(.isHeader)
            Text(SearchAccess.oneProviderBody(provider))
                .font(LooreFont.sans(14.4, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .frame(maxWidth: 340)
                .accessibilityIdentifier("search.oneProvider")
            Spacer(minLength: 0)
        }
        .multilineTextAlignment(.center)
        .padding(.top, 40)
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(LooreColor.bgCard.ignoresSafeArea())
        .presentationDragIndicator(.visible)
    }

    private var searchSheet: some View {
        VStack(spacing: 0) {
            inputRow
            HairlineDivider()
            if showDates {
                dateRow
                HairlineDivider()
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if semantic {
                        semanticResults
                    } else {
                        keywordResults
                    }
                }
                .padding(.vertical, 8)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(LooreColor.bgCard.ignoresSafeArea())
        .presentationDragIndicator(.visible)
        .onAppear {
            focused = true
            let api = app.api
            keyword.fetch = { items in try await api.get(APIPath.search, query: items) }
        }
        .onDisappear { keyword.cancel() }
        // A mode switch starts over: the other mode's results are not this one's.
        .onChange(of: semantic) {
            keyword.reset()
            results = []
            hasSearched = false
        }
        .task(id: searchKey) {
            // Keyword search waits for the Search key (onSubmit), never for typing.
            guard semantic else { return }
            try? await Task.sleep(nanoseconds: 300_000_000)
            guard !Task.isCancelled else { return }
            await search()
        }
    }

    @ViewBuilder private var semanticResults: some View {
        if loading {
            message("Searching...")
        } else if hasSearched && results.isEmpty {
            message("No results found")
        } else if !hasSearched {
            message(external ? "Type to search your references" : "Type to search your entries")
        } else {
            ForEach(results) { row($0) }
        }
    }

    @ViewBuilder private var keywordResults: some View {
        switch keyword.phase {
        case .idle:
            message(KeywordSearchModel.emptyText(external: external))
        case .searching:
            message("Searching...")
        case .failed:
            message(KeywordSearchModel.failedText)
                .accessibilityIdentifier("search.failed")
        case .loaded:
            if keyword.showsNoResults {
                message(KeywordSearchModel.noResultsText)
            } else {
                ForEach(keyword.results) { row($0) }
            }
            if keyword.hasFooter { keywordFooter }
        }
    }

    /// Under a keyword search's results: how far it looked, what it could not
    /// read, a failed continuation, and the button that goes on. Nothing loads
    /// by itself.
    @ViewBuilder private var keywordFooter: some View {
        VStack(spacing: 8) {
            if let status = keyword.statusText {
                Text(status)
                    .font(LooreFont.sans(13, .regular))
                    .foregroundStyle(LooreColor.textMuted)
                    .multilineTextAlignment(.center)
                    .accessibilityIdentifier("search.status")
            }
            if let unreadable = keyword.unreadableText {
                Text(unreadable)
                    .font(LooreFont.sans(12, .regular))
                    .foregroundStyle(LooreColor.textMuted)
                    .multilineTextAlignment(.center)
                    .accessibilityIdentifier("search.unreadable")
            }
            if keyword.continuationFailed {
                Text(KeywordSearchModel.failedText)
                    .font(LooreFont.sans(13, .regular))
                    .foregroundStyle(LooreColor.textSecondary)
                    .multilineTextAlignment(.center)
                    .accessibilityIdentifier("search.failed")
            }
            if keyword.showsSearchFurther {
                Button(keyword.continuing ? "Searching..." : "Search further") { keyword.searchFurther() }
                    .buttonStyle(LooreButtonStyle(kind: .outline, font: LooreFont.sans(13, .regular)))
                    .disabled(keyword.continuing)
                    .accessibilityLabel(keyword.continuing ? "Searching" : "Search further")
                    .accessibilityHint(external ? "Searches older references" : "Searches older entries")
                    .accessibilityIdentifier("search.further")
            }
            if keyword.showsShowMore {
                Button(keyword.continuing ? "Loading..." : "Show more (\(keyword.results.count) of \(keyword.total))") {
                    keyword.showMore()
                }
                .buttonStyle(LooreButtonStyle(kind: .outline, font: LooreFont.sans(13, .regular)))
                .disabled(keyword.continuing)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(12)
    }

    private var searchKey: String {
        "\(query)|\(from.map(Self.day) ?? "")|\(to.map(Self.day) ?? "")|\(semantic)"
    }

    private var inputRow: some View {
        HStack(spacing: 12) {
            Text("\u{2315}").font(.system(size: 18)).foregroundStyle(LooreColor.textMuted)
                .accessibilityHidden(true)
            TextField("", text: $query, prompt: loorePrompt(external ? "Search your references..." : "Search your entries..."))
                .font(LooreFont.sans(16, .regular))
                .foregroundStyle(LooreColor.textPrimary)
                .focused($focused)
                .submitLabel(.search)
                .autocorrectionDisabled()
                .onSubmit { if !semantic { keyword.submit(keywordRequest) } }
                .accessibilityIdentifier("search.field")
            if app.capabilities.isAdmin && access == .semantic {
                chip(semantic ? "Semantic" : "Keyword", on: semantic) { chosenSemantic.toggle() }
            }
            chip("Dates", on: showDates) { showDates.toggle() }
        }
        .padding(.vertical, 16)
        .padding(.horizontal, 20)
    }

    private var dateRow: some View {
        HStack(spacing: 10) {
            Text("From").foregroundStyle(LooreColor.textMuted)
            DateField(date: $from, label: "From date")
            Text("to").foregroundStyle(LooreColor.textMuted)
            DateField(date: $to, label: "To date")
            if from != nil || to != nil {
                Button("Clear") { from = nil; to = nil }
                    .buttonStyle(.plain).foregroundStyle(LooreColor.textMuted)
            }
            Spacer(minLength: 0)
        }
        .font(LooreFont.sans(13, .regular))
        .padding(.vertical, 10)
        .padding(.horizontal, 20)
    }

    private func chip(_ title: String, on: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(LooreFont.sans(12, .regular))
                .foregroundStyle(on ? LooreColor.accent : LooreColor.textMuted)
                .padding(.vertical, 4)
                .padding(.horizontal, 10)
                .background(on ? LooreColor.accentSubtle : .clear, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(on ? LooreColor.accentDim : LooreColor.border))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private func message(_ text: String) -> some View {
        Text(text).font(LooreFont.sans(14, .regular)).foregroundStyle(LooreColor.textMuted)
            .frame(maxWidth: .infinity).padding(24)
    }

    private func row(_ r: SearchResult) -> some View {
        Button {
            dismiss()
            // A thread opens once its node is in, with the spinner over the screen under
            // the sheet meanwhile (NodePrefetch), not on a loading page.
            if r.isReference {
                app.open(.reference(id: r.rawId))
            } else {
                NodePrefetch.shared.openThread(r.rawId, app: app)
            }
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Text((r.isReference ? r.sourceLabel : (r.nodeType ?? "")).uppercased())
                        .font(LooreFont.sans(11, .regular)).tracking(0.5)
                        .foregroundStyle(LooreColor.accentDim)
                        .padding(.horizontal, 6).padding(.vertical, 1)
                        .background(LooreColor.accentSubtle, in: RoundedRectangle(cornerRadius: 3))
                    if r.isReference, let author = r.authorLabel { Text(author) }
                    Text(LooreDateFormat.date(r.createdAt))
                    if r.childCount > 0 { Text("\(r.childCount) \(r.childCount == 1 ? "reply" : "replies")") }
                    Spacer(minLength: 0)
                    if semantic, let score = r.score {
                        Text("\(Int((score * 100).rounded()))%")
                            .font(LooreFont.sans(11, .regular)).foregroundStyle(LooreColor.accent)
                            .padding(.horizontal, 6).padding(.vertical, 1)
                            .background(LooreColor.accentSubtle, in: RoundedRectangle(cornerRadius: 3))
                    }
                }
                .font(LooreFont.sans(12, .regular))
                .foregroundStyle(LooreColor.textMuted)
                if r.isReference, let title = r.title, !title.isEmpty {
                    Text(title).font(LooreFont.sans(14, .regular)).foregroundStyle(LooreColor.textPrimary).lineLimit(1)
                }
                Text(SearchSnippet.attributed(r.snippet ?? r.preview ?? ""))
                    .font(LooreFont.sans(14, .regular))
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(4)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 12)
            .padding(.horizontal, 20)
            .overlay(alignment: .bottom) { HairlineDivider() }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    static func day(_ date: Date) -> String {
        let c = Calendar.current.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }

    /// The words, dates and scope as they are now (a keyword search captures them
    /// when it starts; a search by meaning sends the same parameters).
    private var keywordRequest: KeywordSearchModel.Request {
        KeywordSearchModel.Request(query: query, from: from.map(Self.day), to: to.map(Self.day), external: external)
    }

    /// Search by meaning (the debounce in `.task(id: searchKey)`).
    private func search() async {
        if query.jsTrimmed.isEmpty && from == nil && to == nil {
            results = []
            hasSearched = false
            return
        }
        loading = true
        hasSearched = true
        defer { loading = false }
        do {
            let answer: SearchResponse = try await app.api.get(APIPath.semanticSearch,
                                                               query: keywordRequest.items(page: 1))
            results = answer.results
        } catch {
            if (error as? APIError)?.isCancelled == true { return }
            if SearchAccess.isRefusal(error) { refused = true }
            if let provider = SearchAccess.oneProviderRefusal(error) { refusedProvider = provider }
            results = []
        }
    }
}

/// A compact optional date field (the web's `<input type="date">`).
private struct DateField: View {
    @Binding var date: Date?
    let label: String

    var body: some View {
        if let value = date {
            DatePicker(label, selection: Binding(get: { value }, set: { date = $0 }), displayedComponents: .date)
                .labelsHidden()
                .tint(LooreColor.accent)
        } else {
            Button("yyyy-mm-dd") { date = Date() }
                .accessibilityLabel(label)
                .accessibilityHint("Not set. Double-tap to pick a date.")
                .buttonStyle(.plain)
                .foregroundStyle(LooreColor.textMuted)
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(LooreColor.bgInput, in: RoundedRectangle(cornerRadius: 4))
                .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(LooreColor.border))
        }
    }
}
