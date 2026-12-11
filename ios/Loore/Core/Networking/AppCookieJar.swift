import Foundation

/// The app's cookie jar: an in-memory `HTTPCookieStorage` (an ephemeral
/// configuration's, wrapped) that can refuse sign-in cookies.
///
/// From a sign-out until the next sign-in begins, `AuthService` sets
/// `refusesSignInCookies`: a `session` or `remember_token` cookie for the
/// backend is then not taken, whether URLSession stores it from an answer
/// (`storeCookies(_:for:)`, which it calls on a jar of its own class) or the
/// app sets it. So an answer to a request made before the sign-out cannot
/// sign the app in again. Every other call goes to the wrapped storage.
final class AppCookieJar: HTTPCookieStorage, @unchecked Sendable {
    private let inner: HTTPCookieStorage
    /// The backend's host: the sign-in cookies refused are the ones for it.
    let host: String
    private let lock = NSLock()
    private var refusing = false

    init(wrapping inner: HTTPCookieStorage = URLSessionConfiguration.ephemeral.httpCookieStorage!, host: String) {
        self.inner = inner
        self.host = host
        super.init()
    }

    /// While true, the jar takes no sign-in cookie for `host`.
    var refusesSignInCookies: Bool {
        get { lock.withLock { refusing } }
        set { lock.withLock { refusing = newValue } }
    }

    /// A `session` or `remember_token` cookie that is sent to `host`.
    static func isSignInCookie(_ cookie: HTTPCookie, host: String) -> Bool {
        CookieVault.authCookieNames.contains(cookie.name) && CookieVault.domain(cookie.domain, matches: host)
    }

    private func taken(_ cookies: [HTTPCookie]) -> [HTTPCookie] {
        guard refusesSignInCookies else { return cookies }
        return cookies.filter { !Self.isSignInCookie($0, host: host) }
    }

    // MARK: Writes (filtered)

    override func setCookie(_ cookie: HTTPCookie) {
        guard let cookie = taken([cookie]).first else { return }
        inner.setCookie(cookie)
    }

    override func setCookies(_ cookies: [HTTPCookie], for URL: URL?, mainDocumentURL: URL?) {
        inner.setCookies(taken(cookies), for: URL, mainDocumentURL: mainDocumentURL)
    }

    override func storeCookies(_ cookies: [HTTPCookie], for task: URLSessionTask) {
        inner.storeCookies(taken(cookies), for: task)
    }

    // MARK: Everything else (the wrapped storage)

    override var cookies: [HTTPCookie]? { inner.cookies }

    override func cookies(for URL: URL) -> [HTTPCookie]? { inner.cookies(for: URL) }

    override func getCookiesFor(_ task: URLSessionTask, completionHandler: @escaping ([HTTPCookie]?) -> Void) {
        inner.getCookiesFor(task, completionHandler: completionHandler)
    }

    override func sortedCookies(using sortOrder: [NSSortDescriptor]) -> [HTTPCookie] {
        inner.sortedCookies(using: sortOrder)
    }

    override func deleteCookie(_ cookie: HTTPCookie) { inner.deleteCookie(cookie) }

    override func removeCookies(since date: Date) { inner.removeCookies(since: date) }

    override var cookieAcceptPolicy: HTTPCookie.AcceptPolicy {
        get { inner.cookieAcceptPolicy }
        set { inner.cookieAcceptPolicy = newValue }
    }
}
