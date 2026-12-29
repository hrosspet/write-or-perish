import Foundation

/// The app's tabs (design doc §5): the web NavBar as a bottom tab bar.
enum AppTab: String, CaseIterable, Hashable, Sendable {
    case reflect, artifacts, log, commons, more

    var title: String {
        switch self {
        // "Home", not "Reflect" (#436, Peter 2026-10-09): the home screen has a
        // Reflect card of its own. The case keeps its name (test identifiers).
        case .reflect: return "Home"
        case .artifacts: return "Artifacts"
        case .log: return "Log"
        case .commons: return "Commons"
        case .more: return "More"
        }
    }
}

/// Every in-app destination, parsed from the web's paths (map A §1) so links
/// in markdown, notifications and changelog entries open native screens.
enum AppRoute: Hashable, Sendable {
    case home
    /// `glean`: opened from the Glean card (`?glean=1`, #435), or continuing a
    /// thread started there: the thread offers the Glean button.
    /// `opening`: given by the router, another one for each Voice page it opens. A
    /// stack keeps the page of a route that stands there again, and the page kept its
    /// old conversation: "Voice Mode" in one thread went on in another.
    case voice(parentId: Int?, resumeLLMId: Int?, glean: Bool = false, opening: Int = 0)
    /// A live call (`docs/LIVE-CALL.md`): `node` the thread it goes on in, or
    /// nil for a new one.
    case call(nodeId: Int?)
    /// `glean`: opened from the Glean card (`/textmode?glean=1`): the new
    /// thread is marked as a Glean thread.
    case textMode(glean: Bool = false)
    case log
    case thread(id: Int, awaitLLM: Int?)
    case profile
    case todo
    /// nil = the web's default kind (`memory`).
    case artifacts(kind: String?)
    /// `/artifacts?create=1`: the new-artifact form.
    case newArtifact
    /// `anchor` is the web hash of a part of the "+" sheet's "Add from other
    /// sources": `sources`, `x-bookmarks`, `clipper` or `pdf`; it opens the
    /// sheet with the disclosure expanded at that part (`SaveSheetTarget`).
    case references(anchor: String?)
    /// `fromNode`: the reply whose quote card opened it; the page logs its
    /// open mark against that reply (#352). nil from the list or search.
    case reference(id: Int, fromNode: Int? = nil)
    /// One errand's own screen (`/errands/<id>`, A.240).
    case errand(id: Int)
    case prompts
    case prompt(key: String)
    /// `anchor` is the web hash: email, x, model, references, ai-usage, craft.
    case account(anchor: String?)
    /// The Import page: the person's own writing only.
    case importData
    case share
    case commons
    /// Circles: "Your circles" (`/circles`) and "Shared with you" (`/shared`).
    case circles
    case sharedWithYou
    case admin
    case welcome
    case confirmEmail(token: String?)
    /// The emailed link that confirms an account deletion (#269).
    case confirmAccountDeletion(token: String?)
    case waitlist
    /// "Loore's voice" (`/account/voice`): a web page with the app's sign-in, like Admin.
    case voiceChoice
    /// Marketing and public pages shown as web views (`/@user`, `/vision`, …).
    /// `path` may end in the web hash of a part of the page.
    case webPage(path: String)
    /// A public page of Loore that opens in the phone's own browser, never as a
    /// page inside the app (`/pricing`).
    case browserPage(URL)
    /// A link to another site.
    case external(URL)

    /// Parses a link: absolute `http(s)` URLs on Loore's own hosts and relative
    /// paths become in-app routes; other URLs become `.external`.
    /// Mirrors `utils/nodeLinks.js` (loore.org, www, staging, same origin, relative).
    static func parse(_ link: String, environment: AppEnvironment) -> AppRoute? {
        let trimmed = link.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if trimmed.hasPrefix("/") && !trimmed.hasPrefix("//") {
            guard let components = URLComponents(string: trimmed) else { return nil }
            return route(for: components, environment: environment)
        }
        guard let url = URL(string: trimmed), let scheme = url.scheme?.lowercased() else { return nil }
        if scheme == "http" || scheme == "https" {
            if let host = url.host?.lowercased(), environment.ownHosts.contains(host),
               let components = URLComponents(url: url, resolvingAgainstBaseURL: false) {
                return route(for: components, environment: environment)
            }
            return .external(url)
        }
        return .external(url)
    }

    /// `(username, slug)` of a public permalink path `/@username/slug` (web `PermalinkRoute`).
    static func permalink(in path: String) -> (username: String, slug: String)? {
        let parts = path.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
        guard parts.count == 2, parts[0].hasPrefix("@"), parts[0].count > 1, !parts[1].isEmpty else { return nil }
        return (String(parts[0].dropFirst()), parts[1])
    }

    /// The node id of a thread link, if `link` is one (`/node/<id>` on an own host).
    static func nodeId(inLink link: String, environment: AppEnvironment) -> Int? {
        if case .thread(let id, _) = parse(link, environment: environment) { return id }
        return nil
    }

    private static func route(for components: URLComponents, environment: AppEnvironment) -> AppRoute {
        let parts = components.path.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
        let query = Dictionary(
            (components.queryItems ?? []).compactMap { item in item.value.map { (item.name, $0) } },
            uniquingKeysWith: { first, _ in first }
        )
        let anchor = components.fragment.flatMap { $0.isEmpty ? nil : $0 }
        func int(_ key: String) -> Int? { query[key].flatMap(Int.init) }

        guard let first = parts.first else { return .home }
        if first.hasPrefix("@") {
            return first.count > 1 ? .webPage(path: components.path) : .home
        }
        switch (first, parts.count) {
        case ("node", 2):
            if let id = Int(parts[1]) { return .thread(id: id, awaitLLM: int("awaitLlm")) }
            return .home
        case ("voice", 1):
            return .voice(parentId: int("parent"), resumeLLMId: int("resume"), glean: query["glean"] == "1")
        case ("call", 1): return .call(nodeId: int("node"))
        case ("textmode", 1): return .textMode(glean: query["glean"] == "1")
        case ("log", 1), ("feed", 1): return .log
        case ("profile", 1), ("dashboard", 1): return .profile
        case ("dashboard", 2): return .webPage(path: "/@\(parts[1])")
        case ("todo", 1): return .todo
        case ("artifacts", 1): return query["create"] == "1" ? .newArtifact : .artifacts(kind: nil)
        case ("artifacts", 2): return .artifacts(kind: parts[1])
        case ("ai-preferences", 1): return .artifacts(kind: "ai_preferences")
        case ("references", 1):
            // The X connect callback (`?x_connect=ok|failed`) opens the X Bookmarks card.
            return .references(anchor: anchor ?? (query["x_connect"] != nil ? "x-bookmarks" : nil))
        case ("references", 2):
            if let id = Int(parts[1]) { return .reference(id: id) }
            return .references(anchor: nil)
        case ("errands", 2):
            if let id = Int(parts[1]) { return .errand(id: id) }
            return .home
        case ("prompts", 1): return .prompts
        case ("prompts", 2): return .prompt(key: parts[1])
        case ("account", 1): return .account(anchor: anchor)
        case ("account", 2) where parts[1] == "voice": return .voiceChoice
        case ("import", 1):
            // The X Bookmarks card moved to References: old "X disconnected"
            // notifications link `/import#x-bookmarks`, and an X connect that
            // started before the move comes back to `/import?x_connect=…`.
            if anchor == "x-bookmarks" || query["x_connect"] != nil { return .references(anchor: "x-bookmarks") }
            return .importData
        case ("share", 1): return .share
        case ("commons", 1): return .commons
        case ("circles", 1): return .circles
        case ("shared", 1): return .sharedWithYou
        case ("admin", 1): return .admin
        case ("welcome", 1): return .welcome
        case ("confirm-email", 1): return .confirmEmail(token: query["token"])
        case ("confirm-account-deletion", 1): return .confirmAccountDeletion(token: query["token"])
        case ("beta-thank-you", 1), ("alpha-thank-you", 1): return .waitlist
        case ("landing", 1), ("vision", 1), ("why-loore", 1), ("how-to", 1), ("terms", 1), ("privacy", 1):
            // The Terms and the Privacy Policy are public web pages, as the
            // About pages (the sign-in screen's "Terms" and "Privacy", #440).
            // The hash is kept: the page opens at that part (`/vision#find-your-people`).
            let hash = components.percentEncodedFragment.flatMap { $0.isEmpty ? nil : "#" + $0 }
            return .webPage(path: "/" + first + (hash ?? ""))
        case ("pricing", 1):
            // The address as the link names it; a path is on this environment's site.
            return components.url(relativeTo: environment.frontendOrigin).map { .browserPage($0.absoluteURL) } ?? .home
        case ("login", 1): return .home
        default:
            return .home // the web's catch-all redirects to "/"
        }
    }

    /// The number of a Voice page (`opening`), nil for any other route.
    var voiceOpening: Int? {
        if case .voice(_, _, _, let opening) = self { return opening }
        return nil
    }

    /// The tab a route belongs to when opened from outside a stack.
    /// `nil` = keep the current tab (threads and errands are pushed where they were opened).
    var preferredTab: AppTab? {
        switch self {
        case .home, .voice, .call, .textMode, .welcome, .share: return .reflect
        case .profile, .todo, .artifacts, .newArtifact: return .artifacts
        case .log: return .log
        case .commons: return .commons
        case .account, .importData, .references, .reference, .prompts, .prompt, .admin, .confirmEmail,
             .confirmAccountDeletion, .circles, .sharedWithYou:
            return .more
        case .thread, .errand: return nil
        case .waitlist, .voiceChoice, .webPage, .browserPage, .external: return nil
        }
    }

    /// The address of a link that opens outside the app. The sheet or screen it
    /// was tapped in stays as it is (the changelog, #442).
    var outsideURL: URL? {
        switch self {
        case .browserPage(let url), .external(let url): return url
        default: return nil
        }
    }

    /// Voice on a thread (`parent` / `resume`) opened from another tab: Reflect
    /// takes over the screens it was opened from, so Back returns to the thread,
    /// as on the web. Pushed onto Reflect's own stack it landed on that tab's older
    /// screens, and Back led into them.
    var carriesItsThreadToReflect: Bool {
        if case .voice(let parentId, let resumeLLMId, _, _) = self { return parentId != nil || resumeLLMId != nil }
        return false
    }

    /// Routes that are a tab's root screen (opening them pops that tab to root).
    /// The documents workspace (Profile, Todo, artifacts) is the Artifacts tab's
    /// root; the router switches its document in place (web `ArtifactsNav`).
    var isTabRoot: Bool {
        switch self {
        case .home, .profile, .todo, .artifacts, .newArtifact, .log, .commons: return true
        default: return false
        }
    }

    /// The workspace document a Profile/Todo/artifact route selects.
    var workspaceDocument: WorkspaceDocument? {
        switch self {
        case .profile: return .profile
        case .todo: return .todo
        case .artifacts(let kind): return .artifact(kind ?? "memory")
        case .newArtifact: return .create
        default: return nil
        }
    }

    /// Routes shown as web pages, modally or in the browser, rather than pushed.
    var isWebPresentation: Bool {
        switch self {
        case .webPage, .browserPage, .external: return true
        default: return false
        }
    }
}
