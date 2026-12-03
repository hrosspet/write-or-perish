import XCTest
import SwiftUI
@testable import Loore

/// Glean's sources drawn (NEWS_GLEAN_V1): the home card's row of sources keeps
/// the card about as tall as before, and the article pick card, the list of
/// sources and the window lines are drawn in a real window. With
/// `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set the images are written there (for a look;
/// nothing is compared against them).
@MainActor
final class GleanSourcesRenderingTests: StubbedAppTestCase {
    private let sources = [GleanSourceRow(key: "people"), GleanSourceRow(key: "news"), GleanSourceRow(key: "world_risks")]

    private func cardHeight(sources: [GleanSourceRow], width: CGFloat) -> CGFloat {
        let card = PurposeCard(purpose: .glean, store: defaults, sources: sources, source: "news") { _ in }
        return UIHostingController(rootView: card).sizeThatFits(in: CGSize(width: width, height: .infinity)).height
    }

    /// The row takes most of the card's bottom padding: the web's card grows by
    /// about 12 px. Heuristic: at most 16 pt taller on a phone.
    func testTheGleanCardIsOnlyALittleTallerWithItsSources() {
        for width in [343.0, 402.0] {
            let plain = cardHeight(sources: [], width: width)
            let withRow = cardHeight(sources: sources, width: width)
            XCTAssertGreaterThan(withRow, plain, "the row is there (\(width) pt)")
            XCTAssertLessThanOrEqual(withRow - plain, 16, "\(plain) → \(withRow) at \(width) pt")
        }
        let one = cardHeight(sources: [GleanSourceRow(key: "news")], width: 343)
        XCTAssertEqual(one, cardHeight(sources: [], width: 343), "one source: the card as it was")
    }

    func testThePiecesDraw() throws {
        let user = try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"glean_enabled":true,
         "glean_sources":[{"key":"people","name":"People"},{"key":"news","name":"News"},
                          {"key":"world_risks","name":"World risks"}],"glean_source":"news"}
        """)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
        let article = try decode(ResolvedQuotes.QuotedExternal.self, #"""
            {"id": 51, "content": "The bridge over the river reopens after two years of work on its piers.",
             "source": "news_pick", "title": "A bridge reopens", "author_name": "The Daily Example",
             "url": "https://www.example.org/bridge", "user_id": 5, "posted_at": "2026-12-03T06:00:00Z",
             "recommendation_kind": "news", "saved": false,
             "loore_read": {"mode": "description", "chars": 210,
                            "reason": "this site does not allow programs to read its pages"}}
            """#)
        let risk = try decode(ResolvedQuotes.QuotedExternal.self, #"""
            {"id": 52, "content": "Sentinel's summary of the item.", "source": "world_risk_pick",
             "title": "A glacier lake rises", "author_name": "Example Wire", "url": "https://wire.example/lake",
             "user_id": 5, "recommendation_kind": "risk", "saved": true,
             "loore_read": {"mode": "summary", "chars": 31, "via": "Sentinel",
                            "discussion_url": "https://forum.example/t/1", "site": "https://sentinel.example"}}
            """#)
        let view = ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                PurposeCard(purpose: .glean, store: defaults, sources: sources, source: "news") { _ in }
                GleanSourceList(sources: sources, selected: "news",
                                waiting: ["people": "1,240 tweets, last day", "news": "635 articles, last day"]) { _ in }
                NewsWindowLine(window: NewsWindow(articles: 600, steps: 2, step1: "score", shortlisted: 120, sent: 120,
                                                  withText: 80, descriptionOnly: 40))
                WorldRisksWindowLine(window: NewsWindow(articles: 410, shortlisted: 90, sent: 90,
                                                        digestDate: "2026-12-02", via: "Sentinel",
                                                        site: "https://sentinel.example"))
                ExternalQuoteBubble(quote: article, nodeId: 32)
                ExternalQuoteBubble(quote: risk, nodeId: 33)
            }
            .padding(16)
        }
        .background(LooreColor.bgDeep)
        .environment(app)

        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let bounds = CGRect(x: 0, y: 0, width: 402, height: 1500)
        for scheme in [ColorScheme.dark, .light] {
            let window = UIWindow(windowScene: scene)
            window.frame = bounds
            window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
            window.rootViewController = UIHostingController(rootView: view)
            window.isHidden = false
            RunLoop.main.run(until: Date().addingTimeInterval(0.5))
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            window.isHidden = true
            XCTAssertEqual(image.size, bounds.size)
            if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                try image.pngData()?.write(to: URL(fileURLWithPath: dir)
                    .appendingPathComponent("glean-sources-\(scheme == .dark ? "dark" : "light").png"))
            }
        }
    }
}
