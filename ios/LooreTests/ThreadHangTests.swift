import SwiftUI
import UIKit
import XCTest
@testable import Loore

/// With VoiceOver on, or while a UI test reads the screen, a reply that had come while its
/// thread lay under another page made SwiftUI lay the thread's rows out without end: the app
/// hung (seen on an iPhone SE, 2026-12-24; `ThreadRows`). The app's real tabs and thread page.
@MainActor
final class ThreadHangTests: StubbedAppTestCase {
    private var window: UIWindow?
    nonisolated(unsafe) private static var beat: Date?

    override func tearDown() async throws {
        Self.beat = nil
        accessibility(false)
        window?.isHidden = true
        window?.rootViewController = nil
        window = nil
        try await super.tearDown()
    }

    /// What a UI test switches on in the app it reads.
    private func accessibility(_ on: Bool) {
        guard let library = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let function = dlsym(library, "_AXSSetAutomationEnabled") else { return }
        unsafeBitCast(function, to: (@convention(c) (Int32) -> Void).self)(on ? 1 : 0)
    }

    /// The whole screen, as VoiceOver or a UI test reads it.
    private func read(_ it: NSObject, depth: Int = 0) {
        guard depth < 60 else { return }
        _ = it.accessibilityFrame
        let count = it.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            for index in 0..<min(count, 300) {
                if let next = it.accessibilityElement(at: index) as? NSObject { read(next, depth: depth + 1) }
            }
        } else if let view = it as? UIView {
            view.subviews.forEach { read($0, depth: depth + 1) }
        }
    }

    private func readFor(_ seconds: Double) async {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end {
            if let window { read(window) }
            Self.beat = Date()
            try? await Task.sleep(nanoseconds: 150_000_000)
        }
    }

    private func entry(_ id: Int, _ text: String, by type: String = "user") -> [String: Any] {
        ["id": id, "content": text, "preview": String(text.prefix(200)), "node_type": type,
         "username": type == "llm" ? "claude-opus-5.5" : "ines", "user_id": type == "llm" ? 2 : 5,
         "user": ["id": 5, "username": "ines"], "human_owner_id": 5, "parent_user_id": 5, "privacy_level": "private",
         "ai_usage": "chat", "child_count": 1, "created_at": "2027-01-04T20:05:00Z",
         "children": [[String: Any]](), "ancestors": [[String: Any]]()]
    }

    func testAReplyThatCameWhileItsThreadWasCovered() async throws {
        let long = String(repeating: "The table has to be back by five. ", count: 30)
        let above = [entry(41, "First day back. " + long.prefix(500)), entry(42, long, by: "llm"),
                     entry(43, "And the hall? " + long.prefix(500)), entry(44, long, by: "llm")]
        var lines = 1, written = false
        StubURLProtocol.install { [unowned self] request in
            var it: [String: Any]
            switch request.url?.path ?? "" {
            case "/api/nodes/45":
                it = entry(45, String(repeating: "I looked at the other evening again. ", count: lines))
                var reply = entry(46, written ? long : "[LLM response generation pending...]", by: "llm")
                reply["llm_task_status"] = written ? "completed" : "processing"
                (it["ancestors"], it["children"]) = (above, [reply])
            case "/api/nodes/70": it = entry(70, long)
            case let path where path.contains("sse"): return .eventStream(": waiting\n\n", delay: 60)
            default: return .json(404, "{}")
            }
            return StubResponse(status: 200, chunks: [try! JSONSerialization.data(withJSONObject: it)])
        }
        accessibility(true)
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.windowScene = UIApplication.shared.connectedScenes.first as? UIWindowScene
        window.rootViewController = UIHostingController(rootView: MainTabView().environment(app))
        window.makeKeyAndVisible()
        self.window = window
        Self.beat = Date()
        Thread.detachNewThread {
            while let beat = Self.beat { // the hang never ends, and nothing else could end the test
                if Date().timeIntervalSince(beat) > 60 { fatalError("the app hangs") }
                Thread.sleep(forTimeInterval: 0.5)
            }
        }
        // How long the entry is decides where the reply stands on the screen. On an iPhone SE
        // the first to hang was 5 lines.
        for count in 4...6 {
            (lines, written) = (count, false)
            app.router.setPath([.thread(id: 45, awaitLLM: nil)], for: .reflect)
            await readFor(1.8)
            app.router.push(.thread(id: 70, awaitLLM: nil))
            await readFor(1.4)
            written = true
            app.router.pop()
            await readFor(1.6)
            app.router.popToRoot(.reflect)
            await readFor(0.7)
        }
    }
}
