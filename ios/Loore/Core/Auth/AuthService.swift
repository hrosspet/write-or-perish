import Foundation
import WebKit
import os

/// A sign-in step that failed, with the text to show.
struct AuthFailure: LocalizedError, Equatable {
    var message: String
    var errorDescription: String? { message }
}

/// Sign-in, cookie persistence and sign-out (design doc §4, map B §3–§4).
///
/// Auth is cookie-only: the Flask `session` and `remember_token` cookies live in
/// the API client's in-memory jar while the app runs and in the Keychain
/// (`CookieVault`) between launches. No cookie is written to disk. From a
/// sign-out until the next sign-in begins, no sign-in cookie is taken
/// (`acceptsSignIn`); a sign-in attempt's cookies are stored only when it
/// succeeds.
@MainActor
final class AuthService {
    let api: APIClient
    let vault: CookieVault
    private var cookieObserver: NSObjectProtocol?
    private let log = Logger(subsystem: "org.loore.app", category: "auth")

    init(api: APIClient, vault: CookieVault) {
        self.api = api
        self.vault = vault
    }

    deinit {
        if let cookieObserver { NotificationCenter.default.removeObserver(cookieObserver) }
    }

    var environment: AppEnvironment { api.environment }

    // MARK: Cookie persistence

    /// Keeps the Keychain copy current whenever the server sets new cookies
    /// (a refreshed `session` after a remember-token load, a new sign-in).
    func startObservingCookies() {
        guard cookieObserver == nil else { return }
        cookieObserver = NotificationCenter.default.addObserver(
            forName: APIClient.cookiesChanged, object: api, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.captureCookies() }
        }
    }

    /// False from a sign-out until the next sign-in begins. Meanwhile an answer
    /// to a request made before the sign-out cannot sign the app in again: the
    /// jar refuses its sign-in cookies (`AppCookieJar.refusesSignInCookies`),
    /// and nothing reaches the Keychain copy, so the next launch is signed out.
    private(set) var acceptsSignIn = true {
        didSet { api.cookieStorage.refusesSignInCookies = !acceptsSignIn }
    }

    /// True while a sign-in attempt is on its way: its cookies stay in the jar
    /// and reach the Keychain only when it succeeds, so a failed or cancelled
    /// attempt leaves nothing behind, and a record in the Keychain stays as it was.
    private var attempting = false

    /// Counts sign-in attempts: a failure undoes only its own attempt, never
    /// one begun while it waited for its answer.
    private var attempt = 0

    func captureCookies() {
        guard acceptsSignIn, !attempting else { return }
        vault.capture(from: api.backendCookies())
    }

    /// A sign-in begins: its cookies are taken, and stored once it succeeds.
    /// A pasted link and Sign in with X start from an empty jar (`fresh`), so
    /// nothing left from before goes with them; the invite choice keeps the
    /// held sign-in the link's answer set. Returns the attempt.
    @discardableResult
    private func beginSignIn(fresh: Bool) -> Int {
        if fresh {
            for cookie in api.cookieStorage.cookies ?? [] { api.cookieStorage.deleteCookie(cookie) }
        }
        acceptsSignIn = true
        attempting = true
        attempt += 1
        return attempt
    }

    /// The attempt succeeded: its cookies are stored now.
    private func signInSucceeded() {
        attempting = false
        captureCookies()
    }

    /// The attempt failed or was cancelled: back to signed out, without any
    /// sign-in cookie it collected. Nothing was stored during the attempt.
    private func signInFailed(_ failed: Int) {
        guard failed == attempt else { return }
        attempting = false
        acceptsSignIn = false
        for cookie in api.cookieStorage.cookies ?? []
        where AppCookieJar.isSignInCookie(cookie, host: api.cookieStorage.host) {
            api.cookieStorage.deleteCookie(cookie)
        }
    }

    /// Puts the stored cookies back into the jar. Returns false when there is no
    /// valid sign-in (none stored, or older than 30 days).
    @discardableResult
    func restoreStoredCookies() -> Bool {
        vault.restore(into: api.cookieStorage)
    }

    var hasAuthCookies: Bool {
        !CookieVault.authCookies(from: api.backendCookies(), host: environment.host).isEmpty
    }

    #if DEBUG
    /// Debug `-LooreSessionCookie`: a Flask `session` cookie signed in the backend container.
    func injectSessionCookie(_ value: String) {
        acceptsSignIn = true
        attempting = false
        let stored = StoredCookie(name: "session", value: value, domain: environment.host,
                                  isSecure: environment.usesHTTPS)
        if let cookie = stored.makeCookie(sessionOnly: true) {
            api.cookieStorage.setCookie(cookie)
            vault.capture(from: [cookie])
        }
    }
    #endif

    // MARK: Magic link

    /// `POST /auth/magic-link/send`. Returns the server's message (always 200
    /// for a well-formed address, to prevent account enumeration).
    func sendMagicLink(email: String) async throws -> String {
        let trimmed = email.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let answer: MessageResponse = try await api.post(APIPath.magicLinkSend, json: ["email": .string(trimmed)])
            return answer.message ?? ""
        } catch let error as APIError {
            if error.isOffline { throw AuthFailure(message: "Network error. Please try again.") }
            throw AuthFailure(message: error.userMessage(fallback: "Something went wrong. Please try again."))
        }
    }

    /// Verifies a pasted magic link or token: `GET /auth/magic-link/verify` with
    /// redirects disabled, then reads the 302's `Location` (map B §4.1 A).
    /// On success the auth cookies are in the jar and the Keychain; returns the
    /// link's landing path when it is not the default (`MagicLink.landingPath`).
    @discardableResult
    func verifyMagicLink(pasted: String) async throws -> String? {
        guard let token = MagicLink.extractToken(from: pasted) else {
            throw AuthFailure(message: "That doesn't look like a sign-in link. Copy the whole link from the email and paste it here.")
        }
        let started = beginSignIn(fresh: true)
        do {
            return try await verify(pasted: pasted, token: token)
        } catch let mismatch as InviteMismatch {
            // The held sign-in rides in the session cookie this answer set:
            // kept in the jar for the choice, not stored.
            throw mismatch
        } catch {
            signInFailed(started)
            throw error
        }
    }

    private func verify(pasted: String, token: String) async throws -> String? {
        var request = APIRequest(.get, APIPath.magicLinkVerify, query: [URLQueryItem(name: "token", value: token)])
        request.accept = "text/html,application/json;q=0.9,*/*;q=0.8"

        let response: HTTPURLResponse
        do {
            (_, response) = try await api.data(for: request)
        } catch let error as APIError {
            if error.isOffline {
                throw AuthFailure(message: "Couldn't reach Loore. Check your connection and try again.")
            }
            throw AuthFailure(message: MagicLink.genericFailure)
        }

        // The cookies ride on the 302 itself. URLSession normally stores them;
        // store them explicitly too, so a stopped redirect can never lose them.
        adoptSetCookieHeaders(from: response)

        let location = response.value(forHTTPHeaderField: "Location")
        switch MagicLink.outcome(status: response.statusCode, location: location) {
        case .success:
            guard hasAuthCookies else {
                log.error("magic-link verify succeeded but no auth cookie was stored")
                throw AuthFailure(message: "Loore accepted the link but the sign-in cookie didn't arrive. Please try again.")
            }
            signInSucceeded()
            return MagicLink.landingPath(location: location)
        case .failure(let code):
            var message = MagicLink.message(for: code)
            if let host = MagicLink.linkHost(in: pasted),
               host != environment.host, host != environment.frontendOrigin.host {
                message += " (This link is for \(host); the app is using \(environment.displayName).)"
            }
            throw AuthFailure(message: message)
        case .inviteMismatch(let kind):
            // The held sign-in rides in the session cookie this 302 set (adopted
            // above); nothing was made. The view asks how to go on.
            throw InviteMismatch(kind: kind)
        }
    }

    /// The pasted link came with an invite made for someone else (#439): the
    /// sign-in waits for `continueWithoutInvite()` or `cancelInviteChoice()`.
    struct InviteMismatch: Error, Equatable {
        let kind: String?
        var text: String { MagicLink.inviteMismatchText(kind: kind) }
    }

    private struct InviteChoiceAnswer: Decodable, Sendable {
        var redirect: String?
    }

    /// Continue without the invitation: the held sign-in finishes (the account is
    /// made then, with no inviter). Returns the landing path, as `verifyMagicLink`.
    @discardableResult
    func continueWithoutInvite() async throws -> String? {
        let started = beginSignIn(fresh: false)
        do {
            let answer: InviteChoiceAnswer
            do {
                answer = try await api.post(APIPath.inviteChoiceContinue, json: .object([:]))
            } catch let error as APIError {
                if error.isOffline {
                    throw AuthFailure(message: "Couldn't reach Loore. Check your connection and try again.")
                }
                throw AuthFailure(message: error.userMessage(fallback: "This sign-in has expired. Please sign in again."))
            }
            guard hasAuthCookies else {
                throw AuthFailure(message: "Loore accepted the link but the sign-in cookie didn't arrive. Please try again.")
            }
            signInSucceeded()
            return MagicLink.landingPath(location: answer.redirect)
        } catch {
            signInFailed(started)
            throw error
        }
    }

    /// Sign in differently: the held sign-in is forgotten; nothing was made.
    func cancelInviteChoice() async {
        let started = attempt
        let _: EmptyResponse? = try? await api.post(APIPath.inviteChoiceCancel, json: .object([:]))
        signInFailed(started)
    }

    private func adoptSetCookieHeaders(from response: HTTPURLResponse) {
        guard let url = response.url else { return }
        var headers: [String: String] = [:]
        for (key, value) in response.allHeaderFields {
            if let k = key as? String, let v = value as? String { headers[k] = v }
        }
        let cookies = HTTPCookie.cookies(withResponseHeaderFields: headers, for: url)
        for cookie in cookies { api.cookieStorage.setCookie(cookie) }
    }

    // MARK: Sign in with X (web view)

    /// Copies the auth cookies a `WKWebView` login collected into the app's jar.
    /// The web view kept its own cookies until now, so a cancelled or failed X
    /// sign-in left nothing in the app.
    ///
    /// A sign-in always sets the remember cookie (`login_user(user,
    /// remember=True)`); the `session` cookie is there either way, since it
    /// carries the OAuth state. So a login that ends on a page of the app
    /// without the remember cookie signed nobody in (the server could not read
    /// the X account and sent the browser to `/`), and is said here. Only the
    /// restore question (`landing` `/account-restore`) comes with the session alone.
    func adoptWebLoginCookies(_ cookies: [HTTPCookie], landing: URL? = nil) throws {
        let auth = CookieVault.authCookies(from: cookies, host: environment.host)
        let signedIn = auth.contains { $0.name == "remember_token" }
        let restoreQuestion = AccountDeletion.isRestoreLanding(landing?.absoluteString)
        guard signedIn || (restoreQuestion && !auth.isEmpty) else {
            throw AuthFailure(message: "Sign in with X did not finish. Please try again.")
        }
        beginSignIn(fresh: true)
        for cookie in auth { api.cookieStorage.setCookie(cookie) }
        attempting = false
        vault.capture(from: auth)
    }

    // MARK: Sign-out

    /// `GET /auth/logout` with redirects disabled (a signed-out logout would
    /// otherwise walk into X OAuth), then clears everything local regardless of
    /// the answer, unless another sign-in took this one's place meanwhile (`current`).
    func signOut(while current: () -> Bool = { true }) async {
        if hasAuthCookies {
            var request = APIRequest(.get, APIPath.logout)
            request.accept = "text/html,*/*"
            request.timeout = 10
            _ = try? await api.data(for: request)
        }
        guard current() else { return }
        await clearLocalSession()
    }

    /// Forgets every credential and cached response on this device. Until the
    /// next sign-in begins, no sign-in cookie is taken (`acceptsSignIn`).
    func clearLocalSession() async {
        acceptsSignIn = false
        attempting = false
        vault.clear()
        for cookie in api.cookieStorage.cookies ?? [] {
            api.cookieStorage.deleteCookie(cookie)
        }
        APIClient.clearSharedCookieStorage()
        api.session.configuration.urlCache?.removeAllCachedResponses()
        URLCache.shared.removeAllCachedResponses()
        let dataStore = WKWebsiteDataStore.default()
        await dataStore.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
        // The web sheets' in-memory store (Sign in with X, Connect X, the
        // signed-in pages): nothing of this account or its X login stays in it.
        await WebSheetStore.empty()
    }
}
