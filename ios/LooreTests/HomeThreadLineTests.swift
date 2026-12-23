import SwiftUI
import XCTest
@testable import Loore

/// The line on Home when the other person wrote in a thread of two: when it is
/// asked for, when it goes, and where "Open" leads.
@MainActor
final class HomeThreadLineTests: StubbedAppTestCase {
    private let ask = "GET /api/circles/line-on-home"
    private let matis = LineOnHomeAnswer.Line(entryId: 50, nodeId: 77, username: "matis")

    override func setUp() async throws {
        try await super.setUp()
        let user = try decode(CurrentUser.self, CirclesFormTests.circlesUserJSON)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
        answer(.json(200, #"{"line":{"entry_id":50,"node_id":77,"username":"matis"}}"#))
    }

    private func answer(_ response: StubResponse) {
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/circles/line-on-home": return response
            case "/api/nodes/77": return .json(200, #"{"id":77,"content":"hi","node_type":"user","children":[],"ancestors":[]}"#)
            default: return .json(404, #"{"error":"Not found"}"#)
            }
        }
    }

    private func wait(until done: () -> Bool) async {
        for _ in 0..<80 where !done() { try? await Task.sleep(nanoseconds: 25_000_000) }
    }

    func testTheLineStaysUntilTheServerSaysOtherwise() async {
        let model = HomeThreadLineModel()
        await model.load(app)
        XCTAssertEqual(model.line, matis)
        answer(.json(500, #"{"error":"no"}"#))
        await model.load(app)
        XCTAssertEqual(model.line, matis, "on an error Home stays as it is")
        answer(.json(200, #"{"line":null}"#))
        await model.load(app)
        XCTAssertNil(model.line)
    }

    func testItIsNotAskedForWhileCirclesIsOff() async throws {
        app.useForTesting(api: makeStubbedClient(environment: .local),
                          user: try decode(CurrentUser.self, StubbedAppTestCase.userJSON))
        let model = HomeThreadLineModel()
        await model.load(app)
        XCTAssertNil(model.line)
        XCTAssertTrue(calls.isEmpty)
    }

    func testOpenLeadsToTheEntryAndTheLineIsGoneOnTheWayBack() async {
        let model = HomeThreadLineModel()
        await model.load(app)
        // Another tab and back: the line is still there.
        model.homeLeft()
        XCTAssertEqual(model.line, matis)
        app.router.selectedTab = .reflect
        model.open(app)
        await wait { !app.router.path(for: .reflect).isEmpty }
        XCTAssertEqual(app.router.path(for: .reflect), [.thread(id: 77, awaitLLM: nil)])
        model.homeLeft()
        XCTAssertNil(model.line)
        // Nothing but the page's own request: the server marks the thread as opened.
        XCTAssertEqual(calls, [ask, "GET /api/nodes/77"])
    }

    func testHomeAsksWhenItAppearsAndWhenTheAppComesBack() async throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let phase = Phase()
        let window = UIWindow(windowScene: scene)
        window.rootViewController = UIHostingController(rootView: Page(phase: phase).environment(app))
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        func asked() -> Int { calls.filter { $0 == ask }.count }

        await wait { asked() == 1 }
        XCTAssertEqual(asked(), 1)
        phase.now = .background
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(asked(), 1, "not from the background")
        phase.now = .active
        await wait { asked() == 2 }
        // Neither the line that came nor time asks again.
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(asked(), 2)
    }

    @Observable
    final class Phase { var now = ScenePhase.active }

    private struct Page: View {
        let phase: Phase
        var body: some View { HomeView().environment(\.scenePhase, phase.now) }
    }
}
