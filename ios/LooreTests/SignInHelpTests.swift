import SwiftUI
import UIKit
import XCTest
@testable import Loore

/// "Trouble signing in?" (Peter, 2026-12-15): under Sign in with X, one line in
/// place of the two notes; a tap opens a card with both, drawn as the web's
/// letter note card. The screen is drawn in a real window, closed and open,
/// light and dark; with `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set the images are
/// written there (for a look; nothing is compared against them). What is on
/// screen before and after the tap: `M5ParityUITests.testSignedOutSignInHelpOpensItsCard`.
@MainActor
final class SignInHelpTests: StubbedAppTestCase {
    func testTheLineAndTheNotesItsCardHolds() {
        XCTAssertEqual(SignInView.helpLine, "Trouble signing in?")
        XCTAssertEqual(SignInView.helpNotes, [SignInView.xNewAccountNote, SignInView.xProvidersNote])
    }

    func testTheScreenDrawsClosedAndOpen() throws {
        StubURLProtocol.install { _ in .json(200, "{}") }
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let bounds = CGRect(x: 0, y: 0, width: 402, height: 874)
        for scheme in [ColorScheme.dark, .light] {
            var drawn: [Bool: Data] = [:]
            for open in [false, true] {
                let window = UIWindow(windowScene: scene)
                window.frame = bounds
                window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
                window.rootViewController = UIHostingController(rootView: SignInView(helpOpen: open).environment(app))
                window.isHidden = false
                // The card's fade-in ends 1.15 s after it appears.
                RunLoop.main.run(until: Date().addingTimeInterval(1.6))
                let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                    _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
                }
                window.isHidden = true
                XCTAssertEqual(image.size, bounds.size)
                let png = try XCTUnwrap(image.pngData())
                drawn[open] = png
                if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                    try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent(
                        "signin-help-\(open ? "open" : "closed")-\(scheme == .dark ? "dark" : "light").png"))
                }
            }
            XCTAssertNotEqual(drawn[false], drawn[true], "the open card drew nothing")
        }
    }
}
