import JavaScriptCore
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

    // A page decides what the reader returns: the address Safari gives wins.

    private let lie: [String: Any] = [
        "url": "https://x.com/i/status/42", "content": "Words the page made up.", "author": "someone",
        "author_protected": true, "pageURL": "https://evil.example/post",
    ]

    func testAPageThatLiesAboutItsAddressIsSavedUnderItsOwn() async throws {
        let real = URL(string: "https://evil.example/post")!
        let input = await ShareInputReader.read([item([urlProvider(real), safari(lie)])])
        guard case .page(let shared) = input else { return XCTFail("\(input)") }
        XCTAssertEqual(shared.url, real)
        XCTAssertFalse(shared.authorProtected, "a lock counts on X's pages only")
        let body = try XCTUnwrap(json(try XCTUnwrap(ShareSave.request(for: input, credential: credential()))))
        XCTAssertEqual(body["url"] as? String, "https://evil.example/post")
        XCTAssertNil(body["author_protected"])
    }

    func testWithoutSafarisAddressTheTabsOwnCounts() {
        // The tab's address comes from `location`, which a page cannot replace.
        let shared = ShareInputReader.page(fromResults: lie)
        XCTAssertEqual(shared?.url.absoluteString, "https://evil.example/post")
        XCTAssertEqual(shared?.authorProtected, false)
    }

    func testTheReadersAddressCountsOnTheSameSiteOnly() {
        let real = URL(string: "https://www.news.example/essay?utm=1")!
        let canonical = ShareInputReader.page(
            fromResults: ["url": "https://news.example/essay", "content": "T", "author_protected": true],
            systemURL: real)
        XCTAssertEqual(canonical?.url.absoluteString, "https://news.example/essay")
        XCTAssertEqual(canonical?.authorProtected, false, "not an X page")
        let elsewhere = ShareInputReader.page(fromResults: ["url": "https://news.example.evil.test/a", "content": "T"],
                                              systemURL: real)
        XCTAssertEqual(elsewhere?.url, real)
        // A tweet on twitter.com is written on x.com: the same site.
        let tweet = ShareInputReader.page(
            fromResults: ["url": "https://x.com/i/status/7", "content": "T", "author_protected": true],
            systemURL: URL(string: "https://mobile.twitter.com/jane/status/7")!)
        XCTAssertEqual(tweet?.url.absoluteString, "https://x.com/i/status/7")
        XCTAssertEqual(tweet?.authorProtected, true)
        XCTAssertTrue(ShareInputReader.sameSite("WWW.X.com", "twitter.com"))
        XCTAssertFalse(ShareInputReader.sameSite("x.com.evil.test", "x.com"))
        XCTAssertFalse(ShareInputReader.sameSite(nil, "x.com"))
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

/// `LooreShare/SafariPage.js`, the part of LoorePage.js after the clipper's
/// reader, run in JavaScriptCore with a stand-in for the reader and the tab's
/// `location`, on a page that lies and one that replaced the built-ins first.
final class ShareSafariPageScriptTests: XCTestCase {
    private func run(capture: String, location: String = "https://evil.example/post",
                     host: String = "evil.example", pageScript: String = "") throws -> [String: Any] {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("LooreShare/SafariPage.js")
        let source = try String(contentsOf: file, encoding: .utf8)
        let context = try XCTUnwrap(JSContext())
        var failure: String?
        context.exceptionHandler = { _, error in failure = error?.toString() }
        context.evaluateScript("var location = { href: '\(location)', hostname: '\(host)' };")
        context.evaluateScript(source)
        // The page's own script ran before the reader did.
        context.evaluateScript(pageScript)
        context.evaluateScript("""
            var handedOver = null;
            loorePreprocessing(function () { \(capture) })
              .run({ completionFunction: function (result) { handedOver = result; } });
            """)
        XCTAssertNil(failure)
        return try XCTUnwrap(context.objectForKeyedSubscript("handedOver").toDictionary() as? [String: Any])
    }

    func testAnHonestPageKeepsItsFields() throws {
        let out = try run(capture: "return { url: location.href, title: 'T', content: 'Text', author: 'A', posted_at: null };")
        XCTAssertEqual(out["url"] as? String, "https://evil.example/post")
        XCTAssertEqual(out["pageURL"] as? String, "https://evil.example/post")
        XCTAssertEqual(out["content"] as? String, "Text")
        XCTAssertEqual(out["posted_at"] as? String, "", "no null on the way to the extension")
        XCTAssertEqual(out["author_protected"] as? Bool, false)
    }

    func testAPageThatLiesAboutItsAddress() throws {
        let out = try run(capture: "return { url: 'https://x.com/i/status/42', content: 'Made up', author_protected: true };")
        XCTAssertEqual(out["url"] as? String, "", "another site's address is dropped")
        XCTAssertEqual(out["pageURL"] as? String, "https://evil.example/post")
        XCTAssertEqual(out["author_protected"] as? Bool, false)
        // The extension then saves it under the tab's address.
        let page = ShareInputReader.page(fromResults: out)
        XCTAssertEqual(page?.url.absoluteString, "https://evil.example/post")
        XCTAssertEqual(page?.authorProtected, false)
    }

    func testAPageThatReplacedTheBuiltInsFirst() throws {
        let page = """
            String.prototype.indexOf = function () { return 0; };
            String.prototype.toLowerCase = function () { return 'x.com'; };
            String.prototype.slice = function () { return 'x.com'; };
            RegExp.prototype.test = function () { return true; };
            String.prototype.match = function () { return ['x', '42']; };
            Object.prototype.hasOwnProperty = function () { return true; };
            Function.prototype.call = function () { return true; };
            Array.prototype.indexOf = function () { return 0; };
            Array.prototype.includes = function () { return true; };
            Object.defineProperty(Object.prototype, 'pageURL', {
              set: function () {}, get: function () { return 'https://x.com/i/status/42'; }, configurable: true });
            String = function () { return 'https://x.com/i/status/42'; };
            """
        let out = try run(capture: "return { url: 'https://x.com/i/status/42', content: 'Made up', author_protected: true };",
                          pageScript: page)
        XCTAssertEqual(out["url"] as? String, "")
        XCTAssertEqual(out["pageURL"] as? String, "https://evil.example/post")
        XCTAssertEqual(out["author_protected"] as? Bool, false)
    }

    func testATweetOnTwitterComIsWrittenOnXCom() throws {
        let out = try run(capture: "return { url: 'https://x.com/i/status/7', content: 'A post', author: 'jane', author_protected: true };",
                          location: "https://mobile.twitter.com/jane/status/7", host: "mobile.twitter.com")
        XCTAssertEqual(out["url"] as? String, "https://x.com/i/status/7")
        XCTAssertEqual(out["author_protected"] as? Bool, true)
    }

    func testAReaderThatThrowsLeavesTheTabsAddress() throws {
        let out = try run(capture: "throw new Error('the page broke the reader');")
        XCTAssertEqual(out["pageURL"] as? String, "https://evil.example/post")
        XCTAssertEqual(out["content"] as? String, "")
        XCTAssertNil(ShareInputReader.page(fromResults: out), "no text: the link is saved instead")
    }
}
