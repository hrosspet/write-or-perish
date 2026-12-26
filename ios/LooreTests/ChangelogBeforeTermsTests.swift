import XCTest
@testable import Loore

/// A.226 (Peter, 2026-12-21; the web's `useSessionUpdates`): an account whose
/// terms are not current gets its unread changelog sections first, in the
/// Updates sheet over the Terms screen, which is still there when the sheet
/// closes. Only the changelog before the terms; notifications and polls after
/// them. A section shown before the terms is not shown again after them in the
/// same launch. No unread section: the Terms screen alone, as before.
@MainActor
final class ChangelogBeforeTermsTests: StubbedAppTestCase {
    private static func dashboard(terms: Bool, approved: Bool, blocked: Bool) -> String {
        """
        {"user":{"id":5,"username":"seowriter","approved":\(approved),"terms_up_to_date":\(terms),
         "account_blocked":\(blocked),"plan":"alpha","craft_mode":false,"timezone":"UTC"}}
        """
    }

    private static let section = #"""
    {"id": "beta-starts", "title": "Loore enters its Beta", "date": "2026-12-21", "body": "Why new terms follow."}
    """#
    private static let everything = #"""
    {"changelog": [\#(section)],
     "notifications": [{"id": 7, "type": "profile_ready", "title": "Profile updated"}],
     "polls": [{"id": 3, "question": "A question for you"}]}
    """#

    /// The server as it is: before the terms only the changelog
    /// (routes/updates.py), after them everything still unread.
    private func serve(changelog: Bool = true, approved: Bool = true, blocked: Bool = false) {
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            let accepted = StubURLProtocol.requests.contains { $0.url?.path == "/api/terms/accept" }
            if path.hasPrefix("/api/dashboard") {
                return .json(200, Self.dashboard(terms: accepted, approved: approved, blocked: blocked))
            }
            if path == "/api/terms/accept" { return .json(200, #"{"message":"ok"}"#) }
            if path == "/api/updates" {
                let sections = changelog ? "[\(Self.section)]" : "[]"
                if !accepted { return .json(200, #"{"changelog": \#(sections), "notifications": [], "polls": []}"#) }
                return .json(200, changelog ? Self.everything
                             : #"{"changelog": [], "notifications": [{"id": 7, "type": "profile_ready", "title": "Profile updated"}], "polls": []}"#)
            }
            return .json(200, "{}")
        }
    }

    private var updatesAsked: Int { calls.filter { $0 == "GET /api/updates" }.count }

    private func eventually(_ condition: @escaping () -> Bool) async -> Bool {
        for _ in 0..<40 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    func testTheChangelogFirstOverTheTermsThenTheTerms() async throws {
        serve()
        await app.loadUser()
        XCTAssertTrue(app.needsTerms)
        let shown = await eventually { self.app.pendingUpdates != nil }
        XCTAssertTrue(shown)
        XCTAssertTrue(app.updatesBeforeTerms)
        XCTAssertTrue(RootView.showsUpdates(app))
        XCTAssertEqual(app.pendingUpdates?.changelog.map(\.id), ["beta-starts"])
        XCTAssertEqual(app.pendingUpdates?.notifications.count, 0)
        XCTAssertEqual(app.pendingUpdates?.polls.count, 0)

        // Closed, however: the Terms screen, still there.
        app.updatesClosed()
        XCTAssertFalse(RootView.showsUpdates(app))
        XCTAssertTrue(app.needsTerms)
        XCTAssertEqual(updatesAsked, 1)

        // After the terms: the rest, without the section shown before them.
        try await app.acceptTerms()
        XCTAssertFalse(app.needsTerms)
        let rest = await eventually { self.app.pendingUpdates != nil }
        XCTAssertTrue(rest)
        XCTAssertFalse(app.updatesBeforeTerms)
        XCTAssertEqual(app.pendingUpdates?.changelog.count, 0)
        XCTAssertEqual(app.pendingUpdates?.notifications.map(\.title), ["Profile updated"])
        XCTAssertEqual(app.pendingUpdates?.polls.map(\.question), ["A question for you"])
        XCTAssertTrue(RootView.showsUpdates(app))
    }

    func testAskedOncePerLaunchBeforeTheTerms() async {
        serve()
        await app.loadUser()
        _ = await eventually { self.app.pendingUpdates != nil }
        app.updatesClosed()
        await app.loadUser()
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(updatesAsked, 1)
        XCTAssertNil(app.pendingUpdates)
    }

    func testNoUnreadSectionTheTermsAloneAsBefore() async {
        serve(changelog: false)
        await app.loadUser()
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(updatesAsked, 1)
        XCTAssertNil(app.pendingUpdates)
        XCTAssertFalse(RootView.showsUpdates(app))
        XCTAssertTrue(app.needsTerms)
    }

    func testABlockedAccountIsNotAsked() async {
        serve(blocked: true)
        await app.loadUser()
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(updatesAsked, 0)
        XCTAssertNil(app.pendingUpdates)
    }

    func testAnAccountNotApprovedIsNotAsked() async {
        serve(approved: false)
        await app.loadUser()
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(updatesAsked, 0)
        XCTAssertNil(app.pendingUpdates)
    }
}
