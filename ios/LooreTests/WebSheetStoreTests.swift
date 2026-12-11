import WebKit
import XCTest
@testable import Loore

/// The web sheets' one in-memory store of the run (`WebSheetStore`): Sign in
/// with X, Connect X, the X bookmarks connect and the signed-in pages all use
/// it; each sheet empties it before its first page, and a signed-in sheet then
/// puts the app's sign-in in it; a sign-out empties it. Real WebKit, no fakes:
/// the sheets' web views load about:blank.
@MainActor
final class WebSheetStoreTests: XCTestCase {
    private let blank = URL(string: "about:blank")!
    private var cookieStore: WKHTTPCookieStore { WebSheetStore.shared.httpCookieStore }

    override func tearDown() async throws {
        await WebSheetStore.empty()
    }

    /// The app's sign-in, as its jar holds it.
    private var jar: [HTTPCookie] {
        [StoredCookie(name: "session", value: "s-now", domain: "loore.org", isSecure: true).makeCookie(sessionOnly: true)!]
    }

    private func cookie(_ name: String, domain: String) -> HTTPCookie {
        HTTPCookie(properties: [.name: name, .value: "earlier", .domain: domain, .path: "/", .secure: "TRUE"])!
    }

    /// What the store holds, as "domain name".
    private func held() async -> Set<String> {
        Set(await cookieStore.allCookies().map { "\($0.domain) \($0.name)" })
    }

    /// Left by an earlier attempt: X's login and a Loore sign-in.
    private func leaveAnEarlierAttempt() async {
        for earlier in [cookie("auth_token", domain: ".x.com"), cookie("twid", domain: ".twitter.com"),
                        cookie("remember_token", domain: "loore.org")] {
            await cookieStore.setCookie(earlier)
        }
        let left = await held()
        XCTAssertTrue(left.isSuperset(of: [".x.com auth_token", ".twitter.com twid", "loore.org remember_token"]))
    }

    /// Waits until the sheet has asked for its first page, which it does once the store is ready.
    private func waitForFirstPage(_ webView: WKWebView) async {
        for _ in 0..<100 where webView.url == nil {
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        XCTAssertEqual(webView.url, blank)
    }

    private func signedInSheet(_ flow: WebFlow) -> WKWebView {
        AuthenticatedWebView(url: blank, cookies: jar, flow: flow, environment: .production,
                             isLoading: .constant(true)).makeWebView()
    }

    func testEveryWebSheetUsesTheOneInMemoryStoreOfTheRun() async {
        XCTAssertFalse(WebSheetStore.shared.isPersistent)
        XCTAssertTrue(WebSheetStore.configuration().websiteDataStore === WebSheetStore.shared)
        let signIn = WebLoginView.makeWebView(loading: blank)
        await waitForFirstPage(signIn)
        XCTAssertTrue(signIn.configuration.websiteDataStore === WebSheetStore.shared, "Sign in with X")
        for flow in [WebFlow.xConnect, .xBookmarksConnect, .sessionPage] {
            let webView = signedInSheet(flow)
            await waitForFirstPage(webView)
            XCTAssertTrue(webView.configuration.websiteDataStore === WebSheetStore.shared, "\(flow)")
        }
    }

    /// Sign in with X begins with nothing of an earlier attempt or account, and none of the app's cookies.
    func testSignInWithXStartsFromAnEmptyStore() async {
        await leaveAnEarlierAttempt()
        let webView = WebLoginView.makeWebView(loading: blank)
        await waitForFirstPage(webView)
        let held = await held()
        XCTAssertEqual(held, [])
    }

    /// Connect X, the X bookmarks connect and a signed-in page begin with the
    /// app's sign-in only: X's login and the earlier Loore cookie are gone.
    func testASignedInSheetStartsFromAnEmptyStoreWithTheAppsSignIn() async {
        for flow in [WebFlow.xConnect, .xBookmarksConnect, .sessionPage] {
            await leaveAnEarlierAttempt()
            let webView = signedInSheet(flow)
            await waitForFirstPage(webView)
            let held = await held()
            XCTAssertEqual(held, ["loore.org session"], "\(flow)")
            let session = await cookieStore.allCookies().first { $0.name == "session" }
            XCTAssertTrue(session?.value == "s-now", "\(flow): the app's own sign-in")
        }
    }

    /// Connect X, Disconnect X, Connect X in one run (Peter, 2026-12-11): the
    /// second sheet is on the same store, and X's login from the first is gone,
    /// so X asks for its login afresh and another X account can be chosen.
    func testConnectXAgainUsesTheSameStoreWithoutTheFirstXLogin() async {
        let first = signedInSheet(.xConnect)
        await waitForFirstPage(first)
        // X signed the person in, in the first sheet.
        await cookieStore.setCookie(cookie("auth_token", domain: ".x.com"))
        let second = signedInSheet(.xConnect)
        await waitForFirstPage(second)
        XCTAssertTrue(second.configuration.websiteDataStore === first.configuration.websiteDataStore)
        let held = await held()
        XCTAssertEqual(held, ["loore.org session"])
    }

    func testASignOutEmptiesTheStore() async {
        let webView = signedInSheet(.xConnect)
        await waitForFirstPage(webView)
        await cookieStore.setCookie(cookie("auth_token", domain: ".x.com"))
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubURLProtocol.self]
        let api = APIClient(environment: .production, configuration: config, cookieStorage: config.httpCookieStorage!)
        let auth = AuthService(api: api, vault: CookieVault(store: InMemorySecureStore(), environment: .production))
        await auth.signOut()
        let held = await held()
        XCTAssertEqual(held, [], "no Loore sign-in and no X login stay in it")
    }
}
