import UniformTypeIdentifiers
import XCTest
@testable import Loore

// "Loore" in the share sheet (A.171): what the extension reads from the share
// sheet's items, the request it sends, the sentence it says for each answer,
// one share from end to end, and the app's side, which asks Loore for the
// saving-only token while signed in and ends or forgets it at sign-out.

private let server = "https://loore.org"
private let page = URL(string: "https://news.example/essay?x=1")!

private func item(_ providers: [NSItemProvider], text: String? = nil) -> NSExtensionItem {
    let item = NSExtensionItem()
    item.attachments = providers
    if let text { item.attributedContentText = NSAttributedString(string: text) }
    return item
}

private func urlProvider(_ url: URL) -> NSItemProvider {
    NSItemProvider(item: url as NSURL, typeIdentifier: UTType.url.identifier)
}

private func textProvider(_ text: String) -> NSItemProvider {
    NSItemProvider(item: text as NSString, typeIdentifier: UTType.plainText.identifier)
}

private func credential(token: String = "loore_abc", server: String = server, account: Int = 5,
                        expiresAt: Date? = Date().addingTimeInterval(30 * 86400)) -> ShareCredential {
    ShareCredential(token: token, server: server, account: account, expiresAt: expiresAt)
}

private func json(_ request: URLRequest) -> [String: Any]? {
    request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
}

// MARK: - The share sheet's items

final class ShareInputReaderTests: XCTestCase {
    func testALinkFromAnyApp() async {
        let input = await ShareInputReader.read([item([urlProvider(page)])])
        XCTAssertEqual(input, .link(page))
    }

    func testTheAttachedLinkWinsOverText() async {
        let input = await ShareInputReader.read([item([textProvider("See https://other.example/a"), urlProvider(page)])])
        XCTAssertEqual(input, .link(page))
    }

    func testAFileIsNotALink() async {
        let file = URL(fileURLWithPath: "/tmp/notes.pdf")
        let input = await ShareInputReader.read([item([urlProvider(file)])])
        XCTAssertEqual(input, .nothing)
    }

    func testTheLinkInSharedText() async {
        let input = await ShareInputReader.read([item([textProvider("Worth reading: https://news.example/essay?x=1.")])])
        XCTAssertEqual(input, .link(page))
        let none = await ShareInputReader.read([item([textProvider("Just some words, no link.")])])
        XCTAssertEqual(none, .nothing)
    }

    func testTheLinkInTheItemsOwnText() async {
        let input = await ShareInputReader.read([item([], text: "(https://news.example/essay?x=1)")])
        XCTAssertEqual(input, .link(page))
    }

    func testNothingShared() async {
        let input = await ShareInputReader.read([])
        XCTAssertEqual(input, .nothing)
        XCTAssertNil(input.link)
    }

    func testOnlyWebLinks() {
        XCTAssertNotNil(ShareInputReader.webLink(URL(string: "http://example.com/a")!))
        XCTAssertNotNil(ShareInputReader.webLink(URL(string: "HTTPS://example.com")!))
        XCTAssertNil(ShareInputReader.webLink(URL(string: "mailto:a@example.com")!))
        XCTAssertNil(ShareInputReader.webLink(URL(string: "loore://")!))
        XCTAssertNil(ShareInputReader.webLink(URL(string: "https://")!))
        XCTAssertEqual(ShareInputReader.link(in: "a https://e.example/x), b")?.absoluteString, "https://e.example/x")
        XCTAssertEqual(ShareInputReader.link(in: "\"https://e.example/q?a=1&b=2\"")?.absoluteString,
                       "https://e.example/q?a=1&b=2")
        XCTAssertNil(ShareInputReader.link(in: "ftp://e.example/x"))
    }
}

// MARK: - The request

final class ShareRequestTests: XCTestCase {
    func testALinkGoesToSaveALinkWithTheToken() throws {
        let request = try XCTUnwrap(ShareSave.request(for: .link(page), credential: credential()))
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.absoluteString, "https://loore.org/api/external/save-link")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer loore_abc")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertFalse(request.httpShouldHandleCookies)
        XCTAssertEqual(json(request) as? [String: String], ["url": "https://news.example/essay?x=1"])
        XCTAssertEqual(request.timeoutInterval, ShareSave.timeout)
    }

    func testItGoesToTheServerThatIssuedTheToken() throws {
        let local = credential(server: "http://127.0.0.1:5010")
        let request = try XCTUnwrap(ShareSave.request(for: .link(page), credential: local))
        XCTAssertEqual(request.url?.absoluteString, "http://127.0.0.1:5010/api/external/save-link")
    }

    func testNothingIsSentWithoutALinkOrAServer() {
        XCTAssertNil(ShareSave.request(for: .nothing, credential: credential()))
        XCTAssertNil(ShareSave.request(for: .link(page), credential: credential(server: "loore.org")))
        XCTAssertNil(ShareSave.request(for: .link(page), credential: credential(server: "ftp://loore.org")))
    }

    func testTheExtensionsSessionKeepsNothing() {
        let config = ShareSave.makeSession().configuration
        XCTAssertFalse(config.httpShouldSetCookies)
        XCTAssertEqual(config.httpCookieAcceptPolicy, .never)
        XCTAssertNil(config.urlCache)
    }
}

// MARK: - What the sheet says

final class ShareOutcomeTests: XCTestCase {
    private func outcome(_ status: Int, _ body: String) -> ShareOutcome {
        ShareOutcome.of(status: status, body: Data(body.utf8))
    }

    func testSaved() {
        let saved = outcome(201, #"{"created":true,"source":"web_clip","truncated":false,"text_missing":false}"#)
        XCTAssertEqual(saved, .saved(textMissing: false, tweet: false))
        XCTAssertTrue(saved.isSaved)
        XCTAssertFalse(saved.offersOpenLoore)
        XCTAssertEqual(saved.headline, "Saved to References")
        XCTAssertNil(saved.sentence)
    }

    func testSavedWithoutItsText() {
        let page = outcome(201, #"{"created":true,"source":"web_clip","text_missing":true}"#)
        XCTAssertEqual(page.headline, "Saved to References")
        XCTAssertEqual(page.sentence,
                       "Loore could not read this page, so it kept the link. Open it in References to paste the text.")
        let tweet = outcome(201, #"{"created":true,"source":"twitter_bookmark","text_missing":true}"#)
        XCTAssertEqual(tweet, .saved(textMissing: true, tweet: true))
        XCTAssertEqual(tweet.sentence,
                       "Loore could not read this tweet, so it kept the link. Open it in References to paste the text.")
    }

    func testSavedBefore() {
        let known = outcome(200, #"{"created":false,"updated":false,"source":"web_clip","text_missing":false}"#)
        XCTAssertEqual(known, .alreadySaved(textFilledIn: false, textMissing: false, tweet: false))
        XCTAssertTrue(known.isSaved)
        XCTAssertEqual(known.headline, "Already in your References")
        XCTAssertNil(known.sentence)
        let filled = outcome(200, #"{"created":false,"updated":true,"source":"web_clip","text_missing":false}"#)
        XCTAssertEqual(filled.sentence, "The text is in now.")
    }

    func testSignedOutOffersLoore() {
        for answer in [outcome(401, #"{"error":"invalid_token"}"#), outcome(401, ""), outcome(403, "{}")] {
            XCTAssertEqual(answer, .signedOut)
            XCTAssertFalse(answer.isSaved)
            XCTAssertTrue(answer.offersOpenLoore)
            XCTAssertEqual(answer.headline, "Not saved")
            XCTAssertEqual(answer.sentence,
                           "Loore on this iPhone isn't signed in for sharing. Open Loore, sign in if it asks, then share again.")
        }
    }

    func testExternalReferencesOffSaysSoAndIsNotASignOut() {
        // Loore refuses every token while the account has External
        // references off (A.177): its own sentence, no sign-in to repeat.
        let off = outcome(403, #"{"code":"external_references_off","error":"External references are switched off in your Loore account. Turn them on in Account to save pages."}"#)
        XCTAssertEqual(off, .refused("External references are switched off in your Loore account. Turn them on in Account to save pages."))
        XCTAssertFalse(off.isSaved)
        XCTAssertEqual(off.headline, "Not saved")
        XCTAssertEqual(outcome(403, #"{"code":"external_references_off"}"#),
                       .refused(ShareOutcome.externalReferencesOffSentence))
    }

    func testNoSubscription() {
        let answer = outcome(402, #"{"error":"no_subscription","message":"This account has no active subscription yet."}"#)
        XCTAssertEqual(answer, .noSubscription)
        XCTAssertTrue(answer.offersOpenLoore)
        XCTAssertEqual(answer.sentence,
                       "Loore can't save this while the account has no subscription. Open Loore to see why.")
    }

    func testLooresOwnWordsForARefusal() {
        let notALink = outcome(400, #"{"error":"That is not a link Loore can open","code":"not_a_link"}"#)
        XCTAssertEqual(notALink, .refused("That is not a link Loore can open."))
        XCTAssertFalse(notALink.offersOpenLoore)
        let limit = outcome(429, #"{"error":"You saved many links in the last hour. Try again later.","code":"too_many_saves"}"#)
        XCTAssertEqual(limit.sentence, "You saved many links in the last hour. Try again later.")
        XCTAssertEqual(outcome(400, #"{"error":"content is required"}"#), .refused("content is required."))
        // A code is not a sentence.
        XCTAssertEqual(outcome(400, #"{"error":"bad_request"}"#), .refused("Loore could not save this link."))
        XCTAssertEqual(outcome(503, "<html>Bad gateway</html>"), .failed)
        XCTAssertEqual(outcome(503, #"{"error":"Loore is reading many links right now. Try again in a minute.","code":"busy"}"#),
                       .refused("Loore is reading many links right now. Try again in a minute."))
    }

    func testFailures() {
        XCTAssertEqual(outcome(500, "oops"), .failed)
        XCTAssertEqual(ShareOutcome.failed.sentence, "Loore could not save this just now. Share again in a moment.")
        XCTAssertEqual(ShareOutcome.of(error: URLError(.notConnectedToInternet)), .unreachable)
        XCTAssertEqual(ShareOutcome.of(error: URLError(.timedOut)), .unreachable)
        XCTAssertEqual(ShareOutcome.unreachable.sentence, "Loore could not be reached. Check the connection and share again.")
        XCTAssertEqual(ShareOutcome.of(error: URLError(.cancelled)), .failed)
        XCTAssertEqual(ShareOutcome.nothingToSave.sentence,
                       "There is no web link in what you shared. Loore saves pages and links.")
        XCTAssertFalse(ShareOutcome.nothingToSave.offersOpenLoore)
    }
}

// MARK: - The credential

final class ShareCredentialTests: XCTestCase {
    func testItKeepsItsFieldsThroughTheKeychainsBytes() throws {
        let original = credential(expiresAt: Date(timeIntervalSince1970: 1_800_000_000))
        let data = try XCTUnwrap(ShareCredential.encode(original))
        XCTAssertEqual(ShareCredential.decode(data), original)
        XCTAssertNil(ShareCredential.decode(Data("not json".utf8)))
    }

    func testOnlyAWebServer() {
        XCTAssertEqual(credential().serverURL?.absoluteString, "https://loore.org")
        XCTAssertNotNil(credential(server: "http://127.0.0.1:5010").serverURL)
        XCTAssertNil(credential(server: "loore.org").serverURL)
        XCTAssertNil(credential(server: "javascript:alert(1)").serverURL)
    }

    func testExpiry() {
        let now = Date()
        XCTAssertFalse(credential(expiresAt: now.addingTimeInterval(60)).isExpired(now: now))
        XCTAssertTrue(credential(expiresAt: now).isExpired(now: now))
        XCTAssertFalse(credential(expiresAt: nil).isExpired(now: now))
    }

    func testTheKeychainGroupMustHaveExpanded() {
        XCTAssertEqual(ShareKeychain.usableGroup("642MQ8S3J9.org.loore.app.share"), "642MQ8S3J9.org.loore.app.share")
        XCTAssertNil(ShareKeychain.usableGroup(""))
        XCTAssertNil(ShareKeychain.usableGroup("$(AppIdentifierPrefix)org.loore.app.share"))
        XCTAssertNil(ShareKeychain.usableGroup(".org.loore.app.share"))
        // An unsigned build (CI) expands the team prefix to nothing.
        XCTAssertNil(ShareKeychain.usableGroup("org.loore.app.share"))
        XCTAssertNil(ShareKeychain.usableGroup("642mq8s3j9.org.loore.app.share"))
        XCTAssertNil(ShareKeychain.usableGroup("642MQ8S3J9."))
    }

    func testAKeychainWithoutAGroupWritesNothing() {
        // Without the group the item would land in the app's own, where the
        // extension cannot read it.
        XCTAssertFalse(ShareKeychain(accessGroup: nil).save(credential()))
    }
}

// MARK: - One share, end to end

@MainActor
final class ShareSenderTests: XCTestCase {
    private var storage: InMemoryShareCredentialStorage!
    private var sender: ShareSender!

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

    func testALinkIsSaved() async {
        StubURLProtocol.install { _ in .json(201, #"{"created":true,"source":"web_clip","truncated":false,"text_missing":false}"#) }
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .saved(textMissing: false, tweet: false))
        let sent = StubURLProtocol.requests
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent.first?.url?.absoluteString, "https://loore.org/api/external/save-link")
        XCTAssertEqual(sent.first?.value(forHTTPHeaderField: "Authorization"), "Bearer loore_abc")
        XCTAssertNil(sent.first?.value(forHTTPHeaderField: "Cookie"))
        XCTAssertNotNil(storage.credential)
    }

    func testWithoutASignInNothingIsSent() async {
        storage.remove()
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .signedOut)
        XCTAssertTrue(StubURLProtocol.requests.isEmpty)
    }

    func testAnEndedTokenIsNotSentAndIsRemoved() async {
        storage.save(credential(expiresAt: Date().addingTimeInterval(-1)))
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .signedOut)
        XCTAssertTrue(StubURLProtocol.requests.isEmpty)
        XCTAssertNil(storage.credential, "the app asks for a new one when it is opened")
    }

    func testATokenLooreRefusesIsRemoved() async {
        StubURLProtocol.install { _ in .json(401, #"{"error":"invalid_token"}"#) }
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .signedOut)
        XCTAssertNil(storage.credential)
    }

    func testExternalReferencesOffKeepsTheToken() async {
        StubURLProtocol.install { _ in
            .json(403, #"{"code":"external_references_off","error":"External references are switched off in your Loore account. Turn them on in Account to save pages."}"#)
        }
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .refused("External references are switched off in your Loore account. Turn them on in Account to save pages."))
        XCTAssertNotNil(storage.credential, "turned on again, the same token saves")
    }

    func testARefusedLinkKeepsTheToken() async {
        StubURLProtocol.install { _ in .json(429, #"{"error":"You saved many links in the last hour. Try again later."}"#) }
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .refused("You saved many links in the last hour. Try again later."))
        XCTAssertNotNil(storage.credential)
    }

    func testNothingToSaveSendsNothing() async {
        let outcome = await sender.save([item([textProvider("no link here")])])
        XCTAssertEqual(outcome, .nothingToSave)
        XCTAssertTrue(StubURLProtocol.requests.isEmpty)
    }

    func testOffline() async {
        StubURLProtocol.install { _ in StubResponse(status: 200, chunks: [], failWith: URLError(.notConnectedToInternet)) }
        let outcome = await sender.save([item([urlProvider(page)])])
        XCTAssertEqual(outcome, .unreachable)
        XCTAssertNotNil(storage.credential)
    }
}

// MARK: - The app's side

@MainActor
final class ShareSignInTests: XCTestCase {
    private var storage: InMemoryShareCredentialStorage!
    private var api: APIClient!
    private var signIn: ShareSignIn!
    private let issued = #"{"token":"loore_new","expires_at":"2027-01-09T12:00:00Z"}"#

    override func setUp() async throws {
        StubURLProtocol.reset()
        storage = InMemoryShareCredentialStorage()
        api = makeStubbedClient(environment: .production)
        signIn = ShareSignIn(storage: storage, enabled: true)
    }

    override func tearDown() async throws {
        StubURLProtocol.reset()
    }

    private var calls: [String] {
        StubURLProtocol.requests.map { "\($0.httpMethod ?? "") \($0.url?.path ?? "")" }
    }

    func testSignedInItAsksForATokenAndKeepsIt() async throws {
        StubURLProtocol.install { _ in .json(201, self.issued) }
        await signIn.ensure(api: api, account: 5)
        XCTAssertEqual(calls, ["POST /api/external/share-token"])
        let request = try XCTUnwrap(StubURLProtocol.requests.first)
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"), "the session asks, not a token")
        let held = try XCTUnwrap(storage.credential)
        XCTAssertEqual(held.token, "loore_new")
        XCTAssertEqual(held.server, "https://loore.org")
        XCTAssertEqual(held.account, 5)
        XCTAssertEqual(held.expiresAt, ISO8601DateFormatter().date(from: "2027-01-09T12:00:00Z"))
    }

    /// A sign-in from before A.171 gets its sign-in id in the session cookie
    /// of the token's answer: the Keychain copy must keep it, or the next
    /// launch signs out without the id.
    func testTheSessionCookieOfTheAnswerReachesTheVault() async throws {
        let vault = CookieVault(store: InMemorySecureStore(), environment: .production)
        let auth = AuthService(api: api, vault: vault)
        auth.startObservingCookies()
        let old = try XCTUnwrap(StoredCookie(name: "session", value: "without-id", domain: "loore.org",
                                             isSecure: true).makeCookie(sessionOnly: true))
        api.cookieStorage.setCookie(old)
        vault.capture(from: [old])
        // Flask's session cookie names no domain: it replaces the one held.
        let header = "session=with-id; Path=/; HttpOnly; Secure"
        let jar = api.cookieStorage
        StubURLProtocol.install { request in
            // URLSession stores a real answer's cookies in the jar; a stubbed protocol's it does not.
            HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": header], for: request.url!).forEach(jar.setCookie)
            return .json(201, self.issued, headers: ["Set-Cookie": header])
        }
        await signIn.ensure(api: api, account: 5)
        for _ in 0..<40 where vault.load()?.cookie(named: "session")?.value != "with-id" {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        XCTAssertEqual(vault.load()?.cookie(named: "session")?.value, "with-id")
        XCTAssertEqual(storage.credential?.token, "loore_new")
    }

    func testItDoesNotAskAgainWhileOneIsHeld() async {
        storage.save(credential())
        StubURLProtocol.install { _ in .json(201, self.issued) }
        await signIn.ensure(api: api, account: 5)
        XCTAssertEqual(calls, [])
    }

    func testOneRequestAtATime() async {
        StubURLProtocol.install { _ in
            var stub = StubResponse.json(201, self.issued)
            stub.chunkDelay = 0.2
            return stub
        }
        async let first: Void = signIn.ensure(api: api, account: 5)
        async let second: Void = signIn.ensure(api: api, account: 5)
        _ = await (first, second)
        XCTAssertEqual(calls, ["POST /api/external/share-token"])
    }

    /// Loore answers the token request slowly; everything else at once.
    private func slowIssue() {
        StubURLProtocol.install { request in
            guard request.httpMethod == "POST" else { return .json(200, #"{"revoked":true}"#) }
            var stub = StubResponse.json(201, self.issued)
            stub.chunkDelay = 0.4
            return stub
        }
    }

    private var ended: [String] {
        StubURLProtocol.requests.filter { $0.httpMethod == "DELETE" }
            .compactMap { json($0)?["token"] as? String }
    }

    func testLogoutWhileLooreAnswersKeepsNothingAndEndsTheAnswer() async throws {
        slowIssue()
        async let asking: Void = signIn.ensure(api: api, account: 5)
        try await Task.sleep(for: .milliseconds(100))   // the request is under way
        await signIn.end(api: api)
        // Logout waited for the answer, then ended it with the session.
        XCTAssertNil(storage.credential)
        XCTAssertEqual(ended, ["loore_new"])
        await asking
        XCTAssertNil(storage.credential)
        XCTAssertEqual(calls, ["POST /api/external/share-token", "DELETE /api/external/share-token"])
    }

    func testASignInRefusedWhileLooreAnswersKeepsNothing() async throws {
        slowIssue()
        async let asking: Void = signIn.ensure(api: api, account: 5)
        try await Task.sleep(for: .milliseconds(100))
        signIn.forget()
        await asking
        XCTAssertNil(storage.credential)
        XCTAssertEqual(ended, ["loore_new"], "ended at once, as far as the session still allows")
    }

    func testAnotherAccountWhileLooreAnswersKeepsNothing() async throws {
        slowIssue()
        var signedInAs = 5
        async let asking: Void = signIn.ensure(api: api, account: 5, isCurrent: { signedInAs == 5 })
        try await Task.sleep(for: .milliseconds(100))
        signedInAs = 6
        await asking
        XCTAssertNil(storage.credential)
        XCTAssertEqual(ended, ["loore_new"])
    }

    func testAfterASignOutTheNextSignInAsksAgain() async throws {
        slowIssue()
        async let asking: Void = signIn.ensure(api: api, account: 5)
        try await Task.sleep(for: .milliseconds(100))
        await signIn.end(api: api)
        await asking
        StubURLProtocol.reset()
        StubURLProtocol.install { _ in .json(201, #"{"token":"loore_next","expires_at":"2027-01-09T12:00:00Z"}"#) }
        await signIn.ensure(api: api, account: 5)
        XCTAssertEqual(storage.credential?.token, "loore_next")
    }

    func testAnotherAccountOrServerGetsItsOwn() async {
        storage.save(credential(token: "loore_ann", account: 6))
        StubURLProtocol.install { _ in .json(201, self.issued) }
        await signIn.ensure(api: api, account: 5)
        // The other account's token is not this session's to end.
        XCTAssertEqual(calls, ["POST /api/external/share-token"])
        XCTAssertEqual(storage.credential?.token, "loore_new")

        StubURLProtocol.reset()
        storage.save(credential(token: "loore_staging", server: "https://staging.loore.org"))
        StubURLProtocol.install { _ in .json(201, self.issued) }
        await signIn.ensure(api: api, account: 5)
        XCTAssertEqual(calls, ["POST /api/external/share-token"])
        XCTAssertEqual(storage.credential?.server, "https://loore.org")
    }

    func testOneThatEndsWithinADayIsReplacedAndEnded() async throws {
        storage.save(credential(token: "loore_old", expiresAt: Date().addingTimeInterval(3600)))
        StubURLProtocol.install { request in
            request.httpMethod == "POST" ? .json(201, self.issued) : .json(200, #"{"revoked":true}"#)
        }
        await signIn.ensure(api: api, account: 5)
        XCTAssertEqual(calls, ["POST /api/external/share-token", "DELETE /api/external/share-token"])
        XCTAssertEqual(json(StubURLProtocol.requests[1]) as? [String: String], ["token": "loore_old"])
        XCTAssertEqual(storage.credential?.token, "loore_new")
    }

    func testARefusalStoresNothing() async {
        for status in [401, 402, 403, 429, 500] {
            StubURLProtocol.reset()
            StubURLProtocol.install { _ in .json(status, #"{"error":"no"}"#) }
            await signIn.ensure(api: api, account: 5)
            XCTAssertNil(storage.credential, "\(status)")
        }
    }

    func testATokenThatCannotBeKeptIsEndedAtOnce() async {
        storage.accepts = false
        StubURLProtocol.install { request in
            request.httpMethod == "POST" ? .json(201, self.issued) : .json(200, #"{"revoked":true}"#)
        }
        await signIn.ensure(api: api, account: 5)
        XCTAssertEqual(calls, ["POST /api/external/share-token", "DELETE /api/external/share-token"])
        XCTAssertEqual(json(StubURLProtocol.requests[1]) as? [String: String], ["token": "loore_new"])
    }

    func testABuildWithoutTheExtensionDoesNothing() async {
        let off = ShareSignIn(storage: storage, enabled: false)
        StubURLProtocol.install { _ in .json(201, self.issued) }
        await off.ensure(api: api, account: 5)
        XCTAssertEqual(calls, [])
        XCTAssertNil(storage.credential)
    }

    func testLogoutEndsItAndForgetsIt() async throws {
        storage.save(credential(token: "loore_mine"))
        StubURLProtocol.install { _ in .json(200, #"{"revoked":true}"#) }
        await signIn.end(api: api)
        XCTAssertEqual(calls, ["DELETE /api/external/share-token"])
        XCTAssertEqual(json(try XCTUnwrap(StubURLProtocol.requests.first)) as? [String: String], ["token": "loore_mine"])
        XCTAssertNil(storage.credential)
    }

    func testLogoutOfflineStillForgetsIt() async {
        storage.save(credential())
        StubURLProtocol.install { _ in StubResponse(status: 200, chunks: [], failWith: URLError(.notConnectedToInternet)) }
        await signIn.end(api: api)
        XCTAssertNil(storage.credential)
    }

    func testATokenOfAnotherServerIsForgottenWithoutSendingIt() async {
        storage.save(credential(server: "https://staging.loore.org"))
        await signIn.end(api: api)
        XCTAssertEqual(calls, [])
        XCTAssertNil(storage.credential)
    }

    func testForget() {
        storage.save(credential())
        signIn.forget()
        XCTAssertNil(storage.credential)
        XCTAssertEqual(calls, [])
    }
}

/// The app holds a token while signed in and approved, and none otherwise.
@MainActor
final class ShareSignInAppTests: XCTestCase {
    private var storage: InMemoryShareCredentialStorage!
    private var app: AppState!

    private func user(approved: Bool = true, blocked: Bool = false) throws -> CurrentUser {
        try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":\(approved),"account_blocked":\(blocked),"terms_up_to_date":true,
         "plan":"alpha","default_privacy_level":"private","default_ai_usage":"chat","timezone":"\(TimeZone.current.identifier)"}
        """)
    }

    override func setUp() async throws {
        StubURLProtocol.reset()
        storage = InMemoryShareCredentialStorage()
        app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                       defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!,
                       shareSignIn: ShareSignIn(storage: storage, enabled: true))
        app.useForTesting(api: makeStubbedClient(environment: .production), user: nil)
        StubURLProtocol.install { request in
            request.url?.path == "/api/external/share-token"
                ? .json(201, #"{"token":"loore_new","expires_at":"2027-01-09T12:00:00Z"}"#)
                : .json(200, "{}")
        }
    }

    override func tearDown() async throws {
        StubURLProtocol.reset()
    }

    private var shareCalls: Int {
        StubURLProtocol.requests.filter { $0.url?.path == "/api/external/share-token" }.count
    }

    private func settle() async {
        for _ in 0..<50 where storage.credential == nil { try? await Task.sleep(for: .milliseconds(20)) }
    }

    func testASignedInApprovedAccountGetsOne() async throws {
        app.didLoad(try user())
        await settle()
        XCTAssertEqual(storage.credential?.token, "loore_new")
        XCTAssertEqual(storage.credential?.account, 5)
    }

    func testAnAccountThatCannotSaveGetsNone() async throws {
        app.didLoad(try user(approved: false))
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(shareCalls, 0)
        XCTAssertNil(storage.credential)
    }

    func testARefusedSignInForgetsIt() async throws {
        app.didLoad(try user())
        await settle()
        XCTAssertNotNil(storage.credential)
        await app.signOutLocally()
        XCTAssertNil(storage.credential)
    }

    func testLogoutEndsIt() async throws {
        app.didLoad(try user())
        await settle()
        await app.signOut()
        XCTAssertNil(storage.credential)
        let ends = StubURLProtocol.requests.filter {
            $0.url?.path == "/api/external/share-token" && $0.httpMethod == "DELETE"
        }
        XCTAssertEqual(ends.count, 1)
    }

    func testNoSignInAtLaunchForgetsIt() async {
        storage.save(credential())
        await app.start()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertNil(storage.credential)
    }
}
