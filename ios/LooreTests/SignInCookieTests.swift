import Network
import XCTest
@testable import Loore

/// From a sign-out until the next sign-in begins the app takes no sign-in
/// cookie, in its jar or in the Keychain copy; a failed or cancelled sign-in
/// attempt leaves nothing behind; a sign-in, the invite choice and Sign in with
/// X still work. Port of the Android app's `AuthServiceTest` and `WebLoginCookiesTest`.
@MainActor
final class SignInCookieTests: XCTestCase {
    private let token = "eyJlbWFpbCI6InNlb3dyaXRlciJ9.aNwXYg.Qv9tKf3n2kLm8sPq1rT5uVw7xYz0"
    private var inner: HTTPCookieStorage!
    private var api: APIClient!
    private var vault: CookieVault!
    private var auth: AuthService!

    override func setUp() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubURLProtocol.self]
        inner = config.httpCookieStorage!
        api = APIClient(environment: .production, configuration: config, cookieStorage: inner)
        vault = CookieVault(store: InMemorySecureStore(), environment: .production)
        auth = AuthService(api: api, vault: vault)
        auth.startObservingCookies()
    }

    override func tearDown() async throws {
        StubURLProtocol.reset()
        auth = nil
        api = nil
    }

    private var link: String { "https://loore.org/auth/magic-link/verify?token=\(token)" }

    /// An answer that sets `header`; the handler puts its cookies in the jar the
    /// way URLSession does with a real answer (a stubbed protocol's it does not).
    private func answer(body: String = "{}", setting header: String) {
        let jar = api.cookieStorage
        StubURLProtocol.install { request in
            HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": header], for: request.url!).forEach(jar.setCookie)
            return .json(200, body, headers: ["Set-Cookie": header])
        }
    }

    private func redirect(to location: String, setting header: String? = nil) {
        var headers = ["Location": location]
        if let header { headers["Set-Cookie"] = header }
        StubURLProtocol.install { _ in StubResponse(status: 302, headers: headers, chunks: []) }
    }

    /// Lets the cookie observer (on the main queue) run.
    private func settle() async {
        try? await Task.sleep(nanoseconds: 150_000_000)
    }

    private func signedInCookie(_ name: String, _ value: String) -> HTTPCookie {
        StoredCookie(name: name, value: value, domain: "loore.org", isSecure: true).makeCookie(sessionOnly: true)!
    }

    // MARK: After sign-out

    func testACookieArrivingAfterSignOutIsNeitherTakenNorStored() async throws {
        await auth.signOut()
        XCTAssertFalse(auth.acceptsSignIn)
        answer(setting: "remember_token=5|late; Path=/; Max-Age=2592000; HttpOnly; Secure")
        let _: EmptyResponse = try await api.get("/api/payments")
        await settle()
        XCTAssertFalse(vault.hasRecord, "the late answer stores nothing for the next launch")
        XCTAssertFalse(auth.hasAuthCookies, "nor does the jar keep it for this run")

        redirect(to: "https://loore.org/welcome", setting: "session=s2; Path=/; HttpOnly; Secure")
        _ = try await auth.verifyMagicLink(pasted: link)
        XCTAssertTrue(auth.acceptsSignIn)
        XCTAssertEqual(vault.load()?.cookie(named: "session")?.value, "s2", "the next sign-in is stored")
    }

    /// A pasted link starts from an empty jar: a cookie left from before is not carried into it.
    func testASignInStartsFromAnEmptyJar() async throws {
        await auth.signOut()
        // Left in the jar by other means than an answer.
        inner.setCookie(signedInCookie("remember_token", "5|stale"))
        redirect(to: "https://loore.org/welcome", setting: "session=s3; Path=/; HttpOnly; Secure")
        _ = try await auth.verifyMagicLink(pasted: token)
        XCTAssertEqual(vault.load()?.cookies.map(\.name), ["session"])
        XCTAssertFalse((api.cookieStorage.cookies ?? []).contains { $0.value == "5|stale" })
    }

    // MARK: Failed and cancelled attempts

    func testARefusedLinkLeavesNoSignInCookieAndLaterOnesAreRefused() async throws {
        await auth.signOut()
        redirect(to: "https://loore.org/login?error=invalid_or_expired", setting: "session=flash; Path=/; HttpOnly; Secure")
        do {
            _ = try await auth.verifyMagicLink(pasted: token)
            XCTFail("a refused link is no sign-in")
        } catch is AuthFailure {}
        await settle()
        XCTAssertFalse(auth.hasAuthCookies)
        XCTAssertFalse(vault.hasRecord)
        XCTAssertFalse(auth.acceptsSignIn)

        answer(setting: "remember_token=5|late; Path=/; Max-Age=2592000; HttpOnly; Secure")
        let _: EmptyResponse = try await api.get("/api/x")
        await settle()
        XCTAssertFalse(auth.hasAuthCookies)
        XCTAssertFalse(vault.hasRecord)
    }

    func testTheHeldSignInIsKeptForTheInviteChoiceAndGoesWhenContinuingFails() async throws {
        redirect(to: "https://loore.org/invite-mismatch?for=x", setting: "session=held; Path=/; HttpOnly; Secure")
        do {
            _ = try await auth.verifyMagicLink(pasted: token)
            XCTFail("the choice comes first")
        } catch is AuthService.InviteMismatch {}
        await settle()
        XCTAssertTrue(auth.hasAuthCookies, "held for the choice")
        XCTAssertFalse(vault.hasRecord, "not stored while the choice waits")

        StubURLProtocol.install { _ in .json(410, #"{"error":"This sign-in has expired."}"#) }
        do {
            _ = try await auth.continueWithoutInvite()
            XCTFail("an expired choice is no sign-in")
        } catch let failure as AuthFailure {
            XCTAssertEqual(failure.message, "This sign-in has expired.")
        }
        XCTAssertFalse(auth.hasAuthCookies)
        XCTAssertFalse(vault.hasRecord)
    }

    func testSigningInDifferentlyLeavesNothingBehind() async throws {
        redirect(to: "https://loore.org/invite-mismatch?for=email", setting: "session=held; Path=/; HttpOnly; Secure")
        do {
            _ = try await auth.verifyMagicLink(pasted: token)
            XCTFail("the choice comes first")
        } catch is AuthService.InviteMismatch {}
        StubURLProtocol.install { _ in .json(200, "{}") }
        await auth.cancelInviteChoice()
        XCTAssertEqual(StubURLProtocol.requests.map { $0.url?.path }, ["/auth/invite-choice/cancel"])
        await settle()
        XCTAssertFalse(auth.hasAuthCookies)
        XCTAssertFalse(vault.hasRecord)
    }

    func testContinuingWithoutTheInviteSignsInAndStoresIt() async throws {
        redirect(to: "https://loore.org/invite-mismatch?for=x", setting: "session=held; Path=/; HttpOnly; Secure")
        do {
            _ = try await auth.verifyMagicLink(pasted: token)
            XCTFail("the choice comes first")
        } catch is AuthService.InviteMismatch {}
        answer(body: #"{"redirect":"/welcome"}"#, setting: "session=signed-in; Path=/; HttpOnly; Secure")
        let landing = try await auth.continueWithoutInvite()
        XCTAssertEqual(landing, "/welcome")
        await settle()
        XCTAssertEqual(vault.load()?.cookie(named: "session")?.value, "signed-in")
        XCTAssertTrue(auth.acceptsSignIn)
    }

    /// A record in the Keychain stays as it was when an attempt fails: nothing
    /// is stored while an attempt is on its way.
    func testAFailedAttemptLeavesTheStoredRecordAlone() async throws {
        vault.capture(from: [signedInCookie("remember_token", "5|kept")])
        redirect(to: "https://loore.org/login?error=invalid_or_expired", setting: "session=flash; Path=/; HttpOnly; Secure")
        do {
            _ = try await auth.verifyMagicLink(pasted: token)
            XCTFail("a refused link is no sign-in")
        } catch is AuthFailure {}
        await settle()
        XCTAssertEqual(vault.load()?.cookie(named: "remember_token")?.value, "5|kept")
        XCTAssertNil(vault.load()?.cookie(named: "session"))
    }

    // MARK: Sign in with X and sign-out

    func testSignInWithXAfterASignOutIsTakenAndStored() async throws {
        await auth.signOut()
        try auth.adoptWebLoginCookies([signedInCookie("session", "x1"), signedInCookie("remember_token", "5.t|x1"),
                                       signedInCookie("guest_id", "g")],
                                      landing: URL(string: "https://loore.org/profile"))
        XCTAssertTrue(auth.hasAuthCookies)
        XCTAssertEqual(vault.load()?.cookies.map(\.name), ["remember_token", "session"])
        // And what the server sets afterwards is kept too.
        answer(setting: "session=x2; Path=/; HttpOnly; Secure")
        let _: EmptyResponse = try await api.get("/api/x")
        for _ in 0..<20 where vault.load()?.cookie(named: "session")?.value != "x2" { await settle() }
        XCTAssertEqual(vault.load()?.cookie(named: "session")?.value, "x2")
    }

    /// The web view holds a Flask `session` cookie whether or not anyone signed
    /// in: it carries the OAuth state. An X sign-in that ends on a page of the
    /// app without a sign-in (the server could not read the X account and sent
    /// the browser to `/`) is said, not taken: before, the app took the cookie,
    /// the user load got a 401 and the sign-in screen came back with no word.
    func testSignInWithXThatEndsWithoutASignInIsSaidAndNothingIsTaken() async throws {
        await auth.signOut()
        XCTAssertThrowsError(try auth.adoptWebLoginCookies([signedInCookie("session", "oauth-state")])) { error in
            XCTAssertEqual((error as? AuthFailure)?.message, "Sign in with X did not finish. Please try again.")
        }
        XCTAssertFalse(auth.hasAuthCookies)
        XCTAssertFalse(vault.hasRecord)
        XCTAssertFalse(auth.acceptsSignIn, "nothing began")
    }

    /// An X sign-in into an account in its deletion grace period lands on the
    /// restore question, which rides in the session cookie alone (#269).
    func testTheRestoreQuestionIsTakenWithTheSessionAlone() async throws {
        await auth.signOut()
        try auth.adoptWebLoginCookies([signedInCookie("session", "restore-question")],
                                      landing: URL(string: "https://loore.org/account-restore"))
        XCTAssertTrue(auth.hasAuthCookies)
    }

    func testWithoutASignInCookieSignInWithXDidNotFinishAndNothingIsStored() async throws {
        await auth.signOut()
        XCTAssertThrowsError(try auth.adoptWebLoginCookies([signedInCookie("guest_id", "g")])) { error in
            XCTAssertEqual((error as? AuthFailure)?.message, "Sign in with X did not finish. Please try again.")
        }
        XCTAssertFalse(vault.hasRecord)
        XCTAssertFalse(auth.hasAuthCookies)
        XCTAssertFalse(auth.acceptsSignIn, "a cancelled or failed X sign-in begins nothing")
    }

    func testSignOutCallsLogoutAndForgetsEverything() async throws {
        answer(setting: "remember_token=5|abc; Path=/; Max-Age=2592000; HttpOnly; Secure")
        let _: EmptyResponse = try await api.get("/api/x")
        for _ in 0..<20 where !vault.hasRecord { await settle() }
        XCTAssertTrue(vault.hasRecord)
        redirect(to: "https://loore.org/")
        await auth.signOut()
        XCTAssertEqual(StubURLProtocol.requests.map { $0.url?.path }, ["/auth/logout"])
        XCTAssertFalse(vault.hasRecord)
        XCTAssertFalse(auth.hasAuthCookies)
        // Signed out already: no logout call.
        await auth.signOut()
        XCTAssertEqual(StubURLProtocol.requests.count, 1)
    }
}

/// The jar refuses sign-in cookies for the backend while it is told to, on
/// every way in: the app's own `setCookie` and URLSession's `storeCookies`.
final class AppCookieJarTests: XCTestCase {
    private func cookie(_ name: String, domain: String = "loore.org") -> HTTPCookie {
        HTTPCookie(properties: [.name: name, .value: "v", .domain: domain, .path: "/"])!
    }

    private func names(_ jar: HTTPCookieStorage) -> Set<String> {
        Set((jar.cookies ?? []).map { "\($0.name)@\($0.domain)" })
    }

    func testWhileRefusingOnlyTheBackendsSignInCookiesStayOut() {
        let jar = AppCookieJar(host: "loore.org")
        jar.cookieAcceptPolicy = .always
        jar.refusesSignInCookies = true
        jar.setCookie(cookie("session"))
        jar.setCookie(cookie("remember_token", domain: ".loore.org"))
        jar.setCookies([cookie("session"), cookie("theme")], for: URL(string: "https://loore.org/")!, mainDocumentURL: nil)
        let task = URLSession(configuration: .ephemeral).dataTask(with: URL(string: "https://loore.org/api/x")!)
        jar.storeCookies([cookie("remember_token"), cookie("guest_id")], for: task)
        jar.setCookie(cookie("session", domain: "example.com"))
        XCTAssertEqual(names(jar), ["theme@loore.org", "guest_id@loore.org", "session@example.com"])

        jar.refusesSignInCookies = false
        jar.setCookie(cookie("session"))
        jar.storeCookies([cookie("remember_token")], for: task)
        XCTAssertTrue(names(jar).isSuperset(of: ["session@loore.org", "remember_token@loore.org"]))
    }

    func testTheAppsClientUsesTheJarForItsSession() {
        let api = APIClient(environment: .production)
        XCTAssertTrue(api.session.configuration.httpCookieStorage === api.cookieStorage)
        XCTAssertEqual(api.cookieStorage.host, "loore.org")
    }

    /// URLSession's own handling of a real answer's `Set-Cookie` (which a
    /// `URLProtocol` stub skips) goes through the jar.
    func testURLSessionStoresARealAnswersCookiesOnlyThroughTheJar() async throws {
        let server = try LoopbackHTTPServer(headerLines: [
            "Set-Cookie: session=late; Path=/; HttpOnly",
            "Set-Cookie: remember_token=5|late; Path=/; Max-Age=2592000; HttpOnly",
            "Set-Cookie: theme=dark; Path=/",
        ])
        let port = try await server.start()
        defer { server.stop() }
        let jar = AppCookieJar(host: "127.0.0.1")
        jar.cookieAcceptPolicy = .always
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = jar
        config.httpCookieAcceptPolicy = .always
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let url = URL(string: "http://127.0.0.1:\(port)/api/x/")!

        jar.refusesSignInCookies = true
        _ = try await session.data(from: url)
        XCTAssertEqual(Set((jar.cookies ?? []).map(\.name)), ["theme"])

        jar.refusesSignInCookies = false
        _ = try await session.data(from: url)
        XCTAssertEqual(Set((jar.cookies ?? []).map(\.name)), ["theme", "session", "remember_token"])
    }

    /// URLSession, configured as the app's client is, sends the cookies the
    /// jar holds, put in the way the Keychain restore puts them; refusing new
    /// sign-in cookies takes nothing away from what it sends.
    func testURLSessionSendsTheJarsCookies() async throws {
        let server = try LoopbackHTTPServer(headerLines: [], echoesCookie: true)
        let port = try await server.start()
        defer { server.stop() }
        let jar = AppCookieJar(host: "127.0.0.1")
        let session = URLSession(configuration: APIClient.makeConfiguration(cookieStorage: jar))
        defer { session.invalidateAndCancel() }
        let restored = [
            StoredCookie(name: "session", value: "s1", domain: "127.0.0.1").makeCookie(sessionOnly: true)!,
            StoredCookie(name: "remember_token", value: "5|abc", domain: "127.0.0.1",
                         expires: Date().addingTimeInterval(86_400)).makeCookie()!,
        ]
        restored.forEach(jar.setCookie)
        let url = URL(string: "http://127.0.0.1:\(port)/api/dashboard/")!
        let sent = { () async throws -> Set<String> in
            let (data, _) = try await session.data(from: url)
            return Set(String(decoding: data, as: UTF8.self).split(separator: ";")
                .map { $0.trimmingCharacters(in: .whitespaces) })
        }
        let first = try await sent()
        XCTAssertEqual(first, ["session=s1", "remember_token=5|abc"])
        jar.refusesSignInCookies = true
        let second = try await sent()
        XCTAssertEqual(second, ["session=s1", "remember_token=5|abc"])
    }
}

/// An HTTP server on 127.0.0.1 (a port the system picks) that gives every
/// request the same answer, for URLSession's own cookie handling. With
/// `echoesCookie` the answer's body is the request's `Cookie` header.
final class LoopbackHTTPServer {
    private let listener: NWListener
    private let queue = DispatchQueue(label: "org.loore.tests.loopback")
    private let answer: @Sendable (String) -> Data

    init(headerLines: [String], body: String = "{}", echoesCookie: Bool = false) throws {
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
        listener = try NWListener(using: parameters)
        answer = { requestHead in
            let text = echoesCookie ? Self.cookieHeader(in: requestHead) : body
            var head = "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
            head += "Content-Length: \(text.utf8.count)\r\nConnection: close\r\n"
            for line in headerLines { head += line + "\r\n" }
            return Data((head + "\r\n" + text).utf8)
        }
    }

    /// The value of the `Cookie` header in a request's head ("" without one).
    static func cookieHeader(in requestHead: String) -> String {
        for line in requestHead.components(separatedBy: "\r\n") {
            guard let colon = line.firstIndex(of: ":"),
                  line[..<colon].trimmingCharacters(in: .whitespaces).lowercased() == "cookie" else { continue }
            return line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
        }
        return ""
    }

    /// Starts listening; returns the port.
    func start() async throws -> UInt16 {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<UInt16, Error>) in
            let once = Once()
            let listener = self.listener
            listener.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    if once.claim() { continuation.resume(returning: listener.port?.rawValue ?? 0) }
                case .failed(let error):
                    if once.claim() { continuation.resume(throwing: error) }
                default:
                    break
                }
            }
            let answer = self.answer
            let queue = self.queue
            listener.newConnectionHandler = { connection in
                connection.start(queue: queue)
                Self.receive(connection, Data(), answer: answer)
            }
            listener.start(queue: queue)
        }
    }

    private static func receive(_ connection: NWConnection, _ received: Data, answer: @escaping @Sendable (String) -> Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 64 * 1024) { data, _, isComplete, error in
            var received = received
            if let data { received.append(data) }
            if let end = received.range(of: Data("\r\n\r\n".utf8)) {
                let head = String(decoding: received[..<end.lowerBound], as: UTF8.self)
                connection.send(content: answer(head), completion: .contentProcessed { _ in connection.cancel() })
            } else if isComplete || error != nil {
                connection.cancel()
            } else {
                receive(connection, received, answer: answer)
            }
        }
    }

    func stop() {
        listener.cancel()
    }

    /// True for the first caller only: the continuation is resumed once.
    private final class Once: @unchecked Sendable {
        private let lock = NSLock()
        private var done = false

        func claim() -> Bool {
            lock.withLock {
                defer { done = true }
                return !done
            }
        }
    }
}
