import SwiftUI

/// The tab shell (design doc §5): Home, Artifacts, Log, Commons (flagged), More.
/// No badges or counts on tabs (docs/LOORE-ESSENCE.md: nothing counts the user).
struct MainTabView: View {
    @Environment(AppState.self) private var app

    var body: some View {
        @Bindable var router = app.router
        TabView(selection: $router.selectedTab) {
            TabStack(tab: .reflect) { HomeView() }
                .tabItem { Label { Text(AppTab.reflect.title) } icon: { Image(uiImage: TabIcons.reflect) } }
                .tag(AppTab.reflect)
                .accessibilityIdentifier("tab.reflect")

            TabStack(tab: .artifacts) { WorkspaceView() }
                .tabItem { Label(AppTab.artifacts.title, systemImage: "doc.text").environment(\.symbolVariants, .none) }
                .tag(AppTab.artifacts)

            TabStack(tab: .log) { RecordsTabRoot() }
                .tabItem { Label(AppTab.log.title, systemImage: "book.closed").environment(\.symbolVariants, .none) }
                .tag(AppTab.log)

            if app.capabilities.showsCommons {
                TabStack(tab: .commons) { CommonsView() }
                    .tabItem { Label(AppTab.commons.title, systemImage: "person.2").environment(\.symbolVariants, .none) }
                    .tag(AppTab.commons)
            }

            TabStack(tab: .more) { MoreView() }
                .tabItem { Label(AppTab.more.title, systemImage: "ellipsis").environment(\.symbolVariants, .none) }
                .tag(AppTab.more)
        }
        // A node is loading from any screen (a thread, Text mode, the Log, Write
        // New Entry): the screen stays, with the spinner, until the node's page opens.
        .overlay { NodeOpeningSpinner() }
        .onChange(of: app.capabilities.showsCommons) { _, shows in
            if !shows && app.router.selectedTab == .commons { app.router.selectedTab = .reflect }
        }
    }
}

/// One tab's `NavigationStack`, bound to the router's path for that tab.
struct TabStack<Root: View>: View {
    let tab: AppTab
    @ViewBuilder var root: () -> Root
    @Environment(AppState.self) private var app

    var body: some View {
        let path = Binding(
            get: { app.router.path(for: tab) },
            set: { app.router.setPath($0, for: tab) }
        )
        // At the top of each page, under its navigation bar as the web's under
        // its own: a deletion of the content that waits or runs (#268), on every
        // page but Account; the free days end soon (#849), not on Voice or a thread.
        NavigationStack(path: path) {
            root()
                .safeAreaInset(edge: .top, spacing: 0) { PageTopNotices(route: nil) }
                .navigationDestination(for: AppRoute.self) { route in
                    RouteDestination(route: route)
                        .safeAreaInset(edge: .top, spacing: 0) { PageTopNotices(route: route) }
                }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) { MiniPlayerView() }
    }
}

/// The notices at the top of a page, in the web's order (`App.js`): the
/// content deletion's status bar, then the free period's line.
private struct PageTopNotices: View {
    let route: AppRoute?

    var body: some View {
        VStack(spacing: 0) {
            DataDeletionNoticeBar(route: route)
            FreePeriodNoticeBar(route: route)
        }
    }
}

/// Maps a route to its screen. `PlaceholderScreen` remains only for routes
/// that never push (admin, waitlist, web pages open as sheets).
struct RouteDestination: View {
    let route: AppRoute

    /// A link to a call opens Voice, in the same thread, where live calls are off (the
    /// web's `CallPage`). Asked before the router, which gives each Voice page its number.
    static func shown(_ route: AppRoute, liveCall: Bool) -> AppRoute {
        guard case .call(let nodeId) = route, !liveCall else { return route }
        return .voice(parentId: nodeId, resumeLLMId: nil, glean: false)
    }

    var body: some View {
        switch route {
        case .home:
            HomeView()
        case .account(let anchor):
            AccountView(anchor: anchor)
        case .voice(let parentId, let resumeLLMId, let glean, let opening):
            // A new page per opening (`AppRoute.voice`).
            VoiceView(parentId: parentId, resumeLLMId: resumeLLMId, glean: glean, opening: opening).id(opening)
        case .call(let nodeId):
            CallView(nodeId: nodeId)
        case .thread(let id, let awaitLLM):
            // A new page per node: a route replaced by another node's (a failed reply,
            // a delete) would otherwise keep the old page and its model. Keyed by the
            // id alone, so dropping a consumed `awaitLLM` keeps the page.
            ThreadView(nodeId: id, awaitLLM: awaitLLM).id(id)
        case .log:
            LogView()
        case .textMode(let glean):
            TextModeView(glean: glean)
        case .profile, .todo, .artifacts, .newArtifact:
            WorkspaceView(pinned: route.workspaceDocument)
        case .references(let anchor):
            ReferencesView(anchor: anchor)
        case .reference(let id, let fromNode):
            ReferenceDetailView(itemId: id, fromNode: fromNode)
        case .errand(let id):
            ErrandView(errandId: id).id(id)
        case .prompts:
            PromptsView()
        case .prompt(let key):
            PromptDetailView(promptKey: key)
        case .importData:
            ImportView()
        case .share:
            ShareView()
        case .commons:
            CommonsView()
        case .circles:
            CirclesView()
        case .sharedWithYou:
            SharedWithYouView()
        case .welcome:
            WelcomeView()
        case .confirmEmail(let token):
            ConfirmEmailView(token: token)
        case .confirmAccountDeletion(let token):
            ConfirmAccountDeletionView(token: token)
        default:
            PlaceholderScreen(route: route)
        }
    }
}

/// Template tab icons drawn from the web's own marks.
enum TabIcons {
    /// The Loore ECG mark as a template image for the Reflect tab.
    @MainActor static let reflect: UIImage = {
        let renderer = ImageRenderer(content: LooreLogo(size: 26, color: .black))
        renderer.scale = UIScreen.main.scale
        return (renderer.uiImage ?? UIImage(systemName: "waveform")!).withRenderingMode(.alwaysTemplate)
    }()
}
