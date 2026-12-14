import XCTest
@testable import Loore

/// The Log and References share the web's two-part header "Log | References"
/// (web `RecordsHeader`, Peter, 2026-12-14): the names in a fixed order, the
/// other one switching to it; References stays in More, as it stays in the
/// web's "…" menu.
@MainActor
final class RecordsHeaderTests: XCTestCase {
    private let env = AppEnvironment.production

    func testTheNamesAndLabelsAreTheWebs() {
        XCTAssertEqual(RecordsPage.allCases.map(\.name), ["Log", "References"], "the Log first, on both pages")
        XCTAssertEqual(RecordsPage.log.searchLabel, "Search your entries")
        XCTAssertEqual(RecordsPage.references.searchLabel, "Search your references")
        XCTAssertEqual(RecordsPage.log.addLabel, "Write new entry")
        XCTAssertEqual(RecordsPage.references.addLabel, "Save a reference")
    }

    func testInTheLogTabTheHeaderSwitchesThePageInPlace() {
        let router = Router()
        router.selectedTab = .log
        router.paths[.log] = []
        router.switchRecords(to: .references, inLogTab: true)
        XCTAssertEqual(router.records, .references)
        XCTAssertEqual(router.path(for: .log), [], "no page pushed, no Back")
        router.switchRecords(to: .log, inLogTab: true)
        XCTAssertEqual(router.records, .log)
        XCTAssertEqual(router.selectedTab, .log)
    }

    func testReferencesFromMoreOpensTheLogTabAtTheLog() {
        let router = Router()
        router.records = .references
        router.paths[.log] = [.thread(id: 5, awaitLLM: nil)]
        router.open(.references(anchor: nil), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .more, "References stays reachable from More")
        XCTAssertEqual(router.path(for: .more), [.references(anchor: nil)])
        router.switchRecords(to: .log, inLogTab: false)
        XCTAssertEqual(router.selectedTab, .log)
        XCTAssertEqual(router.records, .log)
        XCTAssertEqual(router.path(for: .log), [])
        XCTAssertEqual(router.path(for: .more), [.references(anchor: nil)], "More keeps its screens")
    }

    /// Review of PR 912: a reference opened from the Log tab's References page (a
    /// card, the Save sheet, a search result: all `open(.reference)`) stays in
    /// the Log tab, and "All references" or a delete returns to that list.
    func testAReferenceFromTheLogTabsReferencesOpensInTheLogTab() {
        let router = Router()
        router.selectedTab = .log
        router.records = .references
        router.open(.reference(id: 3), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .log)
        XCTAssertEqual(router.path(for: .log), [.reference(id: 3)])
        XCTAssertEqual(router.path(for: .more), [])
        XCTAssertTrue(router.popToReferencesList())
        XCTAssertEqual(router.path(for: .log), [], "back at the list, the tab's root")
        XCTAssertEqual(router.records, .references)
    }

    func testAReferenceFromMoreOrTheLogPageOpensInMoreAsBefore() {
        let router = Router()
        router.open(.references(anchor: nil), environment: env, commonsAvailable: false)
        router.open(.reference(id: 3), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .more)
        XCTAssertEqual(router.path(for: .more), [.references(anchor: nil), .reference(id: 3)])
        XCTAssertTrue(router.popToReferencesList())
        XCTAssertEqual(router.path(for: .more), [.references(anchor: nil)])

        // The Log tab showing the Log: a reference opened there goes to More.
        router.paths[.more] = []
        router.selectedTab = .log
        router.records = .log
        router.open(.reference(id: 4), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .more)
        XCTAssertFalse(router.popToReferencesList(), "no list under it")
    }

    func testOpeningTheLogShowsTheLog() {
        let router = Router()
        router.records = .references
        router.open(.log, environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .log)
        XCTAssertEqual(router.records, .log)
        router.records = .references
        router.reset()
        XCTAssertEqual(router.records, .log)
    }
}
