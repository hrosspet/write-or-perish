import SwiftUI
import UIKit
import XCTest
@testable import Loore

/// Where a thread opens when the open entry is long, and that it stays in place while one
/// reads to its end (`ThreadRows`), with up to 30 entries above. The app's real tabs and
/// thread page.
@MainActor
final class ThreadOpensTests: StubbedAppTestCase {
    private var window: UIWindow?

    override func tearDown() async throws {
        close()
        try await super.tearDown()
    }

    private func entry(_ id: Int, _ text: String, by type: String = "user") -> [String: Any] {
        ["id": id, "content": text, "preview": text, "node_type": type, "username": "ines", "user_id": 5,
         "user": ["id": 5, "username": "ines"], "human_owner_id": 5, "parent_user_id": 5, "privacy_level": "private",
         "ai_usage": "chat", "child_count": 1, "created_at": "2027-01-04T20:05:00Z", "children": [[String: Any]]()]
    }

    private func words(_ paragraphs: Int) -> String {
        (1...paragraphs).map { "Paragraph \($0). " + String(repeating: "The table has to be back by five. ", count: 10) }
            .joined(separator: "\n\n")
    }

    /// A long entry under `above` others: a short one of the person's and a long reply in turn.
    private func open(above: Int) {
        var it = entry(41, words(30))
        it["ancestors"] = (0..<above).map { i in
            i % 2 == 0 ? entry(100 + i, "Entry \(i). And then?") : entry(100 + i, words(2 + i % 7), by: "llm")
        }
        it["children"] = [entry(50, "Short."), entry(51, "Another.")]
        let data = try! JSONSerialization.data(withJSONObject: it)
        StubURLProtocol.install { request in
            request.url?.path == "/api/nodes/41" ? StubResponse(status: 200, chunks: [data]) : .json(404, "{}")
        }
        app.router.setPath([.thread(id: 41, awaitLLM: nil)], for: .reflect)
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.windowScene = UIApplication.shared.connectedScenes.first as? UIWindowScene
        window.rootViewController = UIHostingController(rootView: MainTabView().environment(app))
        window.makeKeyAndVisible()
        self.window = window
        for _ in 0..<50 where top == nil { spin(0.1) }
        spin(2)
    }

    private func close() {
        window?.isHidden = true
        window?.rootViewController = nil
        window = nil
    }

    private func spin(_ time: TimeInterval) { RunLoop.main.run(until: Date().addingTimeInterval(time)) }

    private func views<V: UIView>(_ type: V.Type) -> [V] {
        func all(_ view: UIView) -> [UIView] { [view] + view.subviews.flatMap(all) }
        return window.map { all($0).compactMap { $0 as? V } } ?? []
    }

    /// Where the open entry's text begins on the screen.
    private var top: CGFloat? {
        views(UITextView.self).first { $0.bounds.height > 2000 }.map { $0.convert($0.bounds, to: window).minY }
    }

    private var page: UIScrollView? {
        views(UIScrollView.self).filter { !($0 is UITextView) }.max { $0.contentSize.height < $1.contentSize.height }
    }

    func testAThreadOpensAtItsLongEntryHoweverManyAreAbove() throws {
        open(above: 4)
        let place = try XCTUnwrap(top)
        close()
        for count in [10, 20, ThreadRows.mostAbove] {
            open(above: count)
            XCTAssertEqual(try XCTUnwrap(top), place, accuracy: 30, "with \(count) above")
            close()
        }
    }

    func testReadingToTheEndOfALongEntryDoesNotLeadBack() throws {
        open(above: ThreadRows.mostAbove)
        let page = try XCTUnwrap(page)
        for _ in 0..<40 {
            let end = page.contentSize.height - page.bounds.height + page.adjustedContentInset.bottom
            let to = min(page.contentOffset.y + 420, end)
            page.setContentOffset(CGPoint(x: 0, y: to), animated: true)
            spin(0.4)
            XCTAssertGreaterThan(page.contentOffset.y, to - 30, "the page went back while it was read")
            if to == end { return }
        }
        XCTFail("the end was not reached")
    }

    /// The open entry's place on the page is known, not guessed from the rows above that are
    /// drawn: what a lazy stack does, and what the hang of `ThreadHangTests` came with. Only the
    /// replies below are guessed: as they are drawn the page moves once by some points (11.7 on
    /// an iPhone 17 with these two; the one lazy stack moved this page by 1,268 there).
    func testThePageKnowsWhereItsEntryStandsWhenItOpens() throws {
        open(above: ThreadRows.mostAbove)
        let page = try XCTUnwrap(page), height = page.contentSize.height
        let place = try XCTUnwrap(top) + page.contentOffset.y
        for part in [0, 0.5, 1] {
            page.setContentOffset(CGPoint(x: 0, y: (height - page.bounds.height) * part), animated: false)
            spin(0.5)
            XCTAssertEqual(try XCTUnwrap(top) + page.contentOffset.y, place, accuracy: 30, "at \(part) of the page")
        }
    }

    /// With more above, the page is laid out as before; how it was opened decides, for as long
    /// as it is open.
    func testMoreEntriesAboveKeepTheLazyPage() async {
        for (first, later, long) in [(ThreadRows.mostAbove, ThreadRows.mostAbove + 1, false),
                                     (ThreadRows.mostAbove + 1, ThreadRows.mostAbove, true)] {
            var above = first
            StubURLProtocol.install { [unowned self] _ in
                var it = entry(41, "Short.")
                it["ancestors"] = (0..<above).map { self.entry(100 + $0, "Entry \($0).") }
                return StubResponse(status: 200, chunks: [try! JSONSerialization.data(withJSONObject: it)])
            }
            let model = ThreadModel(nodeId: 41, awaitLLM: nil, app: app)
            await model.load()
            XCTAssertEqual(model.isLong, long)
            above = later
            await model.load()
            XCTAssertEqual(model.node?.ancestors.count, later)
            XCTAssertEqual(model.isLong, long, "\(first), then \(later)")
        }
    }
}
