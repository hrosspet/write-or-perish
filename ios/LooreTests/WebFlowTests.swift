import XCTest
@testable import Loore

/// What the in-app web views do with each navigation (`WebFlow.decide`): Sign
/// in with X, Connect X and the X bookmarks connect stay on Loore's and X's
/// own addresses; the signed-in page (Admin) stays on Loore's; any other site
/// opens in the browser. Port of the Android app's `WebFlowTest`.
final class WebFlowTests: XCTestCase {
    private let prod = AppEnvironment.production
    private let flows: [WebFlow] = [.xSignIn, .xConnect, .xBookmarksConnect]

    private func next(_ flow: WebFlow, _ string: String, isMainFrame: Bool = true,
                      environment: AppEnvironment = .production) -> WebFlow.Navigation {
        flow.decide(URL(string: string)!, isMainFrame: isMainFrame, environment: environment)
    }

    private func url(_ string: String) -> URL { URL(string: string)! }

    func testTheFlowsStartWhereTheDesignSays() {
        XCTAssertEqual(WebFlow.xSignIn.startURL(for: prod)?.absoluteString, "https://loore.org/auth/login?next=/profile")
        XCTAssertEqual(WebFlow.xSignIn.startURL(for: .staging)?.absoluteString,
                       "https://staging.loore.org/auth/login?next=/profile")
        XCTAssertEqual(WebFlow.xConnect.startURL(for: prod)?.absoluteString, "https://loore.org/auth/x/connect")
        XCTAssertEqual(WebFlow.xBookmarksConnect.startURL(for: prod)?.absoluteString,
                       "https://loore.org/api/external/twitter/connect")
        XCTAssertNil(WebFlow.sessionPage.startURL(for: prod), "a page starts at its own address")
        XCTAssertEqual(flows.map(\.title), ["Sign in with X", "Connect X", "Connect X"])
        XCTAssertEqual(flows.map(\.endsOnLanding), [true, true, true])
        XCTAssertFalse(WebFlow.sessionPage.endsOnLanding)
    }

    func testAFlowRunsThroughTheBackendAndXAndEndsOnItsFirstFrontendPage() {
        for flow in flows {
            XCTAssertEqual(next(flow, "https://loore.org/auth/twitter"), .allow, "\(flow)")
            XCTAssertEqual(next(flow, "https://api.twitter.com/oauth/authenticate?oauth_token=t"), .allow, "\(flow)")
            XCTAssertEqual(next(flow, "https://x.com/i/flow/login"), .allow, "\(flow)")
            XCTAssertEqual(next(flow, "https://loore.org/auth/twitter/authorized?oauth_token=t&oauth_verifier=v"), .allow)
            XCTAssertEqual(next(flow, "https://loore.org/api/external/twitter/callback?code=c&state=s"), .allow)
            XCTAssertEqual(next(flow, "https://loore.org/profile"), .finish(url("https://loore.org/profile")))
        }
        XCTAssertEqual(next(.xConnect, "https://loore.org/account?x_login=linked#x"),
                       .finish(url("https://loore.org/account?x_login=linked#x")))
        XCTAssertEqual(next(.xBookmarksConnect, "https://loore.org/import?x_connect=ok"),
                       .finish(url("https://loore.org/import?x_connect=ok")))
    }

    /// The web view shows no address, so a flow never shows another site's page.
    func testTheXFlowsStayOnLooreAndXsOAuthHostsAndSendEverythingElseToTheBrowser() {
        let stay = [
            "https://api.twitter.com/oauth/authorize?oauth_token=t",
            "https://api.x.com/oauth/authorize?oauth_token=t",
            "https://twitter.com/i/oauth2/authorize?client_id=a&state=b",
            "https://x.com/i/oauth2/authorize?client_id=a&state=b",
            "https://X.com/i/flow/login",
            "https://loore.org/auth/twitter",
        ]
        let leave = [
            "https://example.com/",
            "https://help.x.com/en/rules-and-policies",
            "https://mobile.twitter.com/login",
            "https://www.x.com/",
            "https://x.com.example.com/i/flow/login",
            "https://notx.com/",
            "https://appleid.apple.com/auth/authorize",
            "https://accounts.google.com/o/oauth2/v2/auth",
            "http://x.com/i/flow/login",
            "http://api.twitter.com/oauth/authorize",
            "https://loore.org@example.com/profile",
            "https://example.com/?next=https://loore.org/profile",
            "https://staging.loore.org/profile",
            "https://checkout.stripe.com/c/pay/cs_test_a1",
        ]
        for flow in flows {
            for string in stay {
                XCTAssertEqual(next(flow, string), .allow, "\(flow) \(string)")
            }
            for string in leave {
                XCTAssertEqual(next(flow, string), .leave(url(string)), "\(flow) \(string)")
            }
        }
    }

    /// Locally the backend (:5010) and the frontend (:3001) share the Mac's host.
    func testLocallyTheFlowStaysOnTheDevStacksHost() {
        let local = AppEnvironment.local
        XCTAssertEqual(next(.xSignIn, "http://localhost:5010/auth/twitter", environment: local), .allow)
        XCTAssertEqual(next(.xSignIn, "http://localhost:3001/auth/twitter/authorized?oauth_token=t", environment: local),
                       .allow)
        XCTAssertEqual(next(.xSignIn, "http://localhost:3001/profile", environment: local),
                       .finish(url("http://localhost:3001/profile")))
        XCTAssertEqual(next(.xSignIn, "http://127.0.0.1:3001/profile", environment: local),
                       .leave(url("http://127.0.0.1:3001/profile")), "another host than the app's")
    }

    func testFramesAreLeftAloneAndAppSchemesNeverLoad() {
        let admin = WebFlow.sessionPage
        XCTAssertEqual(next(.xSignIn, "https://loore.org/profile", isMainFrame: false), .allow)
        XCTAssertEqual(next(.xSignIn, "https://example.com/captcha", isMainFrame: false), .allow)
        XCTAssertEqual(next(.xSignIn, "about:blank"), .allow)
        XCTAssertEqual(next(admin, "blob:https://loore.org/1234"), .allow)
        XCTAssertEqual(next(admin, "data:text/plain,hello"), .allow)
        XCTAssertEqual(next(.xSignIn, "twitter://login"), .block)
        XCTAssertEqual(next(.xConnect, "itms-apps://apps.apple.com/app/x/id333903271"), .block)
        XCTAssertEqual(next(admin, "mailto:someone@example.com"), .block)
        XCTAssertEqual(next(admin, "file:///private/var/mobile/x"), .block)
    }

    func testTheSignedInPageStaysOnLooreAndSendsOtherSitesToTheBrowser() {
        let admin = WebFlow.sessionPage
        XCTAssertEqual(next(admin, "https://loore.org/admin?tab=users"), .allow)
        XCTAssertEqual(next(admin, "https://loore.org/profile"), .allow, "a page is not a flow: it never finishes")
        XCTAssertEqual(next(admin, "https://checkout.stripe.com/c/pay/cs_test_a1"), .allow)
        XCTAssertEqual(next(admin, "https://example.com/a"), .leave(url("https://example.com/a")))
        XCTAssertEqual(next(admin, "https://api.twitter.com/oauth/authorize"), .leave(url("https://api.twitter.com/oauth/authorize")),
                       "X's OAuth 1 page belongs to the X flows")
        XCTAssertEqual(next(admin, "https://example.com/embed", isMainFrame: false), .allow)
    }

    func testTheXOAuthHostsAreTheFourNamedOnes() {
        XCTAssertEqual(SessionWebFlowHosts.xOAuth, ["api.twitter.com", "api.x.com", "twitter.com", "x.com"])
        XCTAssertEqual(WebFlow.xSignIn.flowHosts, SessionWebFlowHosts.xOAuth)
        XCTAssertEqual(WebFlow.sessionPage.flowHosts, SessionWebFlowHosts.all)
    }
}

/// Where Sign in with X has landed (`WebLoginRouting`): ports, schemes and
/// look-alike hosts are compared. Port of the Android app's `WebLoginRoutingTest`.
final class WebLoginRoutingTests: XCTestCase {
    private func landing(_ string: String, _ environment: AppEnvironment = .production) -> Bool {
        WebLoginRouting.isFrontendLanding(URL(string: string)!, environment: environment)
    }

    func testPortsSchemesAndLookalikeHostsAreCompared() {
        XCTAssertTrue(landing("https://loore.org:443/account?x_login=linked#x"))
        XCTAssertTrue(landing("https://LOORE.org/profile"))
        XCTAssertTrue(landing("https://loore.org/authors"))
        XCTAssertFalse(landing("https://loore.org/auth"))
        XCTAssertFalse(landing("http://loore.org/profile"))
        XCTAssertFalse(landing("https://loore.org:8443/profile"))
        XCTAssertFalse(landing("https://loore.org.example.com/profile"))
        XCTAssertFalse(landing("https://staging.loore.org/profile"))
        XCTAssertFalse(landing("about:blank"))
    }

    func testTheLocalFrontendIsItsOwnPortOnTheBackendsHost() {
        XCTAssertFalse(landing("http://localhost:3001/auth/twitter/authorized?oauth_token=x", .local))
        XCTAssertFalse(landing("http://localhost:3001/api/external/twitter/callback?code=c", .local))
        XCTAssertFalse(landing("http://127.0.0.1:3001/profile", .local), "another host is not the frontend")
    }

    func testBackFromXWithoutASignInMatchesTheWeb() {
        XCTAssertEqual(MagicLink.message(for: "x_cancelled"), "Sign in with X was cancelled.")
        let cancelled = URL(string: "https://loore.org/login?error=x_cancelled&returnUrl=%2Fprofile")!
        XCTAssertTrue(WebLoginRouting.isFrontendLanding(cancelled, environment: .production))
        XCTAssertEqual(WebLoginRouting.loginErrorCode(cancelled), "x_cancelled")
    }
}

/// The app's cookies copied into a web view that carries the sign-in (Admin,
/// Connect X): cookies of the backend's host only, without an expiry.
final class WebViewCookiesTests: XCTestCase {
    private func cookie(_ name: String, _ value: String, domain: String, expires: Date? = nil,
                        secure: Bool = true) -> HTTPCookie {
        StoredCookie(name: name, value: value, domain: domain, expires: expires, isSecure: secure)
            .makeCookie(sessionOnly: expires == nil)!
    }

    func testTheAppsCookiesGoIntoTheWebViewForTheBackendsHostWithoutAnExpiry() {
        let jar = [
            cookie("session", "s1", domain: "loore.org"),
            cookie("remember_token", "5|abc", domain: "loore.org", expires: Date().addingTimeInterval(30 * 86_400)),
            // The server named a whole domain: narrowed to the backend's host.
            cookie("session", "s2", domain: ".loore.org", secure: false),
        ]
        let seeded = WebFlow.webViewCookies(jar, host: "loore.org")
        XCTAssertEqual(seeded.map(\.name), ["session", "remember_token", "session"])
        XCTAssertEqual(seeded.map(\.value), ["s1", "5|abc", "s2"])
        XCTAssertTrue(seeded.allSatisfy { $0.domain == "loore.org" && $0.path == "/" && $0.isHTTPOnly })
        XCTAssertTrue(seeded.allSatisfy { $0.expiresDate == nil && $0.isSessionOnly }, "no expiry")
        XCTAssertTrue(seeded.allSatisfy { $0.sameSitePolicy == .sameSiteLax })
        XCTAssertEqual(seeded.map(\.isSecure), [true, true, false], "Secure as the server set it")
        XCTAssertTrue(WebFlow.webViewCookies(jar, host: "").isEmpty)
    }

    /// The session cookie goes to the environment's own host and no other.
    func testTheSeededCookiesAreSentToTheBackendsHostOnly() {
        let storage = URLSessionConfiguration.ephemeral.httpCookieStorage!
        let jar = [cookie("session", "s1", domain: ".loore.org"),
                   cookie("remember_token", "5|abc", domain: ".loore.org", expires: Date().addingTimeInterval(86_400))]
        WebFlow.webViewCookies(jar, host: "loore.org").forEach(storage.setCookie)
        let sent = { (string: String) in Set((storage.cookies(for: URL(string: string)!) ?? []).map(\.name)) }
        XCTAssertEqual(sent("https://loore.org/admin"), ["session", "remember_token"])
        XCTAssertEqual(sent("https://staging.loore.org/admin"), [])
        XCTAssertEqual(sent("https://www.loore.org/"), [])
        XCTAssertEqual(sent("https://x.com/i/flow/login"), [])
        XCTAssertEqual(sent("https://api.twitter.com/oauth/authorize"), [])
    }
}
