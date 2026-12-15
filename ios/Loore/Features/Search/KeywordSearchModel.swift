import Foundation
import Observation

/// Keyword search (admins only; web `SearchModal` in Keyword mode). The server
/// scans the user's entries newest first and stops when the page is full, after
/// a time budget, or at the end, so an answer is a part of the archive: it says
/// how far back it looked (`searched_back_to`), whether it reached the end
/// (`exhausted`) and where to go on (`next_cursor`). Nothing loads by itself:
/// a search starts from the keyboard's Search key, and "Search further" goes on
/// from the last answer's cursor with the parameters of the search that started
/// it. A newer search, a mode switch or closing the sheet cancels the request in
/// flight, and an older search's answer is ignored (`generation`).
///
/// A search with dates and no words is not a scan: the server answers it a page
/// at a time with a total (no `exhausted`), and "Show more (x of y)" loads the
/// next page on a tap.
@MainActor
@Observable
final class KeywordSearchModel {
    typealias Fetch = ([URLQueryItem]) async throws -> SearchResponse

    /// What a search asks for, captured when it starts: "Search further" and
    /// "Show more" send the same words, dates and scope.
    struct Request: Equatable {
        var query: String
        /// "yyyy-mm-dd", as the date fields send them.
        var from: String?
        var to: String?
        var external = false
        var perPage = 20

        var isEmpty: Bool { query.jsTrimmed.isEmpty && from == nil && to == nil }

        /// The first request (`page` 1) or a page of a search by dates only.
        func items(page: Int) -> [URLQueryItem] {
            base() + [URLQueryItem(name: "page", value: String(page))]
        }

        /// A continuation: the cursor instead of a page.
        func items(cursor: String) -> [URLQueryItem] {
            base() + [URLQueryItem(name: "cursor", value: cursor)]
        }

        private func base() -> [URLQueryItem] {
            var items: [URLQueryItem] = []
            let trimmed = query.jsTrimmed
            if !trimmed.isEmpty { items.append(URLQueryItem(name: "q", value: trimmed)) }
            if let from { items.append(URLQueryItem(name: "from", value: from)) }
            if let to { items.append(URLQueryItem(name: "to", value: to)) }
            items.append(URLQueryItem(name: "per_page", value: String(perPage)))
            if external { items.append(URLQueryItem(name: "scope", value: "external")) }
            return items
        }
    }

    enum Phase: Equatable {
        /// No keyword search yet (or the words and dates were cleared).
        case idle
        /// The first request of a search is running.
        case searching
        /// The first request failed: "Search failed. Try again."
        case failed
        /// At least one answer is in.
        case loaded
    }

    private(set) var phase: Phase = .idle
    private(set) var results: [SearchResult] = []
    /// The answers are a scan's (they carry `exhausted`), not a search by dates.
    private(set) var isScan = false
    private(set) var exhausted = false
    private(set) var nextCursor: String?
    /// The last date an answer gave; an answer without one keeps it.
    private(set) var searchedBackTo: Date?
    /// Rows the server could not read, summed over the answers.
    private(set) var unreadable = 0
    /// A continuation ("Search further" or "Show more") is running.
    private(set) var continuing = false
    /// The last continuation failed; the results stay.
    private(set) var continuationFailed = false
    /// A search by dates only: the server's total and the page shown last.
    private(set) var total = 0
    private(set) var page = 1
    private(set) var request: Request?

    @ObservationIgnored var fetch: Fetch
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var generation = 0

    init(fetch: @escaping Fetch = { _ in throw CancellationError() }) {
        self.fetch = fetch
    }

    // MARK: Actions

    /// The keyboard's Search key: a new search (the one in flight is cancelled).
    /// No words and no dates: back to the empty state.
    @discardableResult
    func submit(_ request: Request) -> Task<Void, Never>? {
        reset()
        guard !request.isEmpty else { return nil }
        self.request = request
        phase = .searching
        let generation = generation
        let items = request.items(page: 1)
        task = Task { [weak self] in await self?.load(items, generation: generation, kind: .first) }
        return task
    }

    /// "Search further": the next part of the archive, appended.
    @discardableResult
    func searchFurther() -> Task<Void, Never>? {
        guard canSearchFurther, let request, let cursor = nextCursor else { return nil }
        continuing = true
        continuationFailed = false
        let generation = generation
        let items = request.items(cursor: cursor)
        task = Task { [weak self] in await self?.load(items, generation: generation, kind: .further) }
        return task
    }

    /// "Show more (x of y)" of a search by dates only: the next page, appended.
    @discardableResult
    func showMore() -> Task<Void, Never>? {
        guard showsShowMore, !continuing, let request else { return nil }
        continuing = true
        continuationFailed = false
        let generation = generation
        let next = page + 1
        let items = request.items(page: next)
        task = Task { [weak self] in await self?.load(items, generation: generation, kind: .page(next)) }
        return task
    }

    /// Stops the request in flight; its answer is ignored. What is shown stays,
    /// except a first request's "Searching...", which goes back to the empty state.
    func cancel() {
        task?.cancel()
        task = nil
        generation += 1
        continuing = false
        if phase == .searching { phase = .idle }
    }

    /// Cancels and clears everything (a mode switch, a new search).
    func reset() {
        cancel()
        phase = .idle
        results = []
        isScan = false
        exhausted = false
        nextCursor = nil
        searchedBackTo = nil
        unreadable = 0
        continuationFailed = false
        total = 0
        page = 1
        request = nil
    }

    // MARK: What the sheet shows

    var external: Bool { request?.external ?? false }

    /// "No results found": only when nothing is left to search (a scan that
    /// reached the end, or a search by dates with no entry).
    var showsNoResults: Bool {
        phase == .loaded && results.isEmpty && (isScan ? exhausted : true)
    }

    var canSearchFurther: Bool {
        phase == .loaded && isScan && !exhausted && nextCursor != nil && !continuing
    }

    /// The "Search further" button is shown (disabled while it runs).
    var showsSearchFurther: Bool {
        phase == .loaded && isScan && !exhausted && nextCursor != nil
    }

    var showsShowMore: Bool {
        phase == .loaded && !isScan && total > results.count
    }

    /// The line under the results of a scan.
    var statusText: String? {
        guard phase == .loaded, isScan else { return nil }
        if exhausted { return results.isEmpty ? nil : "Searched everything" }
        let searched = Self.searchedText(searchedBackTo, external: external)
        return results.isEmpty ? "Nothing yet. \(searched)." : searched
    }

    /// Anything to show under the results.
    var hasFooter: Bool {
        statusText != nil || unreadableText != nil || continuationFailed || showsSearchFurther || showsShowMore
    }

    var unreadableText: String? {
        guard unreadable > 0 else { return nil }
        let noun = external ? (unreadable == 1 ? "reference" : "references")
            : (unreadable == 1 ? "entry" : "entries")
        return "\(unreadable) \(noun) could not be read."
    }

    static let failedText = "Search failed. Try again."
    static let noResultsText = "No results found"

    static func emptyText(external: Bool) -> String {
        external ? "Tap Search to search your references" : "Tap Search to search your entries"
    }

    static func searchedText(_ date: Date?, external: Bool, timeZone: TimeZone = .current) -> String {
        guard let date else { return external ? "Searched some of your references" : "Searched some of your entries" }
        return "Searched back to \(LooreDateFormat.date(date, relative: false, timeZone: timeZone))"
    }

    // MARK: Loading

    private enum Kind {
        case first, further, page(Int)
    }

    private func load(_ items: [URLQueryItem], generation: Int, kind: Kind) async {
        let answer: SearchResponse
        do {
            answer = try await fetch(items)
        } catch {
            guard generation == self.generation else { return }
            task = nil
            continuing = false
            if Task.isCancelled || error is CancellationError || (error as? APIError)?.isCancelled == true {
                if case .first = kind { phase = .idle }
                return
            }
            if case .first = kind {
                phase = .failed
            } else {
                continuationFailed = true
            }
            return
        }
        guard generation == self.generation, !Task.isCancelled else { return }
        task = nil
        continuing = false
        apply(answer, kind: kind)
    }

    private func apply(_ answer: SearchResponse, kind: Kind) {
        switch kind {
        case .first:
            results = answer.results
        case .further, .page:
            let shown = Set(results.map(\.id))
            results += answer.results.filter { !shown.contains($0.id) }
        }
        if case .page(let number) = kind { page = number }
        isScan = answer.exhausted != nil
        if isScan {
            exhausted = answer.exhausted ?? true
            nextCursor = exhausted ? nil : answer.nextCursor
            if let date = answer.searchedBackTo { searchedBackTo = date }
            unreadable += answer.unreadable
        } else {
            total = answer.total
        }
        phase = .loaded
    }
}
