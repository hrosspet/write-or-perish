import UniformTypeIdentifiers
import XCTest
@testable import Loore

// "Loore" in the share sheet, from Safari (A.171): the page as the person sees
// it, read by LoorePage.js (the Chrome clipper's reader), goes to the
// clipper's route; the link goes to Save a link when there is no text or
// Loore would not take the page as it is.

private let page = URL(string: "https://news.example/essay?x=1")!

private func item(_ providers: [NSItemProvider]) -> NSExtensionItem {
    let item = NSExtensionItem()
    item.attachments = providers
    return item
}

private func urlProvider(_ url: URL) -> NSItemProvider {
    NSItemProvider(item: url as NSURL, typeIdentifier: UTType.url.identifier)
}

/// Safari: the property list it attaches after running LoorePage.js.
private func safari(_ results: [String: Any]) -> NSItemProvider {
    let list = [NSExtensionJavaScriptPreprocessingResultsKey: results] as NSDictionary
    return NSItemProvider(item: list, typeIdentifier: UTType.propertyList.identifier)
}

private func credential() -> ShareCredential {
    ShareCredential(token: "loore_abc", server: "https://loore.org", account: 5,
                    expiresAt: Date().addingTimeInterval(30 * 86400))
}

private func json(_ request: URLRequest) -> [String: Any]? {
    request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
}

final class ShareSafariPageReaderTests: XCTestCase {
    private let essay: [String: Any] = [
        "url": "https://news.example/essay?x=1", "title": "The essay", "content": "The text, as read.",
        "author": "Jane Writer", "posted_at": "2026-11-02T08:00:00Z", "pageURL": "https://news.example/essay?x=1",
    ]

    func testSafarisPageWinsOverItsLink() async {
        let input = await ShareInputReader.read([item([urlProvider(page), safari(essay)])])
        XCTAssertEqual(input, .page(SharedPage(url: page, title: "The essay", content: "The text, as read.",
                                               author: "Jane Writer", postedAt: "2026-11-02T08:00:00Z")))
        XCTAssertEqual(input.link, page)
    }

    func testATweetReadInSafari() async {
        let tweet: [String: Any] = ["url": "https://x.com/i/status/123", "content": "A post.", "author": "jane",
                                    "author_protected": true, "pageURL": "https://x.com/jane/status/123?s=20"]
        let input = await ShareInputReader.read([item([safari(tweet)])])
        guard case .page(let shared) = input else { return XCTFail("\(input)") }
        XCTAssertEqual(shared.url.absoluteString, "https://x.com/i/status/123")
        XCTAssertTrue(shared.authorProtected)
        XCTAssertNil(shared.title)
    }

    func testAPageWithoutTextIsSavedAsItsLink() async {
        var empty = essay
        empty["content"] = "  \n"
        let withURL = await ShareInputReader.read([item([safari(empty), urlProvider(page)])])
        XCTAssertEqual(withURL, .link(page))
        // The reader failed and Safari sent no URL: the tab's address.
        let alone = await ShareInputReader.read([item([safari(["pageURL": "https://news.example/essay?x=1"])])])
        XCTAssertEqual(alone, .link(page))
    }

    func testAPageThatIsNotOnTheWebIsNotSent() {
        XCTAssertNil(ShareInputReader.page(fromResults: ["url": "file:///tmp/a.html", "content": "Text"]))
        XCTAssertNil(ShareInputReader.page(fromResults: ["url": "https://e.example/a"]))
        XCTAssertNotNil(ShareInputReader.page(fromResults: ["pageURL": "https://e.example/a", "content": "Text"]))
    }

    func testSafarisPageGoesToTheClippersRoute() throws {
        let shared = SharedPage(url: page, title: " The essay ", content: "The text, as read.", author: "",
                                postedAt: "2026-11-02T08:00:00Z", authorProtected: true)
        let request = try XCTUnwrap(ShareSave.request(for: .page(shared), credential: credential()))
        XCTAssertEqual(request.url?.absoluteString, "https://loore.org/api/external/clip")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer loore_abc")
        let body = try XCTUnwrap(json(request))
        XCTAssertEqual(body["url"] as? String, "https://news.example/essay?x=1")
        XCTAssertEqual(body["content"] as? String, "The text, as read.")
        XCTAssertEqual(body["title"] as? String, "The essay")
        XCTAssertNil(body["author"], "an empty author is left out")
        XCTAssertEqual(body["posted_at"] as? String, "2026-11-02T08:00:00Z")
        XCTAssertEqual(body["author_protected"] as? Bool, true)
        let plain = try XCTUnwrap(ShareSave.request(for: .page(SharedPage(url: page, content: "T")),
                                                    credential: credential()))
        XCTAssertNil(json(plain)?["author_protected"], "absent means unknown, never public")
    }
}

@MainActor
final class ShareSafariPageSenderTests: XCTestCase {
    private var storage: InMemoryShareCredentialStorage!
    private var sender: ShareSender!
    private let shared = SharedPage(url: page, title: "The essay", content: "The text, as read.")

    override func setUp() async throws {
        StubURLProtocol.reset()
        storage = InMemoryShareCredentialStorage(credential())
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubURLProtocol.self]
        sender = ShareSender(storage: storage, session: URLSession(configuration: config))
    }

    override func tearDown() async throws {
        StubURLProtocol.reset()
    }

    func testSafarisPageIsSavedAsTheClipperSavesIt() async {
        StubURLProtocol.install { _ in .json(201, #"{"created":true,"source":"web_clip","truncated":false}"#) }
        let outcome = await sender.save(.page(shared), with: credential())
        XCTAssertEqual(outcome, .saved(textMissing: false, tweet: false))
        XCTAssertEqual(StubURLProtocol.requests.map { $0.url?.path }, ["/api/external/clip"])
    }

    func testAPageLooreWouldNotTakeIsSavedAsItsLink() async {
        for status in [400, 413, 500, 502] {
            StubURLProtocol.reset()
            StubURLProtocol.install { request in
                request.url?.path == "/api/external/clip"
                    ? .json(status, #"{"error":"content is required"}"#)
                    : .json(201, #"{"created":true,"source":"web_clip","text_missing":false}"#)
            }
            let outcome = await sender.save(.page(shared), with: credential())
            XCTAssertEqual(outcome, .saved(textMissing: false, tweet: false), "\(status)")
            XCTAssertEqual(StubURLProtocol.requests.map { $0.url?.path },
                           ["/api/external/clip", "/api/external/save-link"], "\(status)")
            XCTAssertEqual(json(StubURLProtocol.requests[1]) as? [String: String], ["url": page.absoluteString])
        }
    }

    func testARefusalOfThePageIsNotTriedAgain() async {
        for (status, outcome) in [(401, ShareOutcome.signedOut), (402, .noSubscription),
                                  (429, .refused("You saved many pages today. Please try again tomorrow."))] {
            StubURLProtocol.reset()
            storage.save(credential())
            StubURLProtocol.install { _ in .json(status, #"{"error":"You saved many pages today. Please try again tomorrow"}"#) }
            let result = await sender.save(.page(shared), with: credential())
            XCTAssertEqual(result, outcome, "\(status)")
            XCTAssertEqual(StubURLProtocol.requests.count, 1, "\(status)")
        }
    }
}
