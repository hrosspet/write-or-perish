import SwiftUI

/// A screen whose native version arrives in a later milestone. It says so
/// calmly and offers the web page in an authenticated web view meanwhile.
/// Delete a route's case from `RouteDestination` when its native screen lands.
struct PlaceholderScreen: View {
    let route: AppRoute
    @Environment(AppState.self) private var app

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(title: route.screenTitle)
                if case .commons = route, !app.capabilities.showsCommons {
                    Text("Not available.")
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.textMuted)
                } else {
                    Text("This part of Loore isn't in the app yet. It works on the web in the meantime.")
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.textSecondary)
                        .lineSpacing(5)
                        .fixedSize(horizontal: false, vertical: true)
                    if let path = route.webPath {
                        Button("Open on the web") {
                            app.router.presentedWeb = WebPresentation(
                                url: app.environment.frontendURL(path: path),
                                kind: .authenticated,
                                title: route.screenTitle)
                        }
                        .buttonStyle(.loorePrimary)
                        .accessibilityIdentifier("placeholder.openWeb")
                    }
                }
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.top, 24)
            .looreReadableWidth()
        }
        .loorePageBackground()
        .navigationBarTitleDisplayMode(.inline)
        .accessibilityIdentifier("placeholder.\(route.screenTitle)")
    }
}

extension AppRoute {
    /// Title the screen shows (the web's page titles).
    var screenTitle: String {
        switch self {
        case .home: return "Home"
        case .voice: return "Voice"
        case .call: return "Call"
        case .textMode: return "Text"
        case .log: return "Log"
        case .thread: return "Thread"
        case .profile: return "Profile"
        case .todo: return "Todo"
        case .artifacts(let kind): return kind.map(Self.artifactTitle) ?? "Artifacts"
        case .newArtifact: return "New artifact"
        case .references: return "References"
        case .reference: return "Reference"
        case .errand: return "Errand"
        case .prompts: return "Prompts"
        case .prompt: return "Prompt"
        case .account: return "Account"
        case .importData: return "Import Data"
        case .share: return "Share"
        case .commons: return "Commons"
        case .circles: return "Your circles"
        case .sharedWithYou: return "Shared with you"
        case .admin: return "Admin"
        case .welcome: return "Welcome"
        case .confirmEmail: return "Confirm email"
        case .confirmAccountDeletion: return "Delete my account"
        case .waitlist: return "Loore"
        case .voiceChoice: return VoiceChoice.title
        case .webPage, .browserPage: return "Loore"
        case .external(let url): return url.host ?? "Link"
        }
    }

    private static func artifactTitle(_ kind: String) -> String {
        switch kind {
        case "memory": return "Memory"
        case "scratchpad": return "Scratchpad"
        case "predictions": return "Predictions"
        case "ai_preferences": return "AI Interaction Preferences"
        case "intentions": return "Intentions"
        default: return kind
        }
    }

    /// The web path for this route (for the "Open on the web" fallback and share links).
    var webPath: String? {
        switch self {
        case .home: return "/"
        case .voice(let parent, let resume, let glean, _):
            var items: [String] = []
            if let resume { items.append("resume=\(resume)") }
            if let parent { items.append("parent=\(parent)") }
            if glean { items.append("glean=1") }
            return "/voice" + (items.isEmpty ? "" : "?" + items.joined(separator: "&"))
        case .call(let node): return node.map { "/call?node=\($0)" } ?? "/call"
        case .textMode(let glean): return glean ? "/textmode?glean=1" : "/textmode"
        case .log: return "/log"
        case .thread(let id, _): return "/node/\(id)"
        case .profile: return "/profile"
        case .todo: return "/todo"
        case .artifacts(let kind): return kind.map { "/artifacts/\($0)" } ?? "/artifacts"
        case .newArtifact: return "/artifacts?create=1"
        case .references(let anchor): return "/references" + (anchor.map { "#\($0)" } ?? "")
        case .reference(let id, _): return "/references/\(id)"
        case .errand(let id): return "/errands/\(id)"
        case .prompts: return "/prompts"
        case .prompt(let key): return "/prompts/\(key)"
        case .account(let anchor): return "/account" + (anchor.map { "#\($0)" } ?? "")
        case .importData: return "/import"
        case .share: return "/share"
        case .commons: return "/commons"
        case .circles: return "/circles"
        case .sharedWithYou: return "/shared"
        case .admin: return "/admin"
        case .welcome: return "/welcome"
        case .confirmEmail(let token): return "/confirm-email" + (token.map { "?token=\($0)" } ?? "")
        case .confirmAccountDeletion(let token):
            return "/confirm-account-deletion" + (token.map { "?token=\($0)" } ?? "")
        case .waitlist: return "/beta-thank-you"
        case .voiceChoice: return "/account/voice"
        case .webPage(let path): return path
        case .browserPage, .external: return nil
        }
    }
}
