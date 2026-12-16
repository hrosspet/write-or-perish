import XCTest
import SwiftUI
@testable import Loore

/// Glean's own switch on the Account screen (Peter, 2026-12-04: "add the switch to
/// iPhone pls"): offered where the web offers it (`glean_available`), saved as the
/// source switches are, and every Glean control in the app follows it at once.
@MainActor
final class GleanSwitchAccountTests: StubbedAppTestCase {
    /// The Account choices inside the news experiment, as the server sends them
    /// with Glean on.
    private static let choicesOn = """
        [{"key":"people","name":"People","available":true,"ticked":true,"note":null},
         {"key":"news","name":"News","available":true,"ticked":false,"note":null}]
        """
    /// With Glean off the server offers no source (`glean_sources.available`).
    private static let choicesOff = """
        [{"key":"people","name":"People","available":false,"ticked":true,"note":null},
         {"key":"news","name":"News","available":false,"ticked":false,"note":null}]
        """

    /// The user as the server sends it. `sources`: inside the news experiment.
    static func userJSON(available: Bool = true, enabled: Bool, sources: Bool = false) -> String {
        var fields = #""glean_available":\#(available),"glean_enabled":\#(enabled)"#
        if sources {
            fields += enabled
                ? #","glean_sources":[{"key":"people","name":"People"}],"glean_source":"people","glean_source_choices":\#(choicesOn)"#
                : #","glean_sources":[],"glean_source":null,"glean_source_choices":\#(choicesOff)"#
        }
        return """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":false,
         "preferred_model":"claude-opus-4.6","default_privacy_level":"private","default_ai_usage":"chat",
         "voice_mode_enabled":true,"timezone":"UTC",\(fields)}
        """
    }

    private func useUser(available: Bool = true, enabled: Bool, sources: Bool = false) throws {
        let user = try decode(CurrentUser.self, Self.userJSON(available: available, enabled: enabled, sources: sources))
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
    }

    /// A Glean-card thread's entry (20) and an ordinary thread's entry (21).
    private static func entry(_ id: Int, gleanThread: Bool) -> String {
        """
        {"id":\(id),"content":"I keep going back and forth on the battery idea.","node_type":"user",
         "user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat",
         "child_count":0,"children":[],"ancestors":[],"glean_thread":\(gleanThread)}
        """
    }

    /// The nodes, and `PUT /api/dashboard/user` answered as the server does: the
    /// user with the `glean_enabled` sent.
    private func installServer(sources: Bool = false) {
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            if path == "/api/nodes/20" { return .json(200, Self.entry(20, gleanThread: true)) }
            if path == "/api/nodes/21" { return .json(200, Self.entry(21, gleanThread: false)) }
            if path == "/api/dashboard/user", request.httpMethod == "PUT" {
                let sent = (request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) }
                            as? [String: Any])?["glean_enabled"] as? Bool ?? true
                return .json(200, #"{"user":\#(Self.userJSON(enabled: sent, sources: sources))}"#)
            }
            if path == "/api/textmode/start" { return .json(202, #"{"conversation_id":1,"user_node_id":2}"#) }
            return .json(200, "{}")
        }
    }

    private func thread(_ id: Int) async -> ThreadModel {
        let model = ThreadModel(nodeId: id, awaitLLM: nil, app: app)
        await model.load()
        return model
    }

    func testTheSwitchIsOfferedInsideGleansRolloutOnly() throws {
        try useUser(available: false, enabled: false)
        XCTAssertFalse(AccountModel(app: app).showsGlean, "outside the rollout: no row, as on the web")

        try useUser(enabled: false, sources: true)
        let off = AccountModel(app: app)
        XCTAssertTrue(off.showsGlean)
        XCTAssertFalse(off.gleanOn)
        XCTAssertNil(off.gleanSourceChoices, "no \"What Glean reads\" with Glean off")

        try useUser(enabled: true, sources: true)
        let on = AccountModel(app: app)
        XCTAssertTrue(on.gleanOn)
        XCTAssertEqual(on.gleanSourceChoices?.map(\.key), ["people", "news"])
    }

    func testTurningGleanOffSavesItAndEveryGleanControlFollowsAtOnce() async throws {
        try useUser(enabled: true, sources: true)
        installServer(sources: true)
        let gleanThread = await thread(20)
        let otherThread = await thread(21)
        XCTAssertTrue(app.capabilities.gleanEnabled, "the Reflect and Glean home cards")
        XCTAssertTrue(gleanThread.readActions(craftMode: false), "Glean in the Glean-card thread")
        XCTAssertTrue(otherThread.offersGleanInMenu(owned: true, deleted: false, isSystemPrompt: false, aiUsage: .chat),
                      "\"Glean for this reflection\" in the ⋯ menu")

        let account = AccountModel(app: app)
        await account.saveGlean(on: false)
        let sent = try XCTUnwrap(body(of: "PUT /api/dashboard/user"))
        XCTAssertEqual(sent.keys.sorted(), ["glean_enabled"], "only the switch is sent")
        XCTAssertEqual(sent["glean_enabled"] as? Bool, false)
        XCTAssertFalse(account.gleanOn)
        XCTAssertNil(account.gleanError)
        XCTAssertFalse(account.gleanSaving)
        XCTAssertNil(account.gleanSourceChoices, "\"What Glean reads\" goes with it")
        XCTAssertFalse(app.audio.hasVoiceController, "no conversation is made to tell the lock screen")
        // The screens already open follow without a reload: they read the user.
        XCTAssertFalse(app.capabilities.gleanEnabled, "the home screen has its mode cards again")
        XCTAssertFalse(gleanThread.readActions(craftMode: false), "no Glean in the open thread")
        XCTAssertFalse(otherThread.offersGleanInMenu(owned: true, deleted: false, isSystemPrompt: false, aiUsage: .chat))
        XCTAssertFalse(app.audio.voice.userGleans(), "no Glean button on Voice or the lock screen")

        await account.saveGlean(on: true)
        XCTAssertTrue(account.gleanOn)
        XCTAssertTrue(app.capabilities.gleanEnabled)
        XCTAssertNotNil(account.gleanSourceChoices)
        XCTAssertTrue(gleanThread.readActions(craftMode: false))
        XCTAssertTrue(app.audio.voice.userGleans())
    }

    func testARefusedSaveSaysWhyAndTheSwitchKeepsTheSavedValue() async throws {
        try useUser(enabled: true)
        let account = AccountModel(app: app)
        StubURLProtocol.install { _ in .json(400, #"{"error":"Glean can't be changed right now."}"#) }
        await account.saveGlean(on: false)
        XCTAssertEqual(account.gleanError, "Glean can't be changed right now.", "the server's words")
        XCTAssertTrue(account.gleanOn, "the switch shows what is saved")
        XCTAssertTrue(app.capabilities.gleanEnabled)
        XCTAssertFalse(account.gleanSaving)

        StubURLProtocol.install { _ in .json(500, "{}") }
        await account.saveGlean(on: false)
        XCTAssertEqual(account.gleanError, "Couldn't save your choice. Please try again.")

        installServer()
        await account.saveGlean(on: false)
        XCTAssertNil(account.gleanError, "a save that works clears the line")
        XCTAssertFalse(account.gleanOn)
    }

    /// One Glean switch saving holds the others: an earlier answer arriving last
    /// must not undo a later change.
    func testTheGleanSwitchesWaitForEachOther() async throws {
        try useUser(enabled: true, sources: true)
        let answer = #"{"user":\#(Self.userJSON(enabled: false, sources: true))}"#
        StubURLProtocol.install { _ in StubResponse(chunks: [Data(answer.utf8)], chunkDelay: 0.3) }
        let account = AccountModel(app: app)
        let saving = Task { await account.saveGlean(on: false) }
        for _ in 0..<40 where !account.gleanSaving { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertTrue(account.gleanSaving)
        await account.saveGleanSources(switching: "news", on: true)
        await account.saveGlean(on: false)
        await saving.value
        XCTAssertEqual(StubURLProtocol.requests.count, 1, "nothing else was sent while it saved")
        XCTAssertFalse(account.gleanOn)
    }

    func testTheLinesAreTheWebs() {
        XCTAssertEqual(AccountModel.lastGleanSourceHint,
                       "At least one source stays on while Glean is on. To stop gleaning, turn Glean off.")
        XCTAssertFalse(AccountModel.lastGleanSourceHint.contains("website"), "the switch is in the app now")
        XCTAssertEqual(AccountModel.gleanHelper,
                       "When you ask, Loore reads the day's tweets in the Community Archive against what you said "
                       + "and shows you the few worth your time. With Glean off, Loore shows no Glean card or button.")
        // The Glean panel with "What Glean reads" names the sources (NEWS_GLEAN_FOR_ALL).
        XCTAssertEqual(AccountModel.gleanSourcesHelper,
                       "When you ask, Loore reads the sources below against what you said "
                       + "and shows you the few items worth your time. With Glean off, Loore shows no Glean card or button.")
    }

    /// Text mode opened from the Glean card marks its thread only while the user
    /// gleans, read when the entry is sent (the screen may have opened before).
    func testATextModeEntryIsAGleanEntryOnlyWhileTheUserGleans() async throws {
        try useUser(enabled: true)
        installServer()
        let entry = NodeFormSubmission(content: "hi", parentId: nil, privacy: .private, aiUsage: .chat)
        _ = try await TextModeView.submit(entry, app: app, glean: true, defaults: defaults)
        XCTAssertEqual(body(of: "POST /api/textmode/start")?["entry"] as? String, "glean")

        await AccountModel(app: app).saveGlean(on: false)
        _ = try await TextModeView.submit(entry, app: app, glean: true, defaults: defaults)
        XCTAssertNil(body(of: "POST /api/textmode/start")?["entry"])
    }
}

/// The Account screen drawn with Glean on (and its sources) and off, in a real
/// window, light and dark. With `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set the images
/// are written there (for a look; nothing is compared against them).
@MainActor
final class GleanSwitchRenderingTests: StubbedAppTestCase {
    func testTheAccountScreenDraws() throws {
        StubURLProtocol.install { _ in .json(200, "{}") }
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let bounds = CGRect(x: 0, y: 0, width: 402, height: 1900)
        for (name, enabled) in [("on", true), ("off", false)] {
            let user = try decode(CurrentUser.self,
                                  GleanSwitchAccountTests.userJSON(enabled: enabled, sources: true))
            app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
            for scheme in [ColorScheme.dark, .light] {
                let window = UIWindow(windowScene: scene)
                window.frame = bounds
                window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
                window.rootViewController = UIHostingController(rootView: AccountView().environment(app))
                window.isHidden = false
                RunLoop.main.run(until: Date().addingTimeInterval(0.6))
                let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                    _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
                }
                window.isHidden = true
                XCTAssertEqual(image.size, bounds.size)
                if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                    try image.pngData()?.write(to: URL(fileURLWithPath: dir)
                        .appendingPathComponent("account-glean-\(name)-\(scheme == .dark ? "dark" : "light").png"))
                }
            }
        }
    }
}
