import SwiftUI
import UIKit
import XCTest
@testable import Loore

/// Where a thread opens when the open entry is long, and that it stays in place while one
/// reads to its end (`ThreadRows`). The app's real tabs and thread page.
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
        for count in [31, 60, 100] {
            open(above: count)
            XCTAssertEqual(try XCTUnwrap(top), place, accuracy: 30, "with \(count) above")
            close()
        }
    }

    func testReadingToTheEndOfALongEntryDoesNotLeadBack() throws {
        open(above: 31)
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

    /// No guess of rows that are not drawn yet: what a lazy stack does, and what the hang of
    /// `ThreadHangTests` came with.
    func testThePageKnowsItsHeightWhenItOpens() throws {
        open(above: ThreadRows.mostDrawnAtOnce)
        let page = try XCTUnwrap(page)
        let height = page.contentSize.height
        for part in [0, 0.5, 1] {
            page.setContentOffset(CGPoint(x: 0, y: (height - page.bounds.height) * part), animated: false)
            spin(0.5)
            XCTAssertEqual(page.contentSize.height, height, accuracy: 1, "at \(part) of the page")
        }
    }

    func testWhichThreadsScrollMoreThanOnce() {
        XCTAssertEqual(ThreadRows.scrolls(above: ThreadRows.mostDrawnAtOnce), 1)
        XCTAssertEqual(ThreadRows.scrolls(above: ThreadRows.mostDrawnAtOnce + 1), 3)
    }
}
