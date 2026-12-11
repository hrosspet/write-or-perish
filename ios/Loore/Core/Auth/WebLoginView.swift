import SwiftUI
import WebKit

/// "Sign in with X" inside a `WKWebView` (design doc §4.2, map B §4.1 option B).
///
/// Loads `/auth/login?next=/profile`; the whole OAuth round trip stays in one
/// cookie jar, so the backend's request-token check passes. When the web view
/// is about to open the frontend after login, the navigation is cancelled and
/// the `session` / `remember_token` cookies are handed to the app, with the
/// page the login was sending the browser to. The pages stay on Loore's and
/// X's own addresses (`WebFlow.xSignIn`); any other link opens in the browser,
/// and the sheet says so (`leftForSafariNotice`).
struct WebLoginSheet: View {
    let environment: AppEnvironment
    let onFinish: (Result<WebLoginResult, AuthFailure>) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var isLoading = true
    @State private var leftForSafari = false

    /// Shown when a step of the sign-in opened in the browser, where it cannot finish.
    static let leftForSafariNotice = "This step opened in your browser. Come back and try again, or sign in by email link."

    var body: some View {
        NavigationStack {
            WebLoginView(environment: environment, isLoading: $isLoading, onLeave: { url, stepOfSignIn in
                // A help or terms link the person tapped opens beside the
                // sign-in, which goes on here: nothing to say. Only a step of
                // the sign-in itself that left is said.
                if stepOfSignIn { leftForSafari = true }
                UIApplication.shared.open(url)
            }, onPageStart: {
                // The sign-in goes on in the sheet: the notice is over.
                leftForSafari = false
            }, onFinish: { result in
                onFinish(result)
                dismiss()
            })
            .ignoresSafeArea(edges: .bottom)
            .safeAreaInset(edge: .top, spacing: 0) {
                if leftForSafari {
                    Text(Self.leftForSafariNotice)
                        .font(LooreFont.sans(14, .regular))
                        .foregroundStyle(LooreColor.textPrimary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 16)
                        .padding(.vertical, 10)
                        .background(LooreColor.bgSurface)
                        .accessibilityIdentifier("xSignIn.leftForSafari")
                }
            }
            .navigationTitle(WebFlow.xSignIn.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .principal) {
                    if isLoading { ProgressView().controlSize(.small) }
                }
            }
        }
    }
}

/// A finished web login: its auth cookies and the frontend page it landed on
/// (`/profile`, or `/account-restore` for an account in its deletion grace period).
struct WebLoginResult {
    var cookies: [HTTPCookie]
    var landing: URL
}

struct WebLoginView: UIViewRepresentable {
    let environment: AppEnvironment
    @Binding var isLoading: Bool
    /// A step that leaves Loore's and X's addresses: not loaded here.
    /// The second value: true for a step of the sign-in itself, false for a
    /// link the person tapped that asks for a new window (help, terms).
    let onLeave: (URL, Bool) -> Void
    var onPageStart: () -> Void = {}
    let onFinish: (Result<WebLoginResult, AuthFailure>) -> Void

    static func startURL(for environment: AppEnvironment) -> URL {
        var components = URLComponents(url: environment.url(path: APIPath.xLogin), resolvingAgainstBaseURL: false)!
        components.queryItems = [URLQueryItem(name: "next", value: "/profile")]
        return components.url!
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(environment: environment, isLoading: $isLoading, onLeave: onLeave,
                    onPageStart: onPageStart, onFinish: onFinish)
    }

    /// One in-memory store for every attempt of this run of the app, emptied
    /// before each attempt: nothing of X's login lingers on the device, and
    /// nothing of one attempt reaches the next. A second store made in the
    /// same run left X's own login page unable to finish (it came back to
    /// its login page), so the store is made once.
    static let store = WKWebsiteDataStore.nonPersistent()

    /// Empties the sheets' store, at a sign-out.
    static func emptyStore() async {
        await store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = Self.store
        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.navigationDelegate = context.coordinator
        let start = URLRequest(url: Self.startURL(for: environment))
        Self.store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {
            webView.load(start)
        }
        return webView
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    /// The sheet closed (Cancel, or a finished sign-in): a read of the store
    /// still waiting hands nothing over. The store is emptied before the
    /// next attempt loads and at a sign-out, not here: a removal started at
    /// closing could run into the next attempt's first page.
    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        coordinator.sheetClosed = true
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        let environment: AppEnvironment
        @Binding var isLoading: Bool
        let onLeave: (URL, Bool) -> Void
        let onPageStart: () -> Void
        let onFinish: (Result<WebLoginResult, AuthFailure>) -> Void
        private var finished = false
        /// Set when the sheet is gone: nothing is handed over after a Cancel.
        var sheetClosed = false

        init(environment: AppEnvironment, isLoading: Binding<Bool>, onLeave: @escaping (URL, Bool) -> Void,
             onPageStart: @escaping () -> Void = {},
             onFinish: @escaping (Result<WebLoginResult, AuthFailure>) -> Void) {
            self.environment = environment
            _isLoading = isLoading
            self.onLeave = onLeave
            self.onPageStart = onPageStart
            self.onFinish = onFinish
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = navigationAction.request.url else {
                decisionHandler(.cancel)
                return
            }
            // No target frame: a link that asks for a new window, which opens in the browser.
            decide(url, isMainFrame: navigationAction.targetFrame?.isMainFrame ?? true,
                   opensNewWindow: navigationAction.targetFrame == nil, webView: webView,
                   decisionHandler: decisionHandler)
        }

        /// The decision for one navigation, apart from WebKit's own types so a test can ask it.
        func decide(_ url: URL, isMainFrame: Bool, opensNewWindow: Bool, webView: WKWebView,
                    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            switch WebFlow.xSignIn.decide(url, isMainFrame: isMainFrame, opensNewWindow: opensNewWindow, environment: environment) {
            case .allow:
                decisionHandler(.allow)
            case .block:
                decisionHandler(.cancel)
            case .leave(let other):
                // Another site than Loore's and X's: the browser. A server
                // redirect cancelled here also ends in `didFailProvisionalNavigation`.
                decisionHandler(.cancel)
                isLoading = false
                onLeave(other, !opensNewWindow)
            case .finish(let landing):
                decisionHandler(.cancel)
                finish(on: landing, webView: webView)
            }
        }

        private func finish(on url: URL, webView: WKWebView) {
            guard !finished else { return }
            finished = true
            if let code = WebLoginRouting.loginErrorCode(url) {
                onFinish(.failure(AuthFailure(message: MagicLink.message(for: code))))
                return
            }
            // The answer that sends the browser to this page also sets the
            // sign-in cookies, and the web view's store can show them a moment
            // after the navigation is decided. Read the store until the
            // remember cookie every sign-in sets is there, for a few seconds;
            // the restore question comes without it, after a short wait.
            let restoreQuestion = AccountDeletion.isRestoreLanding(url.absoluteString)
            readCookies(from: webView.configuration.websiteDataStore.httpCookieStore, landing: url,
                        triesLeft: restoreQuestion ? Self.restoreTries : Self.signInTries)
        }

        /// How often the store is read (`readInterval` apart) before what it holds is taken.
        static let signInTries = 20
        static let restoreTries = 3
        static let readInterval: TimeInterval = 0.15

        private func readCookies(from store: WKHTTPCookieStore, landing: URL, triesLeft: Int) {
            store.getAllCookies { cookies in
                guard !self.sheetClosed else { return }
                let auth = CookieVault.authCookies(from: cookies, host: self.environment.host)
                let signedIn = auth.contains { $0.name == "remember_token" }
                if !signedIn, triesLeft > 1 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + Self.readInterval) {
                        self.readCookies(from: store, landing: landing, triesLeft: triesLeft - 1)
                    }
                } else if auth.isEmpty {
                    self.onFinish(.failure(AuthFailure(message: "Sign in with X did not finish. Please try again.")))
                } else {
                    self.onFinish(.success(WebLoginResult(cookies: auth, landing: landing)))
                }
            }
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            onPageStart()
            isLoading = true
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            isLoading = false
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            isLoading = false
        }

        /// A page that never started loading: a step cancelled here (another
        /// site, the landing) or a network error.
        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                     withError error: Error) {
            isLoading = false
        }
    }
}

/// Decisions about where a web login has landed (pure, unit-tested).
enum WebLoginRouting {
    /// True when `url` is a frontend page (not the backend's `/auth` or `/api`):
    /// every login, success or failure, ends with a redirect to `FRONTEND_URL…`.
    static func isFrontendLanding(_ url: URL, environment: AppEnvironment) -> Bool {
        let frontend = environment.frontendOrigin
        let scheme = url.scheme?.lowercased()
        guard let host = url.host?.lowercased(), scheme == frontend.scheme?.lowercased(),
              host == frontend.host?.lowercased(),
              (url.port ?? defaultPort(scheme)) == (frontend.port ?? defaultPort(frontend.scheme?.lowercased())) else {
            return false
        }
        let path = url.path
        return !(path.hasPrefix("/auth/") || path == "/auth" || path.hasPrefix("/api/"))
    }

    /// The in-app landing of a finished X login: the restore question for an
    /// account in its deletion grace period (#269), else nil (the app stays
    /// on Reflect, as before; the web's `/profile` is not followed).
    static func appLanding(_ url: URL) -> String? {
        AccountDeletion.isRestoreLanding(url.absoluteString) ? AccountDeletion.restorePath : nil
    }

    /// `/login?error=<code>` → code.
    static func loginErrorCode(_ url: URL) -> String? {
        guard url.path == "/login" else { return nil }
        return URLComponents(url: url, resolvingAgainstBaseURL: false)?
            .queryItems?.first(where: { $0.name == "error" })?.value
    }

    private static func defaultPort(_ scheme: String?) -> Int {
        scheme == "https" ? 443 : 80
    }
}
