import SwiftUI
import SafariServices
import WebKit

/// Public web pages (About pages, `/@user`, external links) in an in-app Safari
/// view (design doc §6). Safari views do not share the app's cookies, which is
/// fine: these pages need none.
struct SafariView: UIViewControllerRepresentable {
    let url: URL

    func makeUIViewController(context: Context) -> SFSafariViewController {
        let configuration = SFSafariViewController.Configuration()
        configuration.entersReaderIfAvailable = false
        let controller = SFSafariViewController(url: url, configuration: configuration)
        controller.preferredControlTintColor = LooreColor.accentUI
        controller.preferredBarTintColor = LooreColor.bgSurfaceUI
        controller.dismissButtonStyle = .close
        return controller
    }

    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {}
}

/// A web page that needs the signed-in session (Admin, Loore's voice, Connect X and the X
/// bookmarks connect): a `WKWebView` on the web sheets' in-memory store
/// (`WebSheetStore`), which is emptied and then given the app's cookies, as
/// cookies of the backend's host only (`WebFlow.webViewCookies`), before
/// loading (design doc §6). Every
/// navigation is decided by `flow` (`WebFlow.decide`): the page stays on
/// Loore's own hosts and the sites its flow goes through; any other site is
/// handed to `onLeave`, which opens it in the browser.
struct AuthenticatedWebView: UIViewRepresentable {
    let url: URL
    let cookies: [HTTPCookie]
    let flow: WebFlow
    let environment: AppEnvironment
    /// A flow ended on this frontend page (called once).
    var onFinish: (URL) -> Void = { _ in }
    /// Another site: not loaded here. Default: opened in the browser.
    var onLeave: ((URL) -> Void)?
    @Binding var isLoading: Bool

    func makeCoordinator() -> Coordinator {
        Coordinator(flow: flow, environment: environment, onFinish: onFinish, onLeave: onLeave,
                    isLoading: $isLoading)
    }

    /// Whether a navigation takes the page (not a frame inside it) to a web
    /// address outside `hosts` and `flowHosts`. `inFrame`: the navigation is for
    /// a frame inside the page. Other schemes (about:, blob:, data:) are not web
    /// addresses. `flowHosts` count over https only; hosts match exactly.
    static func leaves(_ url: URL, inFrame: Bool, hosts: Set<String>, flowHosts: Set<String> = []) -> Bool {
        guard !inFrame, let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
            return false
        }
        guard let host = url.host?.lowercased() else { return true }
        if hosts.contains(host) { return false }
        return !(scheme == "https" && flowHosts.contains(host))
    }

    func makeUIView(context: Context) -> WKWebView {
        makeWebView(delegate: context.coordinator)
    }

    /// The sheet's web view, on the web sheets' one store of the run
    /// (`WebSheetStore`): the store is emptied, then given the app's cookies
    /// (`WebFlow.webViewCookies`), then `url` loads. So an attempt carries
    /// the sign-in and nothing of an earlier attempt (X's login).
    func makeWebView(delegate: WKNavigationDelegate? = nil) -> WKWebView {
        let webView = WKWebView(frame: .zero, configuration: WebSheetStore.configuration())
        webView.navigationDelegate = delegate
        webView.allowsBackForwardNavigationGestures = true
        webView.isOpaque = false
        webView.backgroundColor = LooreColor.bgDeepUI
        let request = URLRequest(url: url)
        WebSheetStore.prepare(cookies: WebFlow.webViewCookies(cookies, host: environment.host)) {
            webView.load(request)
        }
        return webView
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate {
        let flow: WebFlow
        let environment: AppEnvironment
        let onFinish: (URL) -> Void
        let onLeave: ((URL) -> Void)?
        @Binding var isLoading: Bool
        private var finished = false

        init(flow: WebFlow, environment: AppEnvironment, onFinish: @escaping (URL) -> Void,
             onLeave: ((URL) -> Void)?, isLoading: Binding<Bool>) {
            self.flow = flow
            self.environment = environment
            self.onFinish = onFinish
            self.onLeave = onLeave
            _isLoading = isLoading
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = navigationAction.request.url else {
                decisionHandler(.cancel)
                return
            }
            // No target frame: a link that asks for a new window, which opens in the browser.
            let opensNewWindow = navigationAction.targetFrame == nil
            let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? true
            switch flow.decide(url, isMainFrame: isMainFrame, opensNewWindow: opensNewWindow, environment: environment) {
            case .allow:
                decisionHandler(.allow)
            case .block:
                decisionHandler(.cancel)
            case .leave(let other):
                decisionHandler(.cancel)
                if let onLeave { onLeave(other) } else { UIApplication.shared.open(other) }
            case .finish(let landing):
                decisionHandler(.cancel)
                guard !finished else { return }
                finished = true
                onFinish(landing)
            }
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            isLoading = true
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            isLoading = false
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            isLoading = false
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            isLoading = false
        }
    }
}

/// Sites outside Loore that a signed-in web page sends the person through and
/// that send them back to Loore: the round trip completes inside the web view,
/// where the session is. Exact hosts, https only; any other site opens in the
/// system browser.
enum SessionWebFlowHosts {
    /// Subscribing on the web Account page: the page Stripe gives for a checkout
    /// session (`create_checkout_session`, backend/utils/stripe_billing.py).
    static let stripeCheckout = "checkout.stripe.com"
    /// "Manage subscription" on the web Account page: the page Stripe gives for
    /// a billing portal session (`create_portal_session`, same file).
    static let stripeBillingPortal = "billing.stripe.com"
    /// Connect X on the web References page: where the backend sends the browser
    /// (`X_AUTHORIZE_URL`, backend/routes/external.py).
    static let xAuthorize = "twitter.com"
    /// Connect X: the host X itself continues the authorisation on (twitter.com
    /// redirects there).
    static let xAuthorizeContinued = "x.com"

    static let all: Set<String> = [stripeCheckout, stripeBillingPortal, xAuthorize, xAuthorizeContinued]

    /// X's domains. The X flows (Sign in with X, Connect X, the X bookmarks
    /// connect) go through X's sites besides Loore: flask-dance's OAuth 1 page
    /// (`https://api.twitter.com/oauth/authorize`, `make_twitter_blueprint`,
    /// backend/oauth.py) and `api.x.com`, where X moves it; `X_AUTHORIZE_URL`
    /// for the bookmarks (`twitter.com`, backend/routes/external.py); and
    /// x.com, where X signs the person in (password, 2-step code, checks) and
    /// continues.
    static let xDomains: Set<String> = [xAuthorize, xAuthorizeContinued]

    /// x.com, twitter.com or any subdomain of either: the test X's own web
    /// client uses for its hosts. Every such host is X's; t.co (X's link
    /// shortener) is not one of them.
    static func isX(_ host: String) -> Bool {
        let host = host.lowercased()
        return xDomains.contains { host == $0 || host.hasSuffix("." + $0) }
    }
}

/// The sheet that hosts a `WebPresentation`.
struct WebPresentationView: View {
    let presentation: WebPresentation
    let cookies: [HTTPCookie]
    /// The signed-in page stays on its hosts (`WebFlow.sessionPage`); other sites open in the browser.
    let environment: AppEnvironment
    @Environment(\.dismiss) private var dismiss
    @State private var isLoading = true

    var body: some View {
        switch presentation.kind {
        case .safari:
            SafariView(url: presentation.url)
                .ignoresSafeArea()
        case .authenticated:
            NavigationStack {
                AuthenticatedWebView(url: presentation.url, cookies: cookies, flow: .sessionPage,
                                     environment: environment, isLoading: $isLoading)
                    .ignoresSafeArea(edges: .bottom)
                    .navigationTitle(presentation.title ?? "")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button("Done") { dismiss() }
                        }
                        ToolbarItem(placement: .principal) {
                            HStack(spacing: 8) {
                                Text(presentation.title ?? "")
                                    .font(LooreFont.sans(15, .regular))
                                    .foregroundStyle(LooreColor.textPrimary)
                                if isLoading { ProgressView().controlSize(.small) }
                            }
                        }
                    }
            }
        }
    }
}
