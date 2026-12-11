import Foundation

/// A web page the app shows in a `WKWebView` (design doc §6): Sign in with X,
/// Connect X, the X bookmarks connect and the signed-in pages (Admin). The web
/// view asks `decide` about every navigation; everything it decides is here,
/// without WebKit (the Android app's `WebFlow` has the same rules).
enum WebFlow: Equatable {
    /// `<backend>/auth/login?next=/profile`, with none of the app's cookies;
    /// ends on the first frontend page (`WebLoginView`).
    case xSignIn
    /// `<backend>/auth/x/connect` with the app's sign-in; ends on the first frontend page.
    case xConnect
    /// `<backend>/api/external/twitter/connect` with the app's sign-in; ends on
    /// the first frontend page.
    case xBookmarksConnect
    /// A page of the web app with the app's sign-in (Admin); the person closes it with Done.
    case sessionPage

    /// What the web view does with one navigation.
    enum Navigation: Equatable {
        /// Load it.
        case allow
        /// Do not load it, and do nothing else (a scheme a web view cannot open).
        case block
        /// Do not load it: the flow has ended on this frontend page.
        case finish(URL)
        /// Do not load it here: another site, opened in the browser.
        case leave(URL)
    }

    /// The title of its sheet.
    var title: String {
        switch self {
        case .xSignIn: return "Sign in with X"
        case .xConnect, .xBookmarksConnect: return "Connect X"
        case .sessionPage: return ""
        }
    }

    /// Where a flow starts (a signed-in page starts at its own address).
    func startURL(for environment: AppEnvironment) -> URL? {
        switch self {
        case .xSignIn: return WebLoginView.startURL(for: environment)
        case .xConnect: return environment.url(path: APIPath.xConnect)
        case .xBookmarksConnect: return environment.url(path: APIPath.twitterConnect)
        case .sessionPage: return nil
        }
    }

    /// Whether the flow ends by itself on a frontend page.
    var endsOnLanding: Bool { self != .sessionPage }

    /// Whether a page over https on `host`, outside the environment's own
    /// hosts, stays in the view: for the X flows any of X's sites
    /// (`SessionWebFlowHosts.isX`), for the signed-in page the exact hosts of
    /// the flows it starts (`SessionWebFlowHosts.all`).
    func staysOverHTTPS(on host: String) -> Bool {
        let host = host.lowercased()
        return self == .sessionPage ? SessionWebFlowHosts.all.contains(host) : SessionWebFlowHosts.isX(host)
    }

    /// What to do with a navigation to `url`. `isMainFrame` is false for a
    /// frame inside the page, which is left alone. A flow ends on its first
    /// frontend page (`WebLoginRouting.isFrontendLanding`) and otherwise stays
    /// on the environment's hosts and X's sites; a signed-in page stays on the
    /// environment's hosts and the sites a flow it starts goes through. Any
    /// other site opens in the browser: the web view shows no address, so it
    /// never shows a page of another site.
    ///
    /// `opensNewWindow` is true for a link that asks for a new window (X's help
    /// and terms links do). The web view shows one page and no windows, so such
    /// a link opens in the browser, on whatever site it is.
    func decide(_ url: URL, isMainFrame: Bool, opensNewWindow: Bool = false,
                environment: AppEnvironment) -> Navigation {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
            // about:, data: and blob: belong to the page; any other scheme (an
            // app's own, mailto:, file:) cannot load in a web view.
            return url.scheme.map { Self.pageSchemes.contains($0.lowercased()) } == true ? .allow : .block
        }
        guard isMainFrame else { return .allow }
        if opensNewWindow { return .leave(url) }
        if endsOnLanding, WebLoginRouting.isFrontendLanding(url, environment: environment) { return .finish(url) }
        guard let host = url.host?.lowercased() else { return .leave(url) }
        if environment.sessionHosts.contains(host) { return .allow }
        return scheme == "https" && staysOverHTTPS(on: host) ? .allow : .leave(url)
    }

    private static let pageSchemes: Set<String> = ["about", "data", "blob"]

    /// The app's cookies for a web view's store, as cookies of the backend's
    /// host only: the web view sends them to that host and no other (a cookie
    /// the server set for a whole domain is narrowed to the host). No expiry:
    /// the store is in memory, emptied before each sheet and at a sign-out
    /// (`WebSheetStore`).
    static func webViewCookies(_ cookies: [HTTPCookie], host: String) -> [HTTPCookie] {
        guard !host.isEmpty else { return [] }
        return cookies.compactMap { cookie in
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: cookie.name,
                .value: cookie.value,
                // No leading dot: sent to this host only.
                .domain: host,
                .path: cookie.path.isEmpty ? "/" : cookie.path,
                .sameSitePolicy: HTTPCookieStringPolicy.sameSiteLax.rawValue,
                .discard: "TRUE",
            ]
            if cookie.isSecure { properties[.secure] = "TRUE" }
            if cookie.isHTTPOnly { properties[HTTPCookiePropertyKey("HttpOnly")] = "TRUE" }
            return HTTPCookie(properties: properties)
        }
    }
}
