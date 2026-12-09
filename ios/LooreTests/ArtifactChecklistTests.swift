import SwiftUI
import XCTest
@testable import Loore

// Ticks and the row "+" in an artifact, as on an entry (Peter, 2026-12-09:
// "Checklists on artifacts don't inherit the functionality of easy adding new
// items from node checklist on iPhone"). The web's counterparts are
// ArtifactsPage.tick.test.js, ArtifactsPage.tickEqualLabels.test.js and
// ArtifactsPage.addItem.test.js.

/// Two weeks with a "Review" and a "Done." row each: the PR 854 case of rows
/// with the same text.
private let weeks = "## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [ ] Done."

private func listJSON(_ content: String, generatedBy: String = "claude-opus-5.5") -> String {
    let text = content.replacingOccurrences(of: "\n", with: "\\n")
    return #"{"artifacts":[{"id":5,"kind":"dev-map","title":"Dev Map","description":"Ideas","content":"\#(text)","generated_by":"\#(generatedBy)","created_at":"2026-11-24T10:00:00Z","deletable":true},{"id":null,"kind":"predictions","title":"Predictions","content":"","created_at":null,"deletable":false},{"id":9,"kind":"intentions","title":"Intentions","content":"- [ ] Walk","created_at":"2026-11-20T10:00:00Z","deletable":false}],"deleted_kinds":[]}"#
}

/// The answer to the PATCH: the version the click was saved on.
private func savedJSON(_ request: URLRequest, id: Int) -> String {
    let sent = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
    let content = (sent?["content"] as? String ?? "").replacingOccurrences(of: "\n", with: "\\n")
    return #"{"artifact":{"id":\#(id),"kind":"dev-map","title":"Dev Map","description":"Ideas","content":"\#(content)","generated_by":"user","created_at":"2026-12-09T08:00:00Z","deletable":true}}"#
}

/// What a tap on each task row of `text` names, as `TaskItemView` finds it in
/// a `MarkdownView` showing the whole text (the artifacts page).
private func rowRefs(_ text: String) -> [MarkdownEdits.LineRef?] {
    let lines = MarkdownEdits.checklistRefs(rendered: MarkdownLinkedImages.normalize(text), text: text,
                                            whole: text, offset: 0)
    func items(_ blocks: [MDBlock]) -> [MDListItem] {
        blocks.flatMap { block -> [MDListItem] in
            guard case .list(let list) = block.kind else { return [] }
            return list.items.flatMap { ($0.checked != nil ? [$0] : []) + items($0.blocks) }
        }
    }
    return items(MarkdownParser.parse(text).blocks).map { $0.checklistLine(in: lines)?.ref }
}

@MainActor
final class ArtifactChecklistTests: StubbedAppTestCase {
    private var store: ArtifactsStore { app.artifacts }
    private var toasts: [String] = []

    private func load(_ content: String = weeks, generatedBy: String = "claude-opus-5.5") async {
        StubURLProtocol.install { _ in .json(200, listJSON(content, generatedBy: generatedBy)) }
        await store.refresh(api: app.api)
        StubURLProtocol.reset()
    }

    /// The checklist actions the artifacts page gives its MarkdownView.
    private func actions(_ kind: String = "dev-map") throws -> ChecklistActions {
        let artifact = try XCTUnwrap(ArtifactsPage.resolve(kind, in: store))
        return try XCTUnwrap(ArtifactsPage.checklist(for: artifact, store: store, api: app.api,
                                                     notify: { [unowned self] in self.toasts.append($0) }))
    }

    private var content: String? { store.artifact("dev-map")?.content }

    private func patchBody() -> [String: Any]? { body(of: "PATCH /api/artifacts/dev-map") }

    func testAnArtifactWithAVersionGetsTheTickAndThePlus() async throws {
        await load()
        XCTAssertNotNil(try actions().add, "the row \"+\"")
        // A built-in kind with no version yet: nothing to tick, its "Write …" form makes the first version.
        let placeholder = try XCTUnwrap(ArtifactsPage.resolve("predictions", in: store))
        XCTAssertNil(ArtifactsPage.checklist(for: placeholder, store: store, api: app.api, notify: { _ in }))
        let unused = try XCTUnwrap(ArtifactsPage.resolve("fresh-idea", in: store))
        XCTAssertNil(ArtifactsPage.checklist(for: unused, store: store, api: app.api, notify: { _ in }))
    }

    func testThePlusAddsAnItemBelowTheRowAndSavesItOverTheShownText() async throws {
        await load("- [ ] Review\n- [ ] Done.")
        StubURLProtocol.install { .json(200, savedJSON($0, id: 6)) }
        let review = try XCTUnwrap(rowRefs("- [ ] Review\n- [ ] Done.")[0])
        try actions().add?(review, "  Plan  ")
        XCTAssertEqual(content, "- [ ] Review\n- [ ] Plan\n- [ ] Done.", "shown at once, trimmed")
        await store.checklistSettled("dev-map")
        XCTAssertEqual(calls, ["PATCH /api/artifacts/dev-map"], "one save for the added item")
        XCTAssertEqual(patchBody()?["content"] as? String, "- [ ] Review\n- [ ] Plan\n- [ ] Done.")
        XCTAssertEqual(patchBody()?["base_content"] as? String, "- [ ] Review\n- [ ] Done.")
        XCTAssertTrue(toasts.isEmpty)
    }

    func testThePlusUnderWeek2sReviewAddsBelowThatRowOnly() async throws {
        await load()
        StubURLProtocol.install { .json(200, savedJSON($0, id: 6)) }
        let refs = rowRefs(weeks)
        XCTAssertEqual(refs.count, 4)
        let week2Review = try XCTUnwrap(refs[2])
        XCTAssertEqual(week2Review, MarkdownEdits.LineRef(key: "Review", occurrence: 1, count: 2))
        try actions().add?(week2Review, "Plan")
        let expected = "## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [ ] Plan\n- [ ] Done."
        XCTAssertEqual(content, expected)
        await store.checklistSettled("dev-map")
        XCTAssertEqual(patchBody()?["content"] as? String, expected)
        XCTAssertEqual(patchBody()?["base_content"] as? String, weeks)
    }

    func testATickOnWeek2sDoneSavesOnlyThatLine() async throws {
        await load()
        StubURLProtocol.install { .json(200, savedJSON($0, id: 6)) }
        try actions().toggle(try XCTUnwrap(rowRefs(weeks)[3]), false)
        let expected = "## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [x] Done."
        XCTAssertEqual(content, expected)
        await store.checklistSettled("dev-map")
        XCTAssertEqual(patchBody()?["content"] as? String, expected)
        XCTAssertEqual(patchBody()?["base_content"] as? String, weeks)
    }

    func testAnAddOnTheAIsVersionTakesTheNewVersionsRowAndKeepsTheShownText() async throws {
        await load()
        XCTAssertEqual(store.artifact("dev-map")?.rowId, 5)
        // The server answers with the new user version the add started.
        StubURLProtocol.install { .json(200, savedJSON($0, id: 6)) }
        try actions().add?(try XCTUnwrap(rowRefs(weeks)[0]), "Plan")
        await store.checklistSettled("dev-map")
        let row = try XCTUnwrap(store.artifact("dev-map"))
        XCTAssertEqual(row.rowId, 6)
        XCTAssertEqual(row.generatedBy, "user")
        XCTAssertEqual(ArtifactsPage.subtitle(row), "Ideas · last updated by edited manually")
        XCTAssertEqual(row.content, "## Week 1\n- [ ] Review\n- [ ] Plan\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [ ] Done.")
    }

    func testAnAddAndATickInQuickSuccessionGoOneAfterTheOther() async throws {
        await load("- [ ] Review\n- [ ] Done.", generatedBy: "user")
        StubURLProtocol.install { .json(200, savedJSON($0, id: 5)) }
        let refs = rowRefs("- [ ] Review\n- [ ] Done.")
        try actions().add?(try XCTUnwrap(refs[0]), "Plan")
        // The page shows the added row; the next tap is on the text it shows.
        try actions().toggle(try XCTUnwrap(rowRefs(try XCTUnwrap(content))[2]), false)
        XCTAssertEqual(content, "- [ ] Review\n- [ ] Plan\n- [x] Done.")
        await store.checklistSettled("dev-map")
        let bodies = StubURLProtocol.requests.filter { $0.httpMethod == "PATCH" }
            .compactMap { $0.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } }
        XCTAssertEqual(bodies.map { $0["base_content"] as? String },
                       ["- [ ] Review\n- [ ] Done.", "- [ ] Review\n- [ ] Plan\n- [ ] Done."])
        XCTAssertEqual(bodies.last?["content"] as? String, "- [ ] Review\n- [ ] Plan\n- [x] Done.")
    }

    func testAnAddOnAnArtifactChangedElsewhereIsUndoneWithAToast() async throws {
        await load()
        StubURLProtocol.install { _ in
            .json(409, #"{"error":"There's a newer version of this text","code":"content_changed"}"#)
        }
        try actions().add?(try XCTUnwrap(rowRefs(weeks)[0]), "Plan")
        await store.checklistSettled("dev-map")
        XCTAssertEqual(content, weeks)
        XCTAssertEqual(toasts, [ArtifactsStore.newerArtifactMessage])
        XCTAssertEqual(ArtifactsStore.newerArtifactMessage,
                       "There's a newer version of this artifact, so your change wasn't saved. Leave this artifact and open it again before continuing.")
    }

    func testAnotherFailureUndoesTheAddAndSaysWhy() async throws {
        await load()
        StubURLProtocol.install { _ in .json(404, #"{"error":"Artifact not found"}"#) }
        try actions().add?(try XCTUnwrap(rowRefs(weeks)[0]), "Plan")
        await store.checklistSettled("dev-map")
        XCTAssertEqual(content, weeks)
        XCTAssertEqual(toasts, ["Couldn't add task — reverted (Artifact not found)"])
    }
}

/// The artifacts page in a real window. Drawn beside an entry with the same
/// checklist, each row ends in the same "+"; with
/// `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set the images are written there (for a
/// look; nothing is compared against them: SwiftUI's accessibility tree, which
/// would let a test count the buttons, is not built in unit tests).
@MainActor
final class ArtifactChecklistPageTests: StubbedAppTestCase {
    private func draw(_ view: some View, named name: String) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 700)
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = UIHostingController(rootView: view.background(LooreColor.bgDeep))
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        XCTAssertEqual(image.size, window.bounds.size)
        if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
            try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }

    func testTheArtifactPageAndAnEntryDrawTheirChecklists() async throws {
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/artifacts/": return .json(200, listJSON(weeks))
            case let path where path.hasSuffix("/versions"): return .json(200, #"{"versions":[{"id":5}]}"#)
            default: return .json(204, "")
            }
        }
        await app.artifacts.refresh(api: app.api)
        try draw(ArtifactsPage(kind: "dev-map", creating: false, onSelect: { _ in })
                    .environment(app)
                    .environment(WorkspaceActions()),
                 named: "artifact-checklist")
        let entry = QuotedContentView(content: weeks, nodeId: 10,
                                      checklist: ChecklistActions(toggle: { _, _ in }, add: { _, _ in }))
        try draw(ScrollView { entry.padding(24) }.environment(app), named: "entry-checklist")
    }

    /// An add on the AI's version starts a new version: the open page fetches
    /// its version count again for the chip, as the web does.
    func testAnAddThatStartsANewVersionMovesTheChip() async throws {
        var versions = #"{"versions":[{"id":5}]}"#
        StubURLProtocol.install { request in
            switch (request.httpMethod ?? "", request.url?.path(percentEncoded: true) ?? "") {
            case (_, "/api/artifacts/"): return .json(200, listJSON(weeks))
            case (_, "/api/artifacts/dev-map/versions"): return .json(200, versions)
            case ("PATCH", "/api/artifacts/dev-map"):
                versions = #"{"versions":[{"id":6},{"id":5}]}"#
                return .json(200, savedJSON(request, id: 6))
            default: return .json(204, "")
            }
        }
        await app.artifacts.refresh(api: app.api)
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 700)
        window.rootViewController = UIHostingController(rootView: ArtifactsPage(kind: "dev-map", creating: false,
                                                                                onSelect: { _ in })
            .environment(app)
            .environment(WorkspaceActions()))
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        let versionFetches = { self.calls.filter { $0 == "GET /api/artifacts/dev-map/versions" }.count }
        for _ in 0..<40 where versionFetches() == 0 { try await Task.sleep(nanoseconds: 50_000_000) }
        try await Task.sleep(nanoseconds: 300_000_000)
        let before = versionFetches()
        XCTAssertGreaterThan(before, 0)

        let page = try XCTUnwrap(ArtifactsPage.resolve("dev-map", in: app.artifacts))
        let actions = try XCTUnwrap(ArtifactsPage.checklist(for: page, store: app.artifacts, api: app.api,
                                                            notify: { _ in }))
        actions.add?(try XCTUnwrap(rowRefs(weeks)[0]), "Plan")
        await app.artifacts.checklistSettled("dev-map")
        for _ in 0..<40 where versionFetches() == before { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertEqual(versionFetches(), before + 1, "fetched again once, for the new row")
        XCTAssertEqual(app.artifacts.artifact("dev-map")?.rowId, 6)
    }
}

/// The thread's row "+" on an entry still adds below the tapped row (of rows
/// with the same text) and saves over the shown text.
@MainActor
final class EntryChecklistAddTests: StubbedAppTestCase {
    private let text = "## Week 1\\n- [ ] Review\\n\\n## Week 2\\n- [ ] Review"

    func testThePlusUnderTheSecondOfTwoEqualRowsAddsBelowIt() async throws {
        let focal = """
        {"id":10,"content":"\(text)","node_type":"user","user":{"id":5,"username":"seowriter"},
         "privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}
        """
        StubURLProtocol.install { request in
            if request.httpMethod == "PUT" { return .json(200, #"{"node":\#(focal)}"#) }
            if request.url?.path(percentEncoded: true) == "/api/nodes/10" { return .json(200, focal) }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: 10, awaitLLM: nil, app: app)
        await model.load()
        let shown = "## Week 1\n- [ ] Review\n\n## Week 2\n- [ ] Review"
        XCTAssertEqual(model.node?.content, shown)
        let second = try XCTUnwrap(rowRefs(shown)[1])
        model.insertTask(after: second, "Plan")
        let expected = "## Week 1\n- [ ] Review\n\n## Week 2\n- [ ] Review\n- [ ] Plan"
        XCTAssertEqual(model.node?.content, expected)
        var sent = false
        for _ in 0..<40 where !sent {
            sent = calls.contains("PUT /api/nodes/10")
            if !sent { try await Task.sleep(nanoseconds: 50_000_000) }
        }
        XCTAssertTrue(sent)
        XCTAssertEqual(body(of: "PUT /api/nodes/10")?["content"] as? String, expected)
        XCTAssertEqual(body(of: "PUT /api/nodes/10")?["base_content"] as? String, shown)
    }
}

/// The server's side of the artifact routes for the refresh tests: the list
/// is read when it is requested and arrives after `listDelay` (the server
/// decrypts every artifact); a PATCH is saved only over the text the server
/// has, else 409 `content_changed`, as the route does.
private final class FakeArtifactServer: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: String
    private var delay: TimeInterval = 0

    init(_ text: String) { stored = text }

    var text: String {
        lock.lock()
        defer { lock.unlock() }
        return stored
    }

    func set(text: String? = nil, listDelay: TimeInterval? = nil) {
        lock.lock()
        if let text { stored = text }
        if let listDelay { delay = listDelay }
        lock.unlock()
    }

    func answer(_ request: URLRequest) -> StubResponse {
        lock.lock()
        defer { lock.unlock() }
        let path = request.url?.path(percentEncoded: true) ?? ""
        if path == "/api/artifacts/" {
            return StubResponse(status: 200, headers: ["Content-Type": "application/json"],
                                chunks: [Data(listJSON(stored, generatedBy: "user").utf8)], chunkDelay: delay)
        }
        if request.httpMethod == "PATCH", path == "/api/artifacts/dev-map" {
            let sent = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            guard sent?["base_content"] as? String == stored, let content = sent?["content"] as? String else {
                return .json(409, #"{"error":"There's a newer version of this text","code":"content_changed"}"#)
            }
            stored = content
            return .json(200, savedJSON(request, id: 5))
        }
        return .json(204, "")
    }
}

/// A second visit shows the list cached by the first at once and asks for it
/// again. A tap made before that list arrives is saved; the list, read by the
/// server before the save, must not put the older text back on the page, or
/// the next tap is refused as made on an older version (review of #858).
@MainActor
final class ArtifactChecklistRefreshTests: StubbedAppTestCase {
    private var store: ArtifactsStore { app.artifacts }
    private var toasts: [String] = []
    private var content: String? { store.artifact("dev-map")?.content }

    /// The first visit loads the list; the second asks for it again, and the
    /// server has read it when this returns. The list arrives 0.5 s later.
    private func secondVisit(_ server: FakeArtifactServer) async -> Task<Void, Never> {
        StubURLProtocol.install { server.answer($0) }
        await store.refresh(api: app.api)
        server.set(listDelay: 0.5)
        let (store, api) = (self.store, app.api)
        let refreshing = Task { await store.refresh(api: api) }
        let listRequests = {
            StubURLProtocol.requests.filter { $0.url?.path(percentEncoded: true) == "/api/artifacts/" }.count
        }
        for _ in 0..<100 where listRequests() < 2 { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(listRequests(), 2, "the second visit asked for the list")
        return refreshing
    }

    private func actions() throws -> ChecklistActions {
        let artifact = try XCTUnwrap(store.artifact("dev-map"))
        return try XCTUnwrap(ArtifactsPage.checklist(for: artifact, store: store, api: app.api,
                                                     notify: { [unowned self] in self.toasts.append($0) }))
    }

    func testATickBeforeTheListArrivesStaysAndTheNextTickIsSaved() async throws {
        let server = FakeArtifactServer(weeks)
        let refreshing = await secondVisit(server)
        let ticked = "## Week 1\n- [ ] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [x] Done."
        try actions().toggle(try XCTUnwrap(rowRefs(weeks)[3]), false)
        await store.checklistSettled("dev-map")
        XCTAssertEqual(server.text, ticked, "saved before the list arrives")

        await refreshing.value
        XCTAssertEqual(content, ticked, "the list read before the save does not untick the row")

        try actions().toggle(try XCTUnwrap(rowRefs(ticked)[0]), false)
        await store.checklistSettled("dev-map")
        let both = "## Week 1\n- [x] Review\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [x] Done."
        XCTAssertEqual(server.text, both, "the second tick is saved")
        XCTAssertEqual(content, both)
        XCTAssertTrue(toasts.isEmpty, "\(toasts)")
    }

    func testAnAddBeforeTheListArrivesStaysAndTheNextAddIsSaved() async throws {
        let server = FakeArtifactServer(weeks)
        let refreshing = await secondVisit(server)
        let added = "## Week 1\n- [ ] Review\n- [ ] Plan\n- [ ] Done.\n\n## Week 2\n- [ ] Review\n- [ ] Done."
        try actions().add?(try XCTUnwrap(rowRefs(weeks)[0]), "Plan")
        await store.checklistSettled("dev-map")
        XCTAssertEqual(server.text, added, "saved before the list arrives")

        await refreshing.value
        XCTAssertEqual(content, added, "the list read before the save does not remove the item")

        try actions().add?(try XCTUnwrap(rowRefs(added)[4]), "Rest")
        await store.checklistSettled("dev-map")
        let twice = added + "\n- [ ] Rest"
        XCTAssertEqual(server.text, twice, "the second add is saved")
        XCTAssertEqual(content, twice)
        XCTAssertTrue(toasts.isEmpty, "\(toasts)")
    }

    func testARefreshWithNoTapSinceItWasRequestedShowsTheServersText() async throws {
        let server = FakeArtifactServer(weeks)
        let refreshing = await secondVisit(server)
        try actions().toggle(try XCTUnwrap(rowRefs(weeks)[3]), false)
        await store.checklistSettled("dev-map")
        await refreshing.value
        // The AI writes a version; the next visit's list shows it.
        let written = "## Week 1\n- [x] Review\n- [x] Done."
        server.set(text: written, listDelay: 0)
        await store.refresh(api: app.api)
        XCTAssertEqual(content, written)
    }
}
