import XCTest
import SwiftUI
@testable import Loore

// "Add from other sources" moved from the References screen into the "+"
// sheet, collapsed, with "Choose a PDF" inside it, and the screen's intro into
// a "?" beside the title (Peter, 2026-12-16). The cards' state belongs to the
// screen (`ReferenceSourcesModel`): a fetch or sync goes on when the sheet
// closes, and what it comes to while the cards are not on screen is also said
// in a toast.

/// A thread-safe count, for stubs answered off the main thread.
private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var value = 0

    func next() -> Int {
        lock.lock()
        defer { lock.unlock() }
        value += 1
        return value
    }
}

/// The request's path, for stubs answered off the main thread.
private func stubPath(_ request: URLRequest) -> String { request.url?.path(percentEncoded: true) ?? "" }

private let noItems = #"{"items":[],"total":0,"has_more":false,"counts":{}}"#
private let connected = #"{"configured":true,"connected":true,"revoked":false,"handle":"seowriter","last_synced_at":"2026-12-15T09:00:00Z"}"#

/// Where the sheet opens and what the screen says.
@MainActor
final class ReferenceSourcesSheetTests: XCTestCase {
    func testThePlusOpensTheDisclosureCollapsedEveryTime() {
        let model = SaveLinkModel()
        model.openSheet()
        XCTAssertFalse(model.sourcesExpanded)
        XCTAssertNil(model.takeTarget())
        XCTAssertEqual(model.detent, .medium)
        model.toggleSources()
        XCTAssertTrue(model.sourcesExpanded)
        XCTAssertEqual(model.detent, .large, "expanding lifts the sheet to full height, where the cards fit")
        model.sheetOpen = false
        XCTAssertNil(model.sheetDismissed())
        model.openSheet()
        XCTAssertFalse(model.sourcesExpanded, "collapsed again at the next +")
        XCTAssertEqual(model.detent, .medium)

        // After an anchor opened it expanded, the + still opens it collapsed.
        model.sheetOpen = false
        _ = model.sheetDismissed()
        model.openSheet(at: .xBookmarks)
        model.sheetOpen = false
        _ = model.sheetDismissed()
        model.openSheet()
        XCTAssertFalse(model.sourcesExpanded)
        XCTAssertNil(model.takeTarget())
    }

    func testAnAnchorOpensTheDisclosureExpandedAtItsPartOnce() {
        let parts: [(String, SaveSheetTarget)] = [("sources", .sources), ("x-bookmarks", .xBookmarks),
                                                  ("clipper", .clipper), ("pdf", .pdf)]
        for (anchor, target) in parts {
            XCTAssertEqual(SaveSheetTarget.forAnchor(anchor), target, anchor)
            XCTAssertEqual(target.scrollID, anchor, "the part's id in the sheet")
            let model = SaveLinkModel(link: "https://example.com/half-typed")
            model.openSheet(at: target)
            XCTAssertTrue(model.sheetOpen)
            XCTAssertTrue(model.sourcesExpanded, anchor)
            XCTAssertEqual(model.detent, .large)
            XCTAssertEqual(model.link, "https://example.com/half-typed", "a link typed earlier stays")
            XCTAssertEqual(model.takeTarget(), target)
            XCTAssertNil(model.takeTarget(), "brought into view once")
        }
        XCTAssertNil(SaveSheetTarget.forAnchor(nil))
        XCTAssertNil(SaveSheetTarget.forAnchor(""))
        XCTAssertNil(SaveSheetTarget.forAnchor("link"), "the field is no anchor")
        XCTAssertNil(SaveSheetTarget.forAnchor("elsewhere"))
    }

    /// Every way into the cards still reaches them: Account's "References
    /// page", the X disconnected notices (old and new address), X's connect
    /// return, the clipper's and the PDF's anchors.
    func testTheLinksThatSendPeopleToTheCardsStillReachThem() {
        let env = AppEnvironment.production
        let links: [(String, SaveSheetTarget)] = [
            ("/references#sources", .sources),
            ("/references#x-bookmarks", .xBookmarks),
            ("/import#x-bookmarks", .xBookmarks),
            ("/references?x_connect=ok", .xBookmarks),
            ("/import?x_connect=failed", .xBookmarks),
            ("/references#clipper", .clipper),
            ("/references#pdf", .pdf),
            ("https://loore.org/references#x-bookmarks", .xBookmarks),
        ]
        for (link, target) in links {
            guard case .references(let anchor)? = AppRoute.parse(link, environment: env) else {
                XCTFail("not References: \(link)")
                continue
            }
            XCTAssertEqual(SaveSheetTarget.forAnchor(anchor), target, link)
        }
        guard case .references(let none)? = AppRoute.parse("/references", environment: env) else {
            return XCTFail("not References")
        }
        XCTAssertNil(SaveSheetTarget.forAnchor(none), "References alone opens no sheet")
    }

    /// "the sources below" is false once the section left the screen; both
    /// links open the sheet expanded, the first at the field, the second at
    /// the disclosure's row.
    func testTheEmptyScreenSendsBothLinksIntoTheExpandedSheet() throws {
        XCTAssertEqual(ReferencesView.emptyNoteText,
                       "Nothing saved yet. Save a link or a PDF, or add references from other sources.")
        XCTAssertEqual(ReferencesView.emptyNoteTarget(try XCTUnwrap(URL(string: "loore-app://save-reference"))), .link)
        XCTAssertEqual(ReferencesView.emptyNoteTarget(try XCTUnwrap(URL(string: "loore-app://reference-sources"))),
                       .sources)
        let model = SaveLinkModel()
        model.openSheet(at: .link)
        XCTAssertTrue(model.sourcesExpanded)
        XCTAssertNil(model.takeTarget()?.scrollID, "at the field, the top")
    }

    func testTheIntroIsTheInfoButtonsTextWordForWord() {
        XCTAssertEqual(ReferencesView.infoLabel, "What is a reference?")
        XCTAssertEqual(ReferencesView.titleInfo(isPresented: .constant(false)).label, "What is a reference?")
        XCTAssertEqual(ReferencesView.introLead + ReferencesView.introLink + ReferencesView.introTail,
                       "A reference is something written by someone else that you save here, such as a web page, "
                       + "a tweet or a PDF. You can read and search it next to your own writing (the search icon "
                       + "above), and it stays out of your profile. For your own writing, use the Import page.")
        XCTAssertEqual(SaveReferenceSheet.sourcesTitle, "Add from other sources")
    }

    /// The one change to a card's words, and the toast that replaces "below".
    func testTheCardsWords() {
        typealias Model = ReferenceSourcesModel
        XCTAssertEqual(Model.archiveFetching,
                       "Fetching in the background. The tweets appear in your references as they arrive.")
        XCTAssertFalse(Model.archiveFetching.contains("below"))
        XCTAssertEqual(Model.xRevokedLine, "X access was revoked — reconnect below.", "in the card, as before")
        XCTAssertEqual(Model.xRevokedToast,
                       "X access was revoked. To reconnect, press the plus and open Add from other sources.")
        XCTAssertEqual(Model.xSynced(created: 1), "Synced — 1 new bookmark.")
        XCTAssertEqual(Model.xSynced(created: 3), "Synced — 3 new bookmarks.")
        XCTAssertEqual(Model.xSynced(created: 0), "Synced — no new bookmarks.")
        XCTAssertEqual(Model.imported(created: 1, skipped: 0), "Imported 1 bookmark (0 already known).")
        XCTAssertEqual(Model.toastSeconds, 6)
    }
}

/// The cards' calls, run by the screen's model with no view: nothing a sheet
/// does can cancel them.
@MainActor
final class ReferenceSourcesModelTests: StubbedAppTestCase {
    private func waitUntil(_ condition: () -> Bool, timeout: TimeInterval = 5) async {
        let end = Date().addingTimeInterval(timeout)
        while !condition() && Date() < end {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
    }

    private var toastMessages: [String] { app.toasts.toasts.map(\.message) }

    private func model() -> ReferenceSourcesModel {
        let model = ReferenceSourcesModel()
        model.archivePollInterval = 5_000_000
        model.xPollInterval = 5_000_000
        return model
    }

    func testAnArchiveFetchSaysItInItsCardAndInAToastWhenTheCardsAreNotShown() async {
        StubURLProtocol.install { request in
            switch stubPath(request) {
            case "/api/external/community-archive/fetch": return .json(200, "{}")
            case "/api/external/items": return .json(200, noItems)
            case "/api/external/twitter/status": return .json(200, connected)
            default: return .json(404, #"{"error":"not found"}"#)
            }
        }
        let shown = model()
        shown.cardsShown = true
        shown.caUsername = " someone "
        shown.fetchCommunityArchive(app)
        await waitUntil { shown.caStatus != nil && !shown.busy }
        XCTAssertEqual(body(of: "POST /api/external/community-archive/fetch")?["username"] as? String, "someone")
        XCTAssertEqual(shown.caStatus,
                       "Fetching in the background. The tweets appear in your references as they arrive.")
        XCTAssertTrue(toastMessages.isEmpty, "the card says it")

        // The sheet closed (or the disclosure collapsed): a toast too, and the card keeps its line.
        let before = app.signals.referencesChanged
        let closed = model()
        closed.caUsername = "someone"
        closed.fetchCommunityArchive(app)
        await waitUntil { closed.caStatus != nil && !closed.busy }
        XCTAssertEqual(toastMessages,
                       ["Fetching in the background. The tweets appear in your references as they arrive."])
        XCTAssertEqual(closed.caStatus, ReferenceSourcesModel.archiveFetching)
        // The poll runs to its end and the list refetches.
        await waitUntil { app.signals.referencesChanged > before }
        XCTAssertGreaterThan(app.signals.referencesChanged, before)
    }

    func testAFailedArchiveFetchIsAToastWhileTheCardsAreNotShown() async {
        StubURLProtocol.install { request in
            stubPath(request) == "/api/external/community-archive/fetch"
                ? .json(400, #"{"error":"No such account in the Community Archive."}"#)
                : .json(200, noItems)
        }
        let closed = model()
        closed.caUsername = "nobody"
        closed.fetchCommunityArchive(app)
        await waitUntil { closed.caStatus != nil && !closed.busy }
        XCTAssertEqual(closed.caStatus, "No such account in the Community Archive.")
        XCTAssertEqual(toastMessages, ["No such account in the Community Archive."])
    }

    /// "Syncing…" while it runs (also when the sheet opens again), then the
    /// result in the card and, with the sheet closed, in a toast.
    func testASyncThatFinishesWhileTheSheetIsClosed() async {
        let statusCalls = Counter()
        StubURLProtocol.install { request in
            switch stubPath(request) {
            case "/api/external/twitter/sync": return .json(200, "{}")
            case "/api/external/items": return .json(200, noItems)
            case "/api/external/twitter/status":
                return statusCalls.next() < 3 ? .json(200, connected) : .json(200, """
                {"configured":true,"connected":true,"revoked":false,"handle":"seowriter",
                 "last_synced_at":"2026-12-16T09:00:00Z","last_sync_created":2}
                """)
            default: return .json(404, #"{"error":"not found"}"#)
            }
        }
        let sources = model()
        await sources.refresh(app)
        XCTAssertEqual(sources.xStatus?.connected, true)
        let before = app.signals.referencesChanged
        sources.syncX(app)
        XCTAssertTrue(sources.syncing, "the button says Syncing…")
        XCTAssertTrue(sources.busy)
        await waitUntil { !sources.syncing }
        XCTAssertEqual(sources.xSyncMessage, "Synced — 2 new bookmarks.")
        XCTAssertEqual(toastMessages, ["Synced — 2 new bookmarks."])
        XCTAssertFalse(sources.busy)
        XCTAssertGreaterThan(app.signals.referencesChanged, before, "the list refetches")
    }

    func testASyncThatFinishesWithTheCardsShownSaysItOnlyInTheCard() async {
        let statusCalls = Counter()
        StubURLProtocol.install { request in
            switch stubPath(request) {
            case "/api/external/twitter/sync": return .json(200, "{}")
            case "/api/external/items": return .json(200, noItems)
            case "/api/external/twitter/status":
                return statusCalls.next() < 2 ? .json(200, connected) : .json(200, """
                {"configured":true,"connected":true,"revoked":false,"handle":"seowriter",
                 "last_synced_at":"2026-12-16T09:00:00Z","last_sync_created":0}
                """)
            default: return .json(404, #"{"error":"not found"}"#)
            }
        }
        let sources = model()
        sources.cardsShown = true
        await sources.refresh(app)
        sources.syncX(app)
        await waitUntil { !sources.syncing }
        XCTAssertEqual(sources.xSyncMessage, "Synced — no new bookmarks.")
        XCTAssertTrue(toastMessages.isEmpty)
    }

    /// The card's line says "reconnect below"; the toast, where nothing is
    /// below, says where reconnecting is.
    func testRevokedAccessWhileTheSheetIsClosed() async {
        let statusCalls = Counter()
        StubURLProtocol.install { request in
            switch stubPath(request) {
            case "/api/external/twitter/sync": return .json(200, "{}")
            case "/api/external/items": return .json(200, noItems)
            case "/api/external/twitter/status":
                return statusCalls.next() < 2 ? .json(200, connected)
                    : .json(200, #"{"configured":true,"connected":false,"revoked":true,"handle":"seowriter"}"#)
            default: return .json(404, #"{"error":"not found"}"#)
            }
        }
        let sources = model()
        await sources.refresh(app)
        sources.syncX(app)
        await waitUntil { !sources.syncing }
        XCTAssertEqual(sources.xSyncMessage, "X access was revoked — reconnect below.")
        XCTAssertEqual(toastMessages,
                       ["X access was revoked. To reconnect, press the plus and open Add from other sources."])
    }

    func testAFailedSyncIsAToastWhileTheSheetIsClosed() async {
        StubURLProtocol.install { request in
            stubPath(request) == "/api/external/twitter/sync"
                ? .json(400, #"{"error":"A sync ran a minute ago. Try again later."}"#)
                : .json(200, connected)
        }
        let sources = model()
        sources.syncX(app)
        await waitUntil { !sources.syncing }
        XCTAssertEqual(sources.xSyncMessage, "A sync ran a minute ago. Try again later.")
        XCTAssertEqual(toastMessages, ["A sync ran a minute ago. Try again later."])
        XCTAssertFalse(sources.busy)
    }

    func testABookmarksFileImportedWhileTheSheetIsClosed() async throws {
        StubURLProtocol.install { request in
            switch stubPath(request) {
            case "/api/external/bookmarks/import": return .json(200, #"{"created":3,"skipped":1}"#)
            case "/api/external/items": return .json(200, noItems)
            default: return .json(200, connected)
            }
        }
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("bookmarks-\(UUID().uuidString).json")
        try Data(#"[{"id":"1","text":"a"}]"#.utf8).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        let sources = model()
        sources.importBookmarks(file, app: app)
        XCTAssertTrue(sources.importingJSON)
        await waitUntil { !sources.importingJSON }
        XCTAssertEqual((body(of: "POST /api/external/bookmarks/import")?["bookmarks"] as? [Any])?.count, 1,
                       "a bare array is sent as {bookmarks: […]}")
        XCTAssertEqual(sources.importMessage, "Imported 3 bookmarks (1 already known).")
        XCTAssertEqual(toastMessages, ["Imported 3 bookmarks (1 already known)."])
    }

    /// The new token waits in the model, so its dialog survives the sheet
    /// closing (the screen shows it then); it is no toast.
    func testANewTokenWaitsForItsDialogAndAFailureIsAToast() async {
        let creates = Counter()
        StubURLProtocol.install { request in
            if request.httpMethod == "POST" {
                return creates.next() == 1
                    ? .json(201, #"{"id":7,"name":"Chrome clipper","prefix":"abcd","token":"loore_abcd_secret"}"#)
                    : .json(400, #"{"error":"You have five tokens. Revoke one first."}"#)
            }
            return .json(200, #"{"tokens":[{"id":7,"name":"Chrome clipper","prefix":"abcd"}]}"#)
        }
        let sources = model()
        sources.createToken(app)
        await waitUntil { sources.newToken != nil && !sources.busy }
        XCTAssertEqual(sources.newToken, "loore_abcd_secret")
        XCTAssertEqual(sources.tokens.map(\.id), [7])
        XCTAssertTrue(toastMessages.isEmpty)
        sources.closeNewToken()
        XCTAssertNil(sources.newToken)

        sources.createToken(app)
        await waitUntil { sources.tokenMessage != nil && !sources.busy }
        XCTAssertEqual(toastMessages, ["You have five tokens. Revoke one first."])
    }

    /// What the sheet presented over itself goes with it; the state of the
    /// cards stays.
    func testClosingTheSheetKeepsTheCardsState() {
        let sources = model()
        sources.caUsername = "someone"
        sources.connectingX = true
        sources.pickingJSON = true
        sources.sheetClosed()
        XCTAssertFalse(sources.connectingX)
        XCTAssertFalse(sources.pickingJSON)
        XCTAssertEqual(sources.caUsername, "someone")
    }
}
