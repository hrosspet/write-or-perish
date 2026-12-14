import XCTest
import SwiftUI
@testable import Loore

// Keyword search (admins only) scans part of the archive per request: the
// answer says how far back it looked and whether it reached the end, and
// "Search further" goes on from its cursor. It starts from the Search key, never
// while typing, and never loads more by itself. Web `SearchModal`.

private let scanJSON = """
{"results":[{"id":11,"preview":"a river","snippet":"a <mark>river</mark>","node_type":"user",
 "created_at":"2026-03-14T09:00:00Z","username":"seowriter","child_count":2,"parent_id":null,"score":1.0}],
 "page":1,"per_page":20,"total":1,"has_more":true,"next_cursor":"2026-03-12T12:00:00|7",
 "searched_back_to":"2026-03-12T12:00:00Z","exhausted":false,"unreadable":2,"search_type":"keyword"}
"""

final class KeywordSearchDecodingTests: XCTestCase {
    func testAScanAnswerIsRead() throws {
        let answer = try decode(SearchResponse.self, scanJSON)
        XCTAssertEqual(answer.results.map(\.rawId), [11])
        XCTAssertEqual(answer.exhausted, false)
        XCTAssertEqual(answer.nextCursor, "2026-03-12T12:00:00|7")
        XCTAssertEqual(answer.searchedBackTo, ISO8601DateFormatter().date(from: "2026-03-12T12:00:00Z"))
        XCTAssertEqual(answer.unreadable, 2)
        XCTAssertEqual(answer.total, 1)
        XCTAssertTrue(answer.hasMore)
    }

    func testAnExhaustedScanWithNullsIsRead() throws {
        let answer = try decode(SearchResponse.self, """
        {"results":[],"page":1,"per_page":20,"total":0,"has_more":false,"next_cursor":null,
         "searched_back_to":null,"exhausted":true,"search_type":"keyword","scope":"external"}
        """)
        XCTAssertEqual(answer.exhausted, true)
        XCTAssertNil(answer.nextCursor)
        XCTAssertNil(answer.searchedBackTo)
        XCTAssertEqual(answer.unreadable, 0)
    }

    func testAnOldShapedAnswerIsReadAsBefore() throws {
        // Today's server (and a search by dates only after this change): no scan fields.
        let answer = try decode(SearchResponse.self, """
        {"results":[{"id":3,"preview":"x","snippet":null,"node_type":"user","created_at":"2026-01-10T00:00:00Z",
          "username":"a","child_count":0,"parent_id":null,"score":1.0}],
         "page":1,"per_page":20,"total":45,"has_more":true,"search_type":"keyword"}
        """)
        XCTAssertNil(answer.exhausted)
        XCTAssertNil(answer.nextCursor)
        XCTAssertNil(answer.searchedBackTo)
        XCTAssertEqual(answer.unreadable, 0)
        XCTAssertEqual(answer.total, 45)
        XCTAssertTrue(answer.hasMore)
    }

    func testOddValuesDoNotBreakTheAnswer() throws {
        let answer = try decode(SearchResponse.self, """
        {"results":[],"exhausted":"yes","next_cursor":5,"searched_back_to":"not a date","unreadable":"two"}
        """)
        XCTAssertNil(answer.exhausted)
        XCTAssertNil(answer.nextCursor)
        XCTAssertNil(answer.searchedBackTo)
        XCTAssertEqual(answer.unreadable, 0)
    }

    func testASemanticAnswerIsReadAsBefore() throws {
        let answer = try decode(SearchResponse.self, """
        {"results":[{"id":4,"preview":"p","node_type":"llm","created_at":"2026-01-10T00:00:00Z","child_count":0,
          "score":0.71}],"total":1,"mode":"semantic","scope":"archive"}
        """)
        XCTAssertEqual(answer.results.first?.score, 0.71)
        XCTAssertNil(answer.exhausted)
    }
}

@MainActor
final class KeywordSearchModelTests: XCTestCase {
    /// A stand-in for `/api/search`: records each request's parameters and
    /// answers from a queue; `holdNext` keeps the next answer until `release()`.
    @MainActor
    private final class Server {
        var requests: [[String: String]] = []
        var answers: [Result<SearchResponse, Error>] = []
        var holdNext = false
        private var gates: [CheckedContinuation<Void, Never>] = []

        func fetch(_ items: [URLQueryItem]) async throws -> SearchResponse {
            requests.append(Dictionary(items.map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { _, b in b }))
            let answer = answers.isEmpty ? .success(SearchResponse()) : answers.removeFirst()
            if holdNext {
                holdNext = false
                await withCheckedContinuation { gates.append($0) }
            }
            return try answer.get()
        }

        func release() {
            let waiting = gates
            gates = []
            waiting.forEach { $0.resume() }
        }
    }

    private var server: Server!
    private var model: KeywordSearchModel!

    override func setUp() async throws {
        server = Server()
        let server = server!
        model = KeywordSearchModel(fetch: { try await server.fetch($0) })
    }

    private static let day: (String) -> Date = { ISO8601DateFormatter().date(from: "\($0)T12:00:00Z")! }

    private func result(_ id: Int) -> SearchResult {
        try! decode(SearchResult.self, #"{"id":\#(id),"preview":"p","node_type":"user","child_count":0}"#)
    }

    private func scan(_ ids: [Int], exhausted: Bool, cursor: String? = "c", back: String? = "2026-03-12",
                      unreadable: Int = 0) -> Result<SearchResponse, Error> {
        .success(SearchResponse(results: ids.map(result), total: ids.count, hasMore: !exhausted, exhausted: exhausted,
                                nextCursor: exhausted ? nil : cursor, searchedBackTo: back.map(Self.day),
                                unreadable: unreadable))
    }

    private func request(_ query: String = "river", from: String? = nil, to: String? = nil,
                         external: Bool = false) -> KeywordSearchModel.Request {
        KeywordSearchModel.Request(query: query, from: from, to: to, external: external)
    }

    /// Waits until the server has seen `count` requests (a held one is then at its gate).
    private func waitForRequests(_ count: Int) async {
        let deadline = Date().addingTimeInterval(2)
        while server.requests.count < count, Date() < deadline {
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        XCTAssertEqual(server.requests.count, count)
    }

    func testNothingIsSearchedUntilSubmittedAndAnEmptyRequestResets() async {
        XCTAssertEqual(model.phase, .idle)
        XCTAssertTrue(server.requests.isEmpty)
        XCTAssertNil(model.submit(request("   ")))
        XCTAssertEqual(model.phase, .idle)
        XCTAssertTrue(server.requests.isEmpty)
        XCTAssertEqual(KeywordSearchModel.emptyText(external: false), "Tap Search to search your entries")
        XCTAssertEqual(KeywordSearchModel.emptyText(external: true), "Tap Search to search your references")
    }

    func testTheFirstAnswerShowsHowFarItLooked() async {
        server.answers = [scan([1, 2], exhausted: false, back: "2026-03-12", unreadable: 1)]
        await model.submit(request(" river ", from: "2026-01-01", to: "2026-12-31"))?.value
        XCTAssertEqual(server.requests, [["q": "river", "from": "2026-01-01", "to": "2026-12-31",
                                          "per_page": "20", "page": "1"]])
        XCTAssertEqual(model.phase, .loaded)
        XCTAssertEqual(model.results.map(\.rawId), [1, 2])
        XCTAssertEqual(model.statusText, "Searched back to Mar 12, 2026")
        XCTAssertTrue(model.showsSearchFurther)
        XCTAssertFalse(model.showsShowMore, "no \"Show more (x of y)\" for a scan")
        XCTAssertFalse(model.showsNoResults)
        XCTAssertEqual(model.unreadableText, "1 entry could not be read.")
    }

    func testSearchFurtherSendsTheCursorWithTheStartingParametersAndAppends() async {
        server.answers = [scan([1, 2], exhausted: false, cursor: "2026-03-12T12:00:00|7"),
                          scan([3], exhausted: false, cursor: "2026-01-02T00:00:00|4", back: "2026-01-02")]
        await model.submit(request("river", from: "2025-01-01", external: true))?.value
        await model.searchFurther()?.value
        XCTAssertEqual(server.requests.last, ["q": "river", "from": "2025-01-01", "per_page": "20",
                                              "scope": "external", "cursor": "2026-03-12T12:00:00|7"])
        XCTAssertNil(server.requests.last?["page"])
        XCTAssertEqual(model.results.map(\.rawId), [1, 2, 3])
        XCTAssertEqual(model.statusText, "Searched back to Jan 2, 2026")
        XCTAssertEqual(model.nextCursor, "2026-01-02T00:00:00|4")
    }

    func testTheButtonSaysItIsWorkingAndCannotBePressedTwice() async {
        server.answers = [scan([1], exhausted: false), scan([2], exhausted: true)]
        await model.submit(request())?.value
        server.holdNext = true
        let further = model.searchFurther()
        XCTAssertNotNil(further)
        XCTAssertTrue(model.continuing)
        XCTAssertTrue(model.showsSearchFurther, "shown, disabled")
        XCTAssertFalse(model.canSearchFurther)
        XCTAssertNil(model.searchFurther(), "a second press sends nothing")
        await waitForRequests(2)
        server.release()
        await further?.value
        XCTAssertFalse(model.continuing)
        XCTAssertEqual(model.results.map(\.rawId), [1, 2])
    }

    func testTheWholeArchiveSearched() async {
        server.answers = [scan([1], exhausted: false), scan([], exhausted: true, back: "2025-02-01")]
        await model.submit(request())?.value
        await model.searchFurther()?.value
        XCTAssertEqual(model.statusText, "Searched everything")
        XCTAssertFalse(model.showsSearchFurther)
        XCTAssertFalse(model.showsNoResults)
        XCTAssertNil(model.searchFurther())
    }

    func testNoResultsFoundOnlyWhenEverythingWasSearched() async {
        server.answers = [scan([], exhausted: true, back: nil)]
        await model.submit(request())?.value
        XCTAssertTrue(model.showsNoResults)
        XCTAssertNil(model.statusText)
        XCTAssertFalse(model.showsSearchFurther)
        XCTAssertEqual(KeywordSearchModel.noResultsText, "No results found")
    }

    func testNothingYetWhenTheScanStoppedWithoutResults() async {
        server.answers = [scan([], exhausted: false, back: "2026-03-12"), scan([9], exhausted: false, back: nil)]
        await model.submit(request())?.value
        XCTAssertFalse(model.showsNoResults)
        XCTAssertEqual(model.statusText, "Nothing yet. Searched back to Mar 12, 2026.")
        XCTAssertTrue(model.showsSearchFurther)
        // An answer without a date keeps the last one.
        await model.searchFurther()?.value
        XCTAssertEqual(model.statusText, "Searched back to Mar 12, 2026")
    }

    func testWithoutAnyDateTheLineSaysSome() async {
        server.answers = [scan([], exhausted: false, back: nil)]
        await model.submit(request(external: true))?.value
        XCTAssertEqual(model.statusText, "Nothing yet. Searched some of your references.")
        server.answers = [scan([1], exhausted: false, back: nil)]
        await model.submit(request())?.value
        XCTAssertEqual(model.statusText, "Searched some of your entries")
    }

    func testAFailedSearchSaysSoAndNeverNoResults() async {
        server.answers = [.failure(APIError.server(status: 504, body: nil))]
        await model.submit(request())?.value
        XCTAssertEqual(model.phase, .failed)
        XCTAssertFalse(model.showsNoResults)
        XCTAssertNil(model.statusText)
        XCTAssertEqual(KeywordSearchModel.failedText, "Search failed. Try again.")
    }

    func testAFailedContinuationKeepsTheResultsAndCanBeRetried() async {
        server.answers = [scan([1, 2], exhausted: false, cursor: "c1"),
                          .failure(APIError.server(status: 503, body: ServerErrorBody(error: "x"))),
                          scan([3], exhausted: true)]
        await model.submit(request())?.value
        await model.searchFurther()?.value
        XCTAssertEqual(model.phase, .loaded)
        XCTAssertEqual(model.results.map(\.rawId), [1, 2])
        XCTAssertTrue(model.continuationFailed)
        XCTAssertTrue(model.canSearchFurther)
        await model.searchFurther()?.value
        XCTAssertEqual(server.requests.last?["cursor"], "c1")
        XCTAssertFalse(model.continuationFailed)
        XCTAssertEqual(model.results.map(\.rawId), [1, 2, 3])
    }

    func testUnreadableRowsAreSummed() async {
        server.answers = [scan([1], exhausted: false, unreadable: 2), scan([], exhausted: false, unreadable: 0),
                          scan([2], exhausted: true, unreadable: 1)]
        await model.submit(request(external: true))?.value
        await model.searchFurther()?.value
        await model.searchFurther()?.value
        XCTAssertEqual(model.unreadable, 3)
        XCTAssertEqual(model.unreadableText, "3 references could not be read.")
        server.answers = [scan([1], exhausted: true)]
        await model.submit(request())?.value
        XCTAssertNil(model.unreadableText, "a new search starts from zero")
    }

    func testANewerSearchIgnoresTheOlderAnswer() async {
        server.answers = [scan([1], exhausted: false), scan([2], exhausted: true)]
        server.holdNext = true
        let first = model.submit(request("river"))
        await waitForRequests(1)
        let second = model.submit(request("glacier"))
        await second?.value
        XCTAssertEqual(model.results.map(\.rawId), [2])
        server.release()
        await first?.value
        XCTAssertEqual(model.results.map(\.rawId), [2], "the older answer is ignored")
        XCTAssertEqual(model.statusText, "Searched everything")
        XCTAssertEqual(model.request?.query, "glacier")
    }

    func testANewerSearchIgnoresAContinuationInFlight() async {
        server.answers = [scan([1], exhausted: false), scan([5], exhausted: false), scan([7], exhausted: true)]
        await model.submit(request("river"))?.value
        server.holdNext = true
        let further = model.searchFurther()
        await waitForRequests(2)
        await model.submit(request("glacier"))?.value
        server.release()
        await further?.value
        XCTAssertEqual(model.results.map(\.rawId), [7])
        XCTAssertFalse(model.continuing)
    }

    func testACancelledRequestShowsNothing() async {
        server.answers = [.failure(APIError.transport(code: NSURLErrorCancelled, description: "cancelled"))]
        await model.submit(request())?.value
        XCTAssertEqual(model.phase, .idle)
        XCTAssertFalse(model.showsNoResults)
        server.answers = [scan([1], exhausted: false), .failure(CancellationError())]
        await model.submit(request())?.value
        await model.searchFurther()?.value
        XCTAssertFalse(model.continuationFailed)
        XCTAssertEqual(model.results.map(\.rawId), [1])
    }

    func testCancelAndResetForAModeSwitch() async {
        server.answers = [scan([1], exhausted: false)]
        server.holdNext = true
        let first = model.submit(request())
        await waitForRequests(1)
        model.reset()
        server.release()
        await first?.value
        XCTAssertEqual(model.phase, .idle)
        XCTAssertTrue(model.results.isEmpty)
    }

    func testASearchByDatesOnlyPagesOnATap() async {
        let page = { (ids: [Int], total: Int) -> Result<SearchResponse, Error> in
            .success(SearchResponse(results: ids.map(self.result), total: total, hasMore: true))
        }
        server.answers = [page([1, 2], 3), page([3], 3)]
        await model.submit(request("", from: "2026-01-01"))?.value
        XCTAssertFalse(model.isScan)
        XCTAssertNil(model.statusText)
        XCTAssertFalse(model.showsSearchFurther)
        XCTAssertTrue(model.showsShowMore)
        XCTAssertEqual(server.requests.count, 1, "nothing more loads by itself")
        await model.showMore()?.value
        XCTAssertEqual(server.requests.last, ["from": "2026-01-01", "per_page": "20", "page": "2"])
        XCTAssertEqual(model.results.map(\.rawId), [1, 2, 3])
        XCTAssertFalse(model.showsShowMore)
    }

    func testADateSearchWithNothingInRangeHasNoResults() async {
        server.answers = [.success(SearchResponse(results: [], total: 0))]
        await model.submit(request("", to: "2020-01-01"))?.value
        XCTAssertTrue(model.showsNoResults)
    }

    func testTheRequestGoesToTheSearchPath() async throws {
        // The sheet's fetch: GET /api/search with the model's parameters.
        StubURLProtocol.install { _ in .json(200, scanJSON) }
        defer { StubURLProtocol.reset() }
        let api = makeStubbedClient(environment: .local)
        let model = KeywordSearchModel(fetch: { try await api.get(APIPath.search, query: $0) })
        await model.submit(request("river"))?.value
        await model.searchFurther()?.value
        let urls = StubURLProtocol.requests.compactMap(\.url)
        XCTAssertEqual(urls.map(\.path), ["/api/search", "/api/search"])
        let last = try XCTUnwrap(URLComponents(url: try XCTUnwrap(urls.last), resolvingAgainstBaseURL: false))
        XCTAssertEqual(last.queryItems?.first { $0.name == "cursor" }?.value, "2026-03-12T12:00:00|7")
        XCTAssertNil(last.queryItems?.first { $0.name == "page" })
        XCTAssertEqual(model.results.map(\.rawId), [11], "a repeated id is not shown twice")
    }
}

/// The keyword states drawn in the sheet, dark and light, for an admin whose
/// account is set to None (keyword search only). `LOORE_SNAPSHOT_DIR` keeps PNGs.
@MainActor
final class KeywordSearchRenderingTests: StubbedAppTestCase {
    private static let row = """
        {"id":%d,"preview":"A walk along the river","snippet":"A walk along the <mark>river</mark> at dawn",
         "node_type":"user","created_at":"2026-03-14T09:00:00Z","username":"seowriter","child_count":1,"score":1.0}
        """

    private func model(_ answers: [Result<SearchResponse, Error>], further: Int = 0) async -> KeywordSearchModel {
        var queue = answers
        let model = KeywordSearchModel(fetch: { _ in try queue.removeFirst().get() })
        await model.submit(KeywordSearchModel.Request(query: "river"))?.value
        for _ in 0..<further { await model.searchFurther()?.value }
        return model
    }

    private func scan(_ ids: [Int], exhausted: Bool, unreadable: Int = 0) throws -> Result<SearchResponse, Error> {
        let results = try ids.map { try decode(SearchResult.self, String(format: Self.row, $0)) }
        return .success(SearchResponse(results: results, total: ids.count, exhausted: exhausted,
                                       nextCursor: exhausted ? nil : "c",
                                       searchedBackTo: ISO8601DateFormatter().date(from: "2026-03-12T12:00:00Z"),
                                       unreadable: unreadable))
    }

    func testTheKeywordStatesDraw() async throws {
        let admin = try decode(CurrentUser.self, """
            {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","is_admin":true,
             "default_ai_usage":"none","timezone":"UTC"}
            """)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: admin)
        StubURLProtocol.install { _ in .json(500, "{}") }
        let failure = Result<SearchResponse, Error>.failure(APIError.server(status: 504, body: nil))
        let states: [(String, KeywordSearchModel)] = [
            ("idle", KeywordSearchModel()),
            ("results", await model([try scan([1, 2], exhausted: false, unreadable: 2)])),
            ("nothing-yet", await model([try scan([], exhausted: false)])),
            ("no-results", await model([try scan([], exhausted: true)])),
            ("everything", await model([try scan([1], exhausted: false), try scan([2], exhausted: true)], further: 1)),
            ("failed", await model([failure])),
            ("further-failed", await model([try scan([1], exhausted: false), failure], further: 1)),
        ]
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let bounds = CGRect(x: 0, y: 0, width: 402, height: 700)
        for (name, model) in states {
            for scheme in [ColorScheme.dark, .light] {
                let window = UIWindow(windowScene: scene)
                window.frame = bounds
                window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
                window.rootViewController = UIHostingController(
                    rootView: SearchView(scope: .archive, keyword: model).environment(app))
                window.isHidden = false
                RunLoop.main.run(until: Date().addingTimeInterval(0.4))
                let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                    _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
                }
                window.isHidden = true
                XCTAssertEqual(image.size, bounds.size)
                if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                    try image.pngData()?.write(to: URL(fileURLWithPath: dir)
                        .appendingPathComponent("search-keyword-\(name)-\(scheme == .dark ? "dark" : "light").png"))
                }
            }
        }
        XCTAssertTrue(StubURLProtocol.requests.isEmpty, "drawing sends no search")
    }
}
