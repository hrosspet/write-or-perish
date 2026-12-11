import SwiftUI
import WebKit

/// A signed-in web flow that ends on a frontend page (design doc §6: Connect X
/// and the X bookmarks connect). The web view carries the app's cookies; when
/// it is about to open a frontend page, the navigation is cancelled, the sheet
/// closes and `onLanding` gets that URL (e.g. `/account?x_login=linked#x`).
/// The pages stay on Loore's and X's own addresses (`WebFlow.decide`); any
/// other link opens in the browser.
struct CookieWebFlowSheet: View {
    /// `.xConnect` or `.xBookmarksConnect`.
    let flow: WebFlow
    let onLanding: (URL) -> Void

    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var isLoading = true

    var body: some View {
        NavigationStack {
            Group {
                if let startURL = flow.startURL(for: app.environment) {
                    AuthenticatedWebView(url: startURL, cookies: app.api.backendCookies(), flow: flow,
                                         environment: app.environment, onFinish: finish, isLoading: $isLoading)
                }
            }
            .ignoresSafeArea(edges: .bottom)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .principal) {
                    HStack(spacing: 8) {
                        Text(flow.title)
                            .font(LooreFont.sans(15, .regular))
                            .foregroundStyle(LooreColor.textPrimary)
                        if isLoading { ProgressView().controlSize(.small) }
                    }
                }
            }
        }
    }

    private func finish(_ url: URL) {
        DispatchQueue.main.async {
            onLanding(url)
            dismiss()
        }
    }

    /// A query value of a landing URL (`x_login`, `x_connect`).
    static func query(_ url: URL, _ name: String) -> String? {
        URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == name }?.value
    }
}
