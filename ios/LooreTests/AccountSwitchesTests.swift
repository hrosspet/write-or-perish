import XCTest
import SwiftUI
@testable import Loore

/// The Account screen's on/off settings as pill switches (Peter, 2026-12-04: "change
/// the old on/off switches also to this toggle"). External references, Public sharing
/// and Craft mode were Off / On selects; each switch shows the saved value, saves the
/// same field through the same request to the same accounts, waits while it saves,
/// and after a refused save says why and shows the saved value again, as the Glean
/// switch does.
@MainActor
final class AccountSwitchesTests: StubbedAppTestCase {
    /// The user as the server sends it. `craft`: nil leaves `craft_mode` out.
    /// `sources`: inside the Glean sources experiment (People on, News off).
    static func userJSON(external: (available: Bool, on: Bool) = (true, false),
                         sharing: (available: Bool, on: Bool) = (true, false),
                         craft: Bool? = false, glean: Bool = true, sources: Bool = false) -> String {
        let craftField = craft.map { #""craft_mode":\#($0),"# } ?? ""
        var gleanFields = #""glean_available":true,"glean_enabled":\#(glean)"#
        if sources {
            let choices = """
                [{"key":"people","name":"People","available":\(glean),"ticked":true,"note":null},
                 {"key":"news","name":"News","available":\(glean),"ticked":false,"note":null}]
                """
            gleanFields += glean
                ? #","glean_sources":[{"key":"people","name":"People"}],"glean_source":"people","glean_source_choices":\#(choices)"#
                : #","glean_sources":[],"glean_source":null,"glean_source_choices":\#(choices)"#
        }
        return """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha",\(craftField)
         "preferred_model":"claude-opus-4.6","default_privacy_level":"private","default_ai_usage":"chat",
         "voice_mode_enabled":true,"timezone":"UTC","share_v1_enabled":\(sharing.on),
         "external_content_available":\(external.available),"external_content_enabled":\(external.on),
         "share_v1_available":\(sharing.available),"public_sharing_enabled":\(sharing.on),\(gleanFields)}
        """
    }

    private func useUser(_ json: String) throws {
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try decode(CurrentUser.self, json))
    }

    /// `PUT /api/dashboard/user` answered as the server does: the user with the
    /// sent fields applied.
    private func installServer(delay: TimeInterval = 0) {
        StubURLProtocol.install { request in
            guard request.url?.path(percentEncoded: true) == "/api/dashboard/user", request.httpMethod == "PUT" else {
                return .json(200, "{}")
            }
            let sent = (request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]) ?? [:]
            let user = Self.userJSON(
                external: (true, sent["external_content_enabled"] as? Bool ?? false),
                sharing: (true, sent["public_sharing_enabled"] as? Bool ?? false),
                craft: sent["craft_mode"] as? Bool ?? false)
            return StubResponse(chunks: [Data(#"{"user":\#(user)}"#.utf8)], chunkDelay: delay)
        }
    }

    private var puts: [URLRequest] {
        StubURLProtocol.requests.filter { $0.httpMethod == "PUT" }
    }

    // MARK: Who sees which switch

    func testEachSwitchIsOfferedToTheSameAccountsAsTheSelectWas() throws {
        try useUser(Self.userJSON(external: (false, false), sharing: (false, false)))
        var account = AccountModel(app: app)
        XCTAssertFalse(account.shows(.externalReferences), "external_content_available, as before")
        XCTAssertFalse(account.shows(.publicSharing), "share_v1_available, as before")
        XCTAssertTrue(account.shows(.craftMode), "craft mode for everyone, as before")

        try useUser(Self.userJSON(external: (true, false), sharing: (true, false)))
        account = AccountModel(app: app)
        XCTAssertTrue(account.shows(.externalReferences))
        XCTAssertTrue(account.shows(.publicSharing))
        XCTAssertTrue(account.shows(.craftMode))
    }

    // MARK: The value shown

    func testEachSwitchShowsTheSavedValue() throws {
        try useUser(Self.userJSON(external: (true, true), sharing: (true, false), craft: true))
        var account = AccountModel(app: app)
        XCTAssertTrue(account.isOn(.externalReferences))
        XCTAssertFalse(account.isOn(.publicSharing))
        XCTAssertTrue(account.isOn(.craftMode))

        try useUser(Self.userJSON(external: (true, false), sharing: (true, true), craft: false))
        account = AccountModel(app: app)
        XCTAssertFalse(account.isOn(.externalReferences))
        XCTAssertTrue(account.isOn(.publicSharing))
        XCTAssertFalse(account.isOn(.craftMode))
    }

    /// Craft mode reads what the More menu reads: the user's, else the device's mirror.
    func testTheCraftSwitchShowsWhatTheMoreMenuShows() throws {
        defaults.set(true, forKey: DefaultsKey.craftMode)
        try useUser(Self.userJSON(craft: nil))
        XCTAssertTrue(AccountModel(app: app).isOn(.craftMode))
        XCTAssertEqual(AccountModel(app: app).isOn(.craftMode), app.capabilities.craftMode)
    }

    // MARK: Saving

    func testEachSwitchSavesItsOwnFieldThroughTheSameRequest() async throws {
        try useUser(Self.userJSON())
        let account = AccountModel(app: app)
        for setting in AccountModel.Switch.allCases {
            installServer()  // also forgets the requests seen so far
            await account.saveSwitch(setting, on: true)
            XCTAssertEqual(calls, ["PUT /api/dashboard/user"], "\(setting): one request, the select's")
            let sent = try XCTUnwrap(body(of: "PUT /api/dashboard/user"))
            XCTAssertEqual(sent.keys.sorted(), [setting.field], "\(setting): only its field is sent")
            XCTAssertEqual(sent[setting.field] as? Bool, true)
            XCTAssertTrue(account.isOn(setting), "\(setting): the answer replaced the user")
            XCTAssertFalse(account.isSaving(setting.field))
            XCTAssertNil(account.switchError(setting))

            await account.saveSwitch(setting, on: false)
            XCTAssertEqual(body(of: "PUT /api/dashboard/user")?[setting.field] as? Bool, false)
            XCTAssertFalse(account.isOn(setting))
        }
        XCTAssertEqual(AccountModel.Switch.externalReferences.field, "external_content_enabled")
        XCTAssertEqual(AccountModel.Switch.publicSharing.field, "public_sharing_enabled")
        XCTAssertEqual(AccountModel.Switch.craftMode.field, "craft_mode")
    }

    func testAChoiceAlreadySavedSendsNothing() async throws {
        try useUser(Self.userJSON(external: (true, true), sharing: (true, false), craft: false))
        installServer()
        let account = AccountModel(app: app)
        await account.saveSwitch(.externalReferences, on: true)
        await account.saveSwitch(.publicSharing, on: false)
        await account.saveSwitch(.craftMode, on: false)
        XCTAssertTrue(puts.isEmpty)
    }

    /// The craft switch changes craft mode everywhere at once: the More menu's switch,
    /// the craft controls, and the device's mirror.
    func testTurningCraftModeOnHereTurnsItOnEverywhere() async throws {
        try useUser(Self.userJSON(craft: false))
        installServer()
        XCTAssertFalse(app.capabilities.craftMode)
        await AccountModel(app: app).saveSwitch(.craftMode, on: true)
        XCTAssertTrue(app.capabilities.craftMode)
        XCTAssertTrue(defaults.bool(forKey: DefaultsKey.craftMode))
    }

    func testPublicSharingFollowsTheServersAnswer() async throws {
        try useUser(Self.userJSON(sharing: (true, true)))
        installServer()
        XCTAssertTrue(app.capabilities.shareEnabled)
        await AccountModel(app: app).saveSwitch(.publicSharing, on: false)
        XCTAssertFalse(app.capabilities.shareEnabled, "Commons, Share and My public page go, as after the select")
    }

    /// While a switch saves it is disabled; a second flip sends nothing.
    func testASwitchWaitsWhileItSaves() async throws {
        try useUser(Self.userJSON())
        installServer(delay: 0.3)
        let account = AccountModel(app: app)
        let saving = Task { await account.saveSwitch(.publicSharing, on: true) }
        for _ in 0..<40 where !account.isSaving("public_sharing_enabled") {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertTrue(account.isSaving("public_sharing_enabled"), "the switch is disabled while it saves")
        XCTAssertFalse(account.isSaving("craft_mode"), "the other switches stay usable")
        await account.saveSwitch(.publicSharing, on: true)
        await saving.value
        XCTAssertEqual(puts.count, 1, "nothing else was sent while it saved")
        XCTAssertTrue(account.isOn(.publicSharing))
        XCTAssertFalse(account.isSaving("public_sharing_enabled"))
    }

    // MARK: A refused save

    func testARefusedSaveSaysWhyAndTheSwitchShowsTheSavedValue() async throws {
        try useUser(Self.userJSON(external: (true, false), sharing: (true, true), craft: false))
        let account = AccountModel(app: app)
        let saved = Dictionary(uniqueKeysWithValues: AccountModel.Switch.allCases.map { ($0, account.isOn($0)) })
        for setting in AccountModel.Switch.allCases {
            StubURLProtocol.install { _ in .json(400, #"{"error":"That can't be changed right now."}"#) }
            await account.saveSwitch(setting, on: !saved[setting]!)
            XCTAssertEqual(account.switchError(setting), "That can't be changed right now.", "\(setting): the server's words")
            XCTAssertEqual(account.isOn(setting), saved[setting], "\(setting): the switch returns to the saved value")
            XCTAssertFalse(account.isSaving(setting.field), "\(setting): usable again")

            StubURLProtocol.install { _ in .json(500, "{}") }
            await account.saveSwitch(setting, on: !saved[setting]!)
            XCTAssertEqual(account.switchError(setting), "Couldn't save your choice. Please try again.")
            XCTAssertEqual(account.isOn(setting), saved[setting])
        }
        XCTAssertEqual(app.capabilities.craftMode, false, "a refused craft change leaves craft mode as it was")
        XCTAssertFalse(defaults.bool(forKey: DefaultsKey.craftMode))

        installServer()
        await account.saveSwitch(.publicSharing, on: false)
        XCTAssertNil(account.switchError(.publicSharing), "a save that works clears its line")
        XCTAssertNotNil(account.switchError(.craftMode), "and only its own")
    }

    func testANetworkFailureSaysTheFallbackLine() async throws {
        try useUser(Self.userJSON())
        StubURLProtocol.install { _ in StubResponse(failWith: URLError(.notConnectedToInternet)) }
        let account = AccountModel(app: app)
        await account.saveSwitch(.externalReferences, on: true)
        XCTAssertNotNil(account.switchError(.externalReferences))
        XCTAssertFalse(account.isOn(.externalReferences))
    }

    // MARK: The Glean panel

    /// Glean and "What Glean reads" share a panel only while the list shows: Glean
    /// on inside the sources experiment. Otherwise Glean is a plain row.
    func testGleanStandsInAPanelOnlyWithItsSourceList() throws {
        try useUser(Self.userJSON(glean: true, sources: true))
        XCTAssertEqual(AccountModel(app: app).gleanSourceChoices?.map(\.key), ["people", "news"], "the panel")
        try useUser(Self.userJSON(glean: false, sources: true))
        XCTAssertNil(AccountModel(app: app).gleanSourceChoices, "Glean off: a plain row")
        try useUser(Self.userJSON(glean: true, sources: false))
        XCTAssertNil(AccountModel(app: app).gleanSourceChoices, "outside the experiment: a plain row")
    }

    // MARK: Words

    /// The names and helper texts are the web's (AccountPage.js), Public sharing's
    /// "Experimental" included; only the select's "On (experimental)" option is gone.
    func testTheWordsAreTheWebs() {
        XCTAssertEqual(AccountModel.Switch.allCases.map(\.name), ["External references", "Public sharing", "Craft mode"])
        XCTAssertEqual(AccountModel.Switch.publicSharing.helper,
                       "The public side of Loore: publish shares to your public page and the Commons, and respond in "
                       + "public threads. Experimental. Off takes your public pieces and replies off the open web and "
                       + "the Commons. A note set to Public stays readable by signed-in members until you set it to Private.")
        XCTAssertEqual(AccountModel.Switch.craftMode.helper,
                       "Shows extra controls for people who want to steer the details: privacy and AI usage on each "
                       + "entry, the auto-generate switch and model picker on threads, audio upload, prompt editing and "
                       + "data export. Off is the simpler Loore. Menu items and controls added by craft mode carry the "
                       + "sliders icon.")
        XCTAssertNil(AccountModel.Switch.externalReferences.helper, "written by the view, with its Import link")
        XCTAssertEqual(AccountModel.saveFailed, AccountModel.gleanSaveFailed, "one line for every switch")
        XCTAssertEqual(Set(AccountModel.Switch.allCases.map(\.identifier)).count, 3)
    }

    /// External references' helper says what off means, in the web's words.
    func testExternalReferencesHelperSaysWhatOffMeans() {
        XCTAssertTrue(AccountModel.externalReferencesHelperLead.contains(
            "When it is off, the Chrome clipper does not save pages, and Loore does not index your saved "
            + "references or read them for its nightly digest; they stay on your References page."))
        XCTAssertTrue(AccountModel.externalReferencesHelperLead.hasPrefix("Let Loore also search your saved external"))
        XCTAssertTrue(AccountModel.externalReferencesHelperLead.hasSuffix("set up the Chrome clipper on the "))
    }

    /// The Beta walk of 2026-12-12: on the iPhone, References showed the Chrome
    /// clipper's install steps (a desktop browser's) and Account sent people to
    /// "set up the Chrome clipper"; neither named the app's own share sheet.
    func testOnTheIPhoneSavingPagesMeansTheShareSheet() {
        XCTAssertTrue(ShareKeychain.buildHasShareExtension(), "this build has Loore in the share sheet")
        let lead = AccountModel.externalReferencesHelperLead(shareSheet: true)
        XCTAssertTrue(lead.hasPrefix("Let Loore also search your saved external"))
        XCTAssertTrue(lead.contains("When it is off, Loore in the share sheet and the Chrome clipper do not save pages, "
                                    + "and Loore does not index your saved references"))
        XCTAssertTrue(lead.hasSuffix("See how to save pages with the share sheet, or add bookmarks, on the "))
        XCTAssertFalse(lead.contains("set up the Chrome clipper"))
        XCTAssertEqual(AccountModel.externalReferencesHelperLead(shareSheet: false),
                       AccountModel.externalReferencesHelperLead, "a build without the extension: the web's words")

        typealias Section = ReferenceSourcesSection
        XCTAssertEqual(Section.savePagesCard(externalReferences: true, shareExtension: true), .shareSheet)
        XCTAssertEqual(Section.savePagesCard(externalReferences: true, shareExtension: false), .clipper)
        XCTAssertNil(Section.savePagesCard(externalReferences: false, shareExtension: true),
                     "off: nothing saves pages, as the clipper card before")
        XCTAssertEqual(Section.shareSheetTitle, "Save from Safari or another app")
        for words in ["tap Share, then Loore", "“Saved to References”", "closes by itself", "as you see it",
                      "never enter your profile"] {
            XCTAssertTrue(Section.shareSheetText.contains(words), words)
        }
        for desktop in ["chrome://", "Developer mode", "Load unpacked", "extension/", "token"] {
            XCTAssertFalse(Section.shareSheetText.contains(desktop), desktop)
        }
    }

    /// No "Experimental" after the link since 2026-12-11 (Peter: "It's no longer
    /// experimental, I've been using it for months"): the sentence ends there.
    func testExternalReferencesHelperIsNotExperimental() {
        XCTAssertEqual(AccountModel.externalReferencesHelperEnd, ".")
        XCTAssertFalse(AccountModel.externalReferencesHelperLead.contains("Experimental"))
    }
}

/// The Account screen with every switch, drawn in a real window, light and dark:
/// with the Glean panel (Glean on, its source list), without it (Glean off; Glean on
/// outside the sources experiment), the panel with failed saves, and at
/// accessibility size 3 (scrolled to Glean). With `TEST_RUNNER_LOORE_SNAPSHOT_DIR`
/// set the images are written there (for a look; nothing is compared against them).
@MainActor
final class AccountSwitchesRenderingTests: StubbedAppTestCase {
    /// Synchronous: the anchor's scroll is a main-queue block, which an async test
    /// running on the main queue would hold back.
    func testTheAccountScreenDraws() throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        /// A refused save made before drawing: its line shows under its row.
        typealias Refusal = (AccountModel) async -> Void
        let gleanRefused: Refusal = { account in
            await account.saveGlean(on: false)
            await account.saveSwitch(.externalReferences, on: true)
        }
        let sourceRefused: Refusal = { await $0.saveGleanSources(switching: "news", on: true) }
        let cases: [(name: String, json: String, size: DynamicTypeSize, anchor: String?, refusal: Refusal?)] = [
            ("panel", AccountSwitchesTests.userJSON(external: (true, true), sharing: (true, true), craft: true, sources: true),
             .large, nil, nil),
            ("off", AccountSwitchesTests.userJSON(external: (true, false), sharing: (true, false), craft: false,
                                                  glean: false, sources: true),
             .large, nil, nil),
            ("no-sources", AccountSwitchesTests.userJSON(external: (true, true), sharing: (true, false), craft: false),
             .large, "glean", nil),
            ("panel-glean-refused", AccountSwitchesTests.userJSON(sources: true), .large, "glean", gleanRefused),
            ("panel-source-refused", AccountSwitchesTests.userJSON(sources: true), .large, "glean", sourceRefused),
            ("large-text", AccountSwitchesTests.userJSON(external: (true, true), sharing: (true, false), craft: true,
                                                         sources: true),
             .accessibility3, "glean", nil),
        ]
        for item in cases {
            app.useForTesting(api: makeStubbedClient(environment: .local), user: try decode(CurrentUser.self, item.json))
            var model: AccountModel?
            if let refusal = item.refusal {
                let account = AccountModel(app: app)
                StubURLProtocol.install { _ in .json(400, #"{"error":"That can't be changed right now."}"#) }
                let refused = expectation(description: "refused")
                Task {
                    await refusal(account)
                    refused.fulfill()
                }
                wait(for: [refused], timeout: 5)
                XCTAssertTrue(account.gleanError != nil || account.gleanSourcesError != nil)
                model = account
            }
            StubURLProtocol.install { _ in .json(200, "{}") }
            // Taller windows fail to draw (the render server's limit).
            let bounds = CGRect(x: 0, y: 0, width: 402, height: 2600)
            for scheme in [ColorScheme.dark, .light] {
                let window = UIWindow(windowScene: scene)
                window.frame = bounds
                window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
                window.rootViewController = UIHostingController(
                    rootView: AccountView(anchor: item.anchor, model: model).environment(app)
                        .environment(\.dynamicTypeSize, item.size)
                        .tint(LooreColor.accent))  // the app's root tint (LooreApp)
                window.isHidden = false
                RunLoop.main.run(until: Date().addingTimeInterval(item.anchor == nil ? 0.6 : 1.4))
                let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                    _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
                }
                window.isHidden = true
                XCTAssertEqual(image.size, bounds.size)
                if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                    try image.pngData()?.write(to: URL(fileURLWithPath: dir)
                        .appendingPathComponent("account-switches-\(item.name)-\(scheme == .dark ? "dark" : "light").png"))
                }
            }
        }
    }
}
