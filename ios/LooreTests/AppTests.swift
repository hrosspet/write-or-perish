import XCTest
import SwiftUI
@testable import Loore

/// Link routing, a superset of `utils/nodeLinks.test.js` recognition cases.
final class AppRouteTests: XCTestCase {
    private let env = AppEnvironment.production

    func testNodeLinksOnOwnHosts() {
        for link in ["https://loore.org/node/42", "https://www.loore.org/node/42", "https://staging.loore.org/node/42",
                     "/node/42", "http://loore.org/node/42"] {
            XCTAssertEqual(AppRoute.parse(link, environment: env), .thread(id: 42, awaitLLM: nil), link)
            XCTAssertEqual(AppRoute.nodeId(inLink: link, environment: env), 42, link)
        }
        XCTAssertEqual(AppRoute.parse("/node/42?awaitLlm=43", environment: env), .thread(id: 42, awaitLLM: 43))
        XCTAssertEqual(AppRoute.parse("http://localhost:3001/node/7", environment: .local), .thread(id: 7, awaitLLM: nil))
    }

    func testForeignHostsAreExternal() {
        XCTAssertEqual(AppRoute.parse("https://example.com/node/42", environment: env),
                       .external(URL(string: "https://example.com/node/42")!))
        XCTAssertNil(AppRoute.nodeId(inLink: "https://notloore.org/node/42", environment: env))
        XCTAssertEqual(AppRoute.parse("mailto:info@loore.org", environment: env), .external(URL(string: "mailto:info@loore.org")!))
    }

    func testWebPaths() {
        XCTAssertEqual(AppRoute.parse("/account#model", environment: env), .account(anchor: "model"))
        XCTAssertEqual(AppRoute.parse("/import", environment: env), .importData)
        // The X Bookmarks card moved to References: old notification links and the
        // X connect callback of a flow started before the move land there.
        XCTAssertEqual(AppRoute.parse("/import#x-bookmarks", environment: env), .references(anchor: "x-bookmarks"))
        XCTAssertEqual(AppRoute.parse("/import?x_connect=ok", environment: env), .references(anchor: "x-bookmarks"))
        XCTAssertEqual(AppRoute.parse("/references", environment: env), .references(anchor: nil))
        XCTAssertEqual(AppRoute.parse("/references#clipper", environment: env), .references(anchor: "clipper"))
        XCTAssertEqual(AppRoute.parse("/references?x_connect=failed", environment: env),
                       .references(anchor: "x-bookmarks"))
        XCTAssertEqual(AppRoute.parse("/dashboard", environment: env), .profile)
        XCTAssertEqual(AppRoute.parse("/feed", environment: env), .log)
        XCTAssertEqual(AppRoute.parse("/ai-preferences", environment: env), .artifacts(kind: "ai_preferences"))
        XCTAssertEqual(AppRoute.parse("/artifacts/intentions", environment: env), .artifacts(kind: "intentions"))
        XCTAssertEqual(AppRoute.parse("/references/9", environment: env), .reference(id: 9))
        XCTAssertEqual(AppRoute.parse("/prompts/voice", environment: env), .prompt(key: "voice"))
        XCTAssertEqual(AppRoute.parse("/voice?parent=5&resume=6", environment: env), .voice(parentId: 5, resumeLLMId: 6))
        XCTAssertEqual(AppRoute.parse("/confirm-email?token=abc", environment: env), .confirmEmail(token: "abc"))
        XCTAssertEqual(AppRoute.parse("/@seowriter", environment: env), .webPage(path: "/@seowriter"))
        XCTAssertEqual(AppRoute.parse("/@seowriter/a-slug", environment: env), .webPage(path: "/@seowriter/a-slug"))
        XCTAssertEqual(AppRoute.parse("/dashboard/seowriter", environment: env), .webPage(path: "/@seowriter"))
        XCTAssertEqual(AppRoute.permalink(in: "/@seowriter/a-slug")?.username, "seowriter")
        XCTAssertEqual(AppRoute.permalink(in: "/@seowriter/a-slug")?.slug, "a-slug")
        XCTAssertNil(AppRoute.permalink(in: "/@seowriter"))
        XCTAssertNil(AppRoute.permalink(in: "/@/a-slug"))
        XCTAssertEqual(AppRoute.parse("/vision", environment: env), .webPage(path: "/vision"))
        // The hash is kept, so the page opens at that part.
        for link in ["/vision#find-your-people", "https://loore.org/vision#find-your-people"] {
            XCTAssertEqual(AppRoute.parse(link, environment: env), .webPage(path: "/vision#find-your-people"), link)
        }
        // The legal pages (#440) open as web pages, also from a link in an entry.
        XCTAssertEqual(AppRoute.parse("/terms", environment: env), .webPage(path: "/terms"))
        XCTAssertEqual(AppRoute.parse("/privacy", environment: env), .webPage(path: "/privacy"))
        XCTAssertEqual(AppRoute.parse("/somewhere/else", environment: env), .home)
        XCTAssertEqual(AppRoute.parse("/", environment: env), .home)
        XCTAssertNil(AppRoute.parse("", environment: env))
    }

    /// `/pricing` opened Home: it opens in the phone's own browser, at the
    /// address the link names (2026-12-22, the Beta announcement and the Terms).
    func testThePricingPageGoesToThePhonesBrowser() {
        let cases = [
            ("https://loore.org/pricing", "https://loore.org/pricing"),
            ("https://www.loore.org/pricing", "https://www.loore.org/pricing"),
            ("https://loore.org/pricing/", "https://loore.org/pricing/"),
            ("https://loore.org/pricing#levels", "https://loore.org/pricing#levels"),
            ("https://loore.org/pricing?from=changelog", "https://loore.org/pricing?from=changelog"),
            ("https://loore.org/pricing?from=changelog#levels", "https://loore.org/pricing?from=changelog#levels"),
            ("/pricing", "https://loore.org/pricing"),
            ("/pricing#levels", "https://loore.org/pricing#levels"),
            ("/pricing?from=changelog", "https://loore.org/pricing?from=changelog"),
            ("/pricing?from=changelog#levels", "https://loore.org/pricing?from=changelog#levels"),
        ]
        for (link, address) in cases {
            let route = AppRoute.parse(link, environment: env)
            XCTAssertEqual(route, .browserPage(URL(string: address)!), link)
            XCTAssertEqual(route?.outsideURL?.absoluteString, address, "the sheet it was tapped in stays: \(link)")
            XCTAssertNil(route?.preferredTab, link)
        }
        XCTAssertEqual(AppRoute.parse("/pricing", environment: .staging)?.outsideURL?.absoluteString,
                       "https://staging.loore.org/pricing")
        // As on the web, an unknown address below it is Home.
        XCTAssertEqual(AppRoute.parse("/pricing/other", environment: env), .home)
        // A page inside the app closes the sheet first; other sites do not.
        XCTAssertNil(AppRoute.parse("/vision#find-your-people", environment: env)?.outsideURL)
        XCTAssertNotNil(AppRoute.parse("https://example.com", environment: env)?.outsideURL)
    }

    /// The browser gets the page and the app stays where it is: no page or
    /// sheet inside it, no other tab.
    @MainActor
    func testOpeningThePricingPageLeavesTheAppWhereItIs() {
        let router = Router()
        var opened: [String] = []
        router.openInBrowser = { opened.append($0.absoluteString) }
        router.selectedTab = .log
        router.paths[.log] = [.thread(id: 5, awaitLLM: nil)]
        router.open(.browserPage(URL(string: "https://loore.org/pricing")!), environment: env, commonsAvailable: false)
        XCTAssertEqual(opened, ["https://loore.org/pricing"])
        XCTAssertNil(router.presentedWeb)
        XCTAssertEqual(router.selectedTab, .log)
        XCTAssertEqual(router.path(for: .log), [.thread(id: 5, awaitLLM: nil)])

        router.open(.webPage(path: "/vision#find-your-people"), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.presentedWeb?.url.absoluteString, "https://loore.org/vision#find-your-people")
        XCTAssertEqual(opened.count, 1, "the vision stays a page inside the app")
    }

    func testTabs() {
        XCTAssertEqual(AppRoute.profile.preferredTab, .artifacts)
        XCTAssertEqual(AppRoute.todo.preferredTab, .artifacts)
        XCTAssertEqual(AppRoute.account(anchor: nil).preferredTab, .more)
        XCTAssertNil(AppRoute.thread(id: 1, awaitLLM: nil).preferredTab, "threads push on the current tab")
        XCTAssertEqual(AppRoute.voice(parentId: 5, resumeLLMId: 6).preferredTab, .reflect)
        XCTAssertEqual(AppRoute.thread(id: 3, awaitLLM: nil).webPath, "/node/3")
    }

    // Voice Mode on a thread in another tab: Reflect, with Back returning to the thread.
    @MainActor
    func testVoiceFromAnotherTabBringsItsThreadToReflect() {
        let router = Router()
        router.paths[.reflect] = [.voice(parentId: nil, resumeLLMId: nil), .textMode()]
        router.selectedTab = .log
        router.paths[.log] = [.thread(id: 5, awaitLLM: nil), .thread(id: 3, awaitLLM: nil)]
        router.open(.voice(parentId: 3, resumeLLMId: 9), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .reflect)
        XCTAssertEqual(router.path(for: .reflect),
                       [.thread(id: 5, awaitLLM: nil), .thread(id: 3, awaitLLM: nil),
                        .voice(parentId: 3, resumeLLMId: 9, opening: 1)])
        XCTAssertEqual(router.path(for: .log).count, 2, "the Log tab keeps its screens")

        // Within Reflect it is pushed as before; Home's Voice too.
        router.open(.thread(id: 9, awaitLLM: nil), environment: env, commonsAvailable: false)
        router.open(.voice(parentId: 9, resumeLLMId: 10), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.path(for: .reflect).count, 5)
        router.selectedTab = .log
        router.open(.voice(parentId: nil, resumeLLMId: nil), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.path(for: .reflect).last, .voice(parentId: nil, resumeLLMId: nil, opening: 3))
        XCTAssertEqual(router.path(for: .reflect).count, 6, "Home's Voice is pushed on Reflect's stack")
    }

    @MainActor
    func testRouterOpens() {
        let router = Router()
        router.selectedTab = .log
        router.open(.thread(id: 5, awaitLLM: nil), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .log)
        XCTAssertEqual(router.path(for: .log), [.thread(id: 5, awaitLLM: nil)])

        router.open(.profile, environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .artifacts)
        XCTAssertEqual(router.path(for: .artifacts), [])

        router.open(.commons, environment: env, commonsAvailable: false)
        XCTAssertEqual(router.selectedTab, .reflect, "no Commons tab without the flag")
        XCTAssertEqual(router.path(for: .reflect), [.commons])

        router.open(.webPage(path: "/vision"), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.presentedWeb?.url.absoluteString, "https://loore.org/vision")
        XCTAssertEqual(router.presentedWeb?.kind, .safari)

        router.open(.admin, environment: env, commonsAvailable: false)
        XCTAssertEqual(router.presentedWeb?.kind, .authenticated)
    }

    /// The Beta walk of 2026-12-12: the web's sign-in card links the Terms and
    /// the Privacy Policy and the app's had no such link. The sign-in screen's
    /// "Terms" and "Privacy" (#440) open the public pages in the sheet the About
    /// links use; a "/terms" or "/privacy" link elsewhere opens the same page
    /// instead of Home.
    @MainActor
    func testTheSignInScreensTermsLinksOpenThePublicPagesInTheAboutSheet() {
        XCTAssertEqual(AppRoute.parse("/terms", environment: env), .webPage(path: "/terms"))
        XCTAssertEqual(AppRoute.parse("/privacy", environment: env), .webPage(path: "/privacy"))
        let router = Router()
        router.open(.webPage(path: "/terms"), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.presentedWeb?.url.absoluteString, "https://loore.org/terms")
        XCTAssertEqual(router.presentedWeb?.kind, .safari, "the sheet Why Loore, Vision and How To open in")
    }

    /// The first-visit stories (2026-12-14, the web's PR 910): a newcomer from a
    /// letter is not "back", and email signs in with a link.
    @MainActor
    func testTheSignInCardSpeaksToNewcomersAndNamesBothWays() {
        XCTAssertEqual(SignInView.heading, "Sign in to Loore")
        XCTAssertEqual(SignInView.subline, "With X, or with a link sent to your email.")
        // Under the X button one line (2026-12-15); the notes are in the card it
        // opens (`SignInHelpTests`).
        XCTAssertEqual(SignInView.helpLine, "Trouble signing in?")
        XCTAssertEqual(SignInView.xProvidersNote, "Signing in to X with Apple or Google does not work inside the app yet.")
        XCTAssertTrue(SignInView.xNewAccountNote.hasPrefix("Sign in with X makes a new account"))
        XCTAssertEqual(SignInView.helpNotes, [SignInView.xNewAccountNote, SignInView.xProvidersNote])
    }

    /// Review M16: `SFSafariViewController` throws for anything but http(s).
    @MainActor
    func testOnlyWebLinksReachTheSafariView() throws {
        func handling(_ link: String) throws -> Router.ExternalHandling {
            Router.externalHandling(try XCTUnwrap(URL(string: link), link))
        }
        XCTAssertEqual(try handling("https://x.com/u/status/1"), .safari)
        XCTAssertEqual(try handling("HTTP://example.com"), .safari)
        XCTAssertEqual(try handling("mailto:someone@example.com"), .system)
        for link in ["x.com/u/status/1", "javascript:alert(1)", "shortcuts://run", "file:///etc/hosts",
                     "ftp://example.com/a", "tel:123", "http:no-host"] {
            XCTAssertEqual(try handling(link), .ignore, link)
        }

        let router = Router()
        router.open(.external(try XCTUnwrap(URL(string: "x.com/u/status/1"))), environment: env, commonsAvailable: false)
        XCTAssertNil(router.presentedWeb, "a link without a scheme is ignored, not handed to Safari")
        router.open(.external(try XCTUnwrap(URL(string: "https://x.com/u/status/1"))), environment: env, commonsAvailable: false)
        XCTAssertEqual(router.presentedWeb?.kind, .safari)
    }
}

final class DesignSystemTests: XCTestCase {
    func testBundledFontsResolve() {
        for name in LooreFontFace.allNames {
            let font = UIFont(name: name, size: 16)
            XCTAssertNotNil(font, "\(name) is not available")
        }
    }

    func testFontWeightsDiffer() throws {
        func weight(_ name: String) throws -> CGFloat {
            let font = try XCTUnwrap(UIFont(name: name, size: 16), name)
            let traits = font.fontDescriptor.object(forKey: .traits) as? [UIFontDescriptor.TraitKey: Any]
            return traits?[.weight] as? CGFloat ?? .nan
        }
        let light = try weight(LooreFontFace.sansName(.light))
        let regular = try weight(LooreFontFace.sansName(.regular))
        let medium = try weight(LooreFontFace.sansName(.medium))
        XCTAssertLessThan(light, regular)
        XCTAssertLessThan(regular, medium)
        XCTAssertLessThan(try weight(LooreFontFace.serifName(.light)), try weight(LooreFontFace.serifName(.semibold)))
    }

    func testDynamicColorsFollowTheTheme() {
        let dark = LooreColor.bgDeepUI.resolvedColor(with: UITraitCollection(userInterfaceStyle: .dark))
        let light = LooreColor.bgDeepUI.resolvedColor(with: UITraitCollection(userInterfaceStyle: .light))
        XCTAssertEqual(dark, UIColor(hex: 0x0E0D0B))
        XCTAssertEqual(light, UIColor(hex: 0xF5EFE4))
        let accentDark = LooreColor.accentUI.resolvedColor(with: UITraitCollection(userInterfaceStyle: .dark))
        XCTAssertEqual(accentDark, UIColor(hex: 0xC4956A))
    }

    func testSVGPathParser() {
        let box = SVGPath.parse("M4 21v-7M4 10V3").boundingRect
        XCTAssertEqual(box, CGRect(x: 4, y: 3, width: 0, height: 18))
        let tri = SVGPath.parse("M0 0 L10 0 L10 10 Z").boundingRect
        XCTAssertEqual(tri, CGRect(x: 0, y: 0, width: 10, height: 10))
        // Relative moveto followed by implicit relative linetos.
        let rel = SVGPath.parse("m1 1 2 0 0 2z").boundingRect
        XCTAssertEqual(rel, CGRect(x: 1, y: 1, width: 2, height: 2))
        // Numbers packed with signs and dots, H/V, curves.
        let packed = SVGPath.parse("M18.244 2.25h3.308l-7.227 8.26-1.5.5C1 1 2 2 3 3").boundingRect
        XCTAssertGreaterThan(packed.width, 0)
        XCTAssertTrue(SVGPath.parse("").isEmpty)
    }

    @MainActor
    func testThemeManager() {
        let defaults = UserDefaults(suiteName: "loore.tests.theme")!
        defaults.removePersistentDomain(forName: "loore.tests.theme")
        let theme = ThemeManager(defaults: defaults)
        XCTAssertNil(theme.preferredColorScheme, "follows the system until the user chooses")
        XCTAssertFalse(theme.isLight(system: .dark))
        theme.toggle(system: .dark)
        XCTAssertEqual(theme.preferredColorScheme, .light)
        XCTAssertEqual(defaults.string(forKey: DefaultsKey.theme), "light")
        theme.toggle(system: .dark)
        XCTAssertEqual(theme.preferredColorScheme, .dark)
        XCTAssertEqual(ThemeManager(defaults: defaults).preferredColorScheme, .dark, "persisted")
        XCTAssertEqual(ThemeManager(defaults: defaults, forced: "light").preferredColorScheme, .light)
    }
}

/// `TermsText` is generated from `frontend/src/legal/terms.json` (#440);
/// `ios/scripts/check_terms_text.py` keeps the two identical.
final class TermsTextTests: XCTestCase {
    func testStructure() {
        let sections = TermsText.blocks.compactMap { block -> String? in
            if case .sectionTitle(let t) = block { return t }
            return nil
        }
        XCTAssertEqual(TermsText.blocks.first, .title("Terms of Service"))
        // "What Loore is for" (Peter, 2026-11-20) comes before section 1,
        // unnumbered; the numbered sections follow it.
        XCTAssertEqual(sections.first, "What Loore is for")
        let numbered = Array(sections.dropFirst())
        XCTAssertEqual(numbered.first, "1. Who runs Loore")
        XCTAssertEqual(numbered.last, "\(numbered.count). Contact")
        XCTAssertEqual(TermsText.version, "3.0")
        XCTAssertTrue(TermsText.blocks.contains { block in
            if case .footnote(let t) = block { return t.contains("Terms version 3.0") }
            return false
        })
        XCTAssertTrue(TermsText.acceptNote.contains("I Agree"))
        XCTAssertTrue(TermsText.acceptNote.contains("[Privacy Policy](https://loore.org/privacy)"))
    }

    /// The Beta terms (#440) drop the alpha disclaimer and "no refunds".
    func testNoAlphaDisclaimer() {
        let all = TermsText.blocks.map { "\($0)" }.joined(separator: "\n")
        XCTAssertFalse(all.localizedCaseInsensitiveContains("alpha software"))
        XCTAssertFalse(all.localizedCaseInsensitiveContains("no refunds"))
        XCTAssertTrue(all.contains("Beta"))
    }

    /// Account deletion (#269): the web's sentence, Peter's text of
    /// 2026-10-09, without a new terms version.
    func testTheTermsDescribeAccountDeletion() {
        let bullets = TermsText.blocks.flatMap { block -> [String] in
            if case .bullets(let items) = block { return items }
            return []
        }
        XCTAssertTrue(bullets.contains(
            "You can delete your account on the Account page. If you change your mind, you can still recover your account within 30 days by signing in; "
                + "after that it is deleted forever, with everything in it. Copies in our backups are erased within "
                + "another 30 days. Loore keeps a record of what your AI use cost, without your name."))
        XCTAssertFalse(bullets.contains { $0.contains("no account deletion") })
    }

    func testInlineMarkdownParses() {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        for block in TermsText.blocks {
            let texts: [String]
            switch block {
            case .paragraph(let t), .footnote(let t), .sectionTitle(let t), .subheading(let t), .title(let t): texts = [t]
            case .bullets(let items), .plainList(let items), .quoteBox(let items): texts = items
            case .summaryBox(let title, let items): texts = [title] + items
            case .table(let header, let rows): texts = header + rows.flatMap { $0 }
            case .rule: texts = []
            }
            for text in texts {
                let parsed = try? AttributedString(markdown: text, options: options)
                XCTAssertNotNil(parsed, text)
                XCTAssertFalse(String(parsed.map { String($0.characters) } ?? "").contains("**"), "unbalanced bold in: \(text)")
            }
        }
    }
}

/// "I Agree" sends the version the screen showed (#440). The server records only
/// the current one; an older build gets 409 `terms_version_mismatch` and is asked
/// to update, while export, deletion and sign-out stay on the screen.
@MainActor
final class TermsAcceptTests: StubbedAppTestCase {
    /// The stub user, with Terms that are out of date.
    private func useUserWithOldTerms() throws {
        let json = Self.userJSON.replacingOccurrences(
            of: #""terms_up_to_date":true"#, with: #""terms_up_to_date":false"#)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try decode(CurrentUser.self, json))
        XCTAssertEqual(app.user?.termsUpToDate, false)
    }

    func testAcceptingSendsTheBundledVersion() async throws {
        StubURLProtocol.install { _ in
            .json(200, #"{"message":"Terms accepted","accepted_terms_version":"3.0"}"#)
        }
        try useUserWithOldTerms()
        try await app.acceptTerms()
        let request = try XCTUnwrap(StubURLProtocol.requests.first {
            $0.httpMethod == "POST" && $0.url?.path == "/api/terms/accept"
        })
        let sent = try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(request.httpBody)) as? [String: Any])
        XCTAssertEqual(sent["version"] as? String, TermsText.version)
        XCTAssertEqual(app.user?.termsUpToDate, true)
    }

    func testNewerTermsOnTheServerAreNotAcceptedHere() async throws {
        StubURLProtocol.install { _ in
            .json(409, #"{"error":"terms_version_mismatch","current_version":"3.1","message":"x"}"#)
        }
        try useUserWithOldTerms()
        do {
            try await app.acceptTerms()
            XCTFail("a 409 must not accept")
        } catch {
            XCTAssertTrue(TermsAcceptance.isOutdated(error))
        }
        XCTAssertEqual(app.user?.termsUpToDate, false)
        XCTAssertTrue(TermsAcceptance.outdatedMessage(approved: true).contains("Update Loore"))
        XCTAssertTrue(TermsAcceptance.outdatedMessage(approved: true)
            .hasSuffix("Until then you can still export your data, delete your account or sign out below."))
    }

    /// An account on the waiting list has no export (the server answers 403), so nothing promises it one.
    func testAWaitingAccountIsNotToldThatItCanExport() {
        XCTAssertEqual(TermsAcceptance.notReadyText(approved: true),
                       "Not ready to agree? You can take your writing with you, delete your account, or sign out, without agreeing.")
        XCTAssertEqual(TermsAcceptance.notReadyText(approved: false),
                       "Not ready to agree? You can delete your account or sign out, without agreeing.")
        XCTAssertTrue(TermsAcceptance.outdatedMessage(approved: false)
            .hasSuffix("Until then you can still delete your account or sign out below."))
    }

    func testOtherFailuresAreNotMistakenForOutdatedTerms() {
        XCTAssertFalse(TermsAcceptance.isOutdated(APIError.server(status: 409, body: ServerErrorBody(error: "other"))))
        XCTAssertFalse(TermsAcceptance.isOutdated(APIError.server(status: 500, body: nil)))
        XCTAssertFalse(TermsAcceptance.isOutdated(APIError.transport(code: -1009, description: "offline")))
    }
}

/// The app's "who am I" call (`AppState.loadUser`, at launch and after an X login or
/// an import) reads only `user`, so it asks the server to leave out the profile and
/// its decryption (#481). The Profile page asks for the profile itself.
@MainActor
final class UserLoadTests: StubbedAppTestCase {
    func testLoadingTheUserAsksForNoProfile() async throws {
        StubURLProtocol.install { _ in .json(200, #"{"user":\#(Self.userJSON)}"#) }
        await app.loadUser()
        let load = try XCTUnwrap(StubURLProtocol.requests.first {
            $0.httpMethod == "GET" && $0.url?.path(percentEncoded: true) == "/api/dashboard/"
        })
        let query = URLComponents(url: try XCTUnwrap(load.url), resolvingAgainstBaseURL: false)?.queryItems
        XCTAssertEqual(query, [URLQueryItem(name: "profile", value: "0")])
        XCTAssertEqual(app.user?.username, "seowriter")
    }
}
