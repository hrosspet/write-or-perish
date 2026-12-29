import Foundation
import Observation
import UIKit

/// A page shown in a sheet: a public web page (Safari view) or an authenticated
/// web view carrying the app's cookies (Admin, Loore's voice, Connect X).
struct WebPresentation: Identifiable, Hashable {
    enum Kind: Hashable { case safari, authenticated }

    var id = UUID()
    var url: URL
    var kind: Kind
    var title: String?
}

/// A document of the Artifacts workspace (map E §1).
enum WorkspaceDocument: Hashable, Sendable {
    case profile
    case todo
    case artifact(String)
    /// The new-artifact form (`/artifacts?create=1`).
    case create
}

/// Tab selection and per-tab navigation stacks (design doc §5).
@MainActor
@Observable
final class Router {
    var selectedTab: AppTab = .reflect
    /// Each tab's pushed routes (its `NavigationStack` path).
    var paths: [AppTab: [AppRoute]] = [:]
    var presentedWeb: WebPresentation?
    /// The document the Artifacts tab's workspace shows (web `/profile`, `/todo`,
    /// `/artifacts/:kind`); bubbles and routes switch it in place.
    var workspace: WorkspaceDocument = .profile
    /// The Log tab's page (web `RecordsHeader`): the Log or References; the
    /// header of either switches it in place.
    var records: RecordsPage = .log
    /// Hands an address to the phone's own browser (a test takes its place).
    @ObservationIgnored var openInBrowser: (URL) -> Void = { UIApplication.shared.open($0) }

    /// How many Voice pages were opened. Never set back: a number stands for one page.
    @ObservationIgnored private var voiceOpenings = 0
    /// Their routes, to open a page again whose recording still runs (`showVoice`).
    @ObservationIgnored private var voicePages: [Int: AppRoute] = [:]

    /// `route`, a Voice page with a number of its own.
    private func numbered(_ route: AppRoute) -> AppRoute {
        guard case .voice(let parentId, let resumeLLMId, let glean, _) = route else { return route }
        voiceOpenings += 1
        let page = AppRoute.voice(parentId: parentId, resumeLLMId: resumeLLMId, glean: glean, opening: voiceOpenings)
        voicePages[voiceOpenings] = page
        return page
    }

    /// Shows the Voice page with this number: closes what stands over it, or, when it is in
    /// no stack any more (Home was tapped with a thread over it), opens it again over the
    /// thread it began in.
    func showVoice(_ opening: Int) {
        let path = paths[.reflect] ?? []
        if let place = path.lastIndex(where: { $0.voiceOpening == opening }) {
            paths[.reflect] = Array(path[...place])
        } else if let page = voicePages[opening], case .voice(let parentId, let resumeLLMId, _, _) = page {
            let thread = (parentId ?? resumeLLMId).map { [AppRoute.thread(id: $0, awaitLLM: nil)] } ?? []
            paths[.reflect] = thread + [page]
        } else {
            return
        }
        selectedTab = .reflect
    }

    func path(for tab: AppTab) -> [AppRoute] {
        paths[tab] ?? []
    }

    func setPath(_ path: [AppRoute], for tab: AppTab) {
        paths[tab] = path
    }

    func popToRoot(_ tab: AppTab? = nil) {
        paths[tab ?? selectedTab] = []
    }

    /// Pops the top screen of the current tab (the web's `navigate(-1)`).
    func pop() {
        guard var path = paths[selectedTab], !path.isEmpty else { return }
        path.removeLast()
        paths[selectedTab] = path
    }

    /// The route under the top of the current tab's stack.
    var previousRoute: AppRoute? {
        let path = paths[selectedTab] ?? []
        return path.count >= 2 ? path[path.count - 2] : nil
    }

    /// Pushes `route` on the current tab, whatever tab it would open in by itself:
    /// a tweet card's reference page opens over its thread, and Back returns there
    /// (web: "‹ Today's gleanings", #435).
    func push(_ route: AppRoute) {
        paths[selectedTab, default: []].append(route)
    }

    /// Replaces the top of the current tab's stack (`navigate(…, {replace: true})`).
    /// On a tab root, pushes instead.
    func replaceTop(with route: AppRoute) {
        let route = numbered(route)
        var path = paths[selectedTab] ?? []
        if path.isEmpty { path.append(route) } else { path[path.count - 1] = route }
        paths[selectedTab] = path
    }

    /// Swaps the last occurrence of `old` in the current tab's stack for `new`
    /// (drops a consumed `?awaitLlm=` so a back step does not repeat the hand-off).
    func replaceLast(_ old: AppRoute, with new: AppRoute) {
        guard var path = paths[selectedTab], let index = path.lastIndex(of: old) else { return }
        path[index] = new
        paths[selectedTab] = path
    }

    enum ExternalHandling: Equatable { case safari, system, ignore }

    /// How an outside link opens. `SFSafariViewController` raises an exception
    /// for anything but http(s) (review M16: a reference URL without a scheme
    /// crashed the app), so other links never reach it: `mailto:` goes to the
    /// system, everything else (no scheme, other apps' schemes) is ignored.
    static func externalHandling(_ url: URL) -> ExternalHandling {
        switch url.scheme?.lowercased() {
        case "http", "https": return url.host?.isEmpty == false ? .safari : .ignore
        case "mailto": return .system
        default: return .ignore
        }
    }

    /// Opens an outside link in Safari or Mail under the same allowlist, for a
    /// sheet the in-app Safari view cannot cover (the Updates sheet). Other
    /// schemes are ignored (#442).
    static func openOutsideApp(_ url: URL) {
        openOutsideApp(url) { UIApplication.shared.open($0) }
    }

    static func openOutsideApp(_ url: URL, opener: (URL) -> Void) {
        switch externalHandling(url) {
        case .safari, .system: opener(url)
        case .ignore: break
        }
    }

    func reset() {
        selectedTab = .reflect
        paths = [:]
        voicePages = [:]
        presentedWeb = nil
        workspace = .profile
        records = .log
    }

    /// The Log / References header's other name (web `RecordsHeader`'s link).
    /// In the Log tab the page switches in place. From References opened
    /// elsewhere (More, a link), "Log" opens the Log tab at the Log.
    func switchRecords(to page: RecordsPage, inLogTab: Bool) {
        if inLogTab {
            records = page
        } else if page == .log {
            records = .log
            selectedTab = .log
            paths[.log] = []
        } else {
            push(.references(anchor: nil))
        }
    }

    /// The Log tab is the one shown and its page is References.
    var logTabShowsReferences: Bool { selectedTab == .log && records == .references }

    /// Back to the References list a reference page was opened from: the route
    /// under it (a pushed References), else the Log tab's References page, the
    /// tab's root. False when no list is in this tab's stack.
    @discardableResult
    func popToReferencesList() -> Bool {
        if case .references? = previousRoute {
            pop()
            return true
        }
        if logTabShowsReferences {
            popToRoot(.log)
            return true
        }
        return false
    }

    /// Opens `route`: switches to its tab and pushes it, or presents it as a web page.
    /// `commonsAvailable` hides the Commons tab when the user lacks `share_v1_enabled`.
    func open(_ route: AppRoute, environment: AppEnvironment, commonsAvailable: Bool) {
        switch route {
        case .webPage(let path):
            presentedWeb = WebPresentation(url: environment.frontendURL(path: path), kind: .safari)
            return
        case .browserPage(let url):
            Self.openOutsideApp(url, opener: openInBrowser)
            return
        case .external(let url):
            switch Self.externalHandling(url) {
            case .safari: presentedWeb = WebPresentation(url: url, kind: .safari)
            case .system: UIApplication.shared.open(url)
            case .ignore: break
            }
            return
        case .admin:
            selectedTab = .more
            presentedWeb = WebPresentation(url: environment.frontendURL(path: "/admin"),
                                           kind: .authenticated, title: "Admin")
            return
        case .voiceChoice:
            // Over the screen it was opened from: Done returns there.
            presentedWeb = WebPresentation(url: environment.frontendURL(path: "/account/voice"),
                                           kind: .authenticated, title: VoiceChoice.title)
            return
        case .waitlist:
            return
        default:
            break
        }

        let route = numbered(route)
        let from = selectedTab
        var tab = route.preferredTab ?? selectedTab
        if tab == .commons && !commonsAvailable { tab = .reflect }
        // A reference opened while the Log tab shows References (a card, the
        // Save sheet, a search result) opens in the Log tab, and Back returns
        // to that list; it does not jump to More (review of PR 912).
        if case .reference = route, logTabShowsReferences { tab = .log }
        selectedTab = tab
        if route.carriesItsThreadToReflect && tab != from {
            // The other tab keeps its stack; Reflect's older screens are replaced.
            paths[tab] = (paths[from] ?? []) + [route]
        } else if let document = route.workspaceDocument, tab == .artifacts {
            paths[tab] = []
            workspace = document
        } else if route.isTabRoot && route.preferredTab == tab {
            paths[tab] = []
            if case .log = route { records = .log }
        } else {
            // Includes `.commons` without the flag: pushed on Reflect, where it
            // shows the web's "Not available." screen.
            paths[tab, default: []].append(route)
        }
    }
}
