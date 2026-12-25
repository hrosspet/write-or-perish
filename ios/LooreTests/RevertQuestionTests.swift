import SwiftUI
import XCTest
@testable import Loore

/// The question before "Revert to this version" (#893): its words (the web's),
/// and that nothing is reverted before the yes. With
/// `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set, the dialog is drawn there.
@MainActor
final class RevertQuestionTests: XCTestCase {
    private let utc = TimeZone(identifier: "UTC")!
    private let now = Date(timeIntervalSince1970: 1_798_000_000) // Dec 23, 2026
    private let dec3 = Date(timeIntervalSince1970: 1_796_288_400) // Dec 3, 2026 09:00 UTC

    private func question(_ version: VersionSummary, _ name: String = "todo list") -> RevertQuestion {
        RevertQuestion(version: version, documentName: name, historyTitle: "Todo History", now: now, timeZone: utc)
    }

    func testTheWordsAreTheWebs() {
        let asked = question(VersionSummary(id: .row(20), versionNumber: 2, createdAt: dec3))
        XCTAssertEqual(asked.title, "Revert to v2 from Dec 3, 2026?")
        XCTAssertEqual(asked.message,
                       "It replaces your current todo list. The current text stays in the Todo History.")
        XCTAssertEqual(RevertQuestion.confirm, "Revert")
        XCTAssertEqual(RevertQuestion.cancel, "Cancel")
    }

    func testLooresDefaultTextHasNoDate() {
        let asked = question(VersionSummary(id: .fileDefault, versionNumber: 0), "prompt")
        XCTAssertEqual(asked.title, "Revert to Loore's default text?")
    }

    func testNothingIsRevertedBeforeTheYes() async throws {
        let flow = RevertFlow()
        var reverts = 0
        let ran = try await flow.confirm { reverts += 1 }
        XCTAssertFalse(ran, "a yes without a question")
        flow.ask()
        XCTAssertTrue(flow.asking)
        XCTAssertEqual(reverts, 0)
    }

    func testCancelLeavesEverythingAsItWas() async throws {
        let flow = RevertFlow()
        var reverts = 0
        flow.ask()
        flow.cancel()
        XCTAssertFalse(flow.asking)
        XCTAssertFalse(flow.reverting)
        let ran = try await flow.confirm { reverts += 1 }
        XCTAssertFalse(ran)
        XCTAssertEqual(reverts, 0)
    }

    func testTheYesRevertsOnce() async throws {
        let flow = RevertFlow()
        var reverts = 0
        flow.ask()
        let first = try await flow.confirm {
            reverts += 1
            // While it runs: no second question, no second revert.
            flow.ask()
            XCTAssertFalse(flow.asking)
            let again = try await flow.confirm { reverts += 1 }
            XCTAssertFalse(again)
        }
        let second = try await flow.confirm { reverts += 1 }
        XCTAssertTrue(first)
        XCTAssertFalse(second)
        XCTAssertEqual(reverts, 1)
        XCTAssertFalse(flow.reverting)
    }

    func testAFailedRevertCanBeAskedAgain() async {
        struct Refused: Error {}
        let flow = RevertFlow()
        flow.ask()
        do {
            _ = try await flow.confirm { throw Refused() }
            XCTFail("the error reaches the screen")
        } catch {}
        XCTAssertFalse(flow.reverting)
        flow.ask()
        XCTAssertTrue(flow.asking)
    }

    func testTheDialogRenders() throws {
        let asked = question(VersionSummary(id: .row(10), versionNumber: 1, createdAt: dec3))
        for (scheme, name) in [(ColorScheme.dark, "dark"), (.light, "light")] {
            let view = RevertDialog(question: asked, onConfirm: {}, onCancel: {})
                .frame(width: 402, height: 420)
                .background(LooreColor.bgDeep)
                .environment(\.colorScheme, scheme)
            // A scroll view draws only when hosted in a window.
            let host = UIHostingController(rootView: view)
            host.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
            // In the app's own scene: a window outside one draws nothing.
            let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.first as? UIWindowScene)
            let window = UIWindow(windowScene: scene)
            window.frame = CGRect(x: 0, y: 0, width: 402, height: 420)
            window.rootViewController = host
            window.isHidden = false
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.3))
            let image = UIGraphicsImageRenderer(size: window.bounds.size).image { _ in
                window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("revert-question-\(name).png"))
            }
            window.isHidden = true
        }
    }
}
