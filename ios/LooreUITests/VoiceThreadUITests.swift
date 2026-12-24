import XCTest

/// Voice opens where the person pressed; only a recording that runs or is paused leads back
/// to its own page (#1002). Real taps against `scripts/voice_server.py`: nothing is billed.
///
/// Environment (`TEST_RUNNER_` prefix): `LOORE_BACKEND_URL` (the played server; skips without
/// it), `LOORE_AUDIO_FILE` (any clip of 30 s or more: the microphone), `LOORE_SCREENSHOT_DIR`
/// optional.
final class VoiceThreadUITests: XCTestCase {
    private var env: [String: String] { ProcessInfo.processInfo.environment }
    private var app: XCUIApplication!

    override func setUp() { continueAfterFailure = false }

    // MARK: What a person does

    /// "Voice Mode" on entry 12, and a recording.
    private func recordAt12(hold: Int = 0) throws {
        guard let audio = env["LOORE_AUDIO_FILE"], env["LOORE_BACKEND_URL"] != nil else {
            throw XCTSkip("needs scripts/voice_server.py")
        }
        _ = try played(["hold": hold, "words": 8])
        app = XCUIApplication()
        app.launchArguments += ["-LooreEnvironment", "local", "-LooreSessionCookie", "x", "-LooreSkipUpdates", "YES",
                                "-LooreTheme", "dark", "-loore.debug.localBackendURL", env["LOORE_BACKEND_URL"]!,
                                "-loore_thinking_cue", "off", "-LooreDebugAudioFile", audio, "-LooreRoute", "/node/12"]
        app.launch()
        press("Voice Mode", within: 25)
        press("voice.record")
        see("voice.stop")
        XCTAssertFalse(app.staticTexts["voice.returned"].exists)
        sleep(2)
    }

    /// Another thread's page on the Log tab, and back to the Voice page by the Home tab.
    private func openAnotherThread() {
        app.tabBars.buttons["Log"].tap()
        let card = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'I want to think through my week'")).firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 10))
        card.tap()
        XCTAssertTrue(app.buttons["Voice Mode"].firstMatch.waitForExistence(timeout: 10))
        app.tabBars.buttons["Home"].tap()
        see("voice.stop")
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func see(_ id: String, within time: TimeInterval = 10, line: UInt = #line) {
        XCTAssertTrue(element(id).waitForExistence(timeout: time), "\(id) isn't there", line: line)
    }

    private func press(_ id: String, within time: TimeInterval = 10, line: UInt = #line) {
        see(id, within: time, line: line)
        element(id).tap()
    }

    private func picture(_ name: String) {
        guard let dir = env["LOORE_SCREENSHOT_DIR"], !dir.isEmpty else { return }
        try? XCUIScreen.main.screenshot().pngRepresentation
            .write(to: URL(fileURLWithPath: dir).appendingPathComponent("voice-thread-\(name).png"))
    }

    /// What the server was told, and its waits set.
    @discardableResult
    private func played(_ waits: [String: Int] = [:]) throws -> (voiceMode: [Int], parents: [Int?], sent: [Bool]) {
        var request = URLRequest(url: try XCTUnwrap(URL(string: env["LOORE_BACKEND_URL"]! + "/played")))
        request.httpMethod = "POST"
        request.httpBody = try JSONSerialization.data(withJSONObject: waits)
        var data = Data()
        let answered = expectation(description: "the played server")
        URLSession.shared.dataTask(with: request) { it, _, _ in data = it ?? Data(); answered.fulfill() }.resume()
        wait(for: [answered], timeout: 10)
        let all = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let recordings = try XCTUnwrap(all["recordings"] as? [[String: Any]])
        return (try XCTUnwrap(all["voice_mode"] as? [Int]), recordings.map { $0["parent"] as? Int },
                recordings.map { $0["sent"] is Double })
    }

    // MARK: Where it opens

    /// Stop in one conversation, at once "Voice Mode" in another: that thread's page, and the
    /// next recording lands there.
    func testVoiceModeElsewhereRightAfterStop() throws {
        try recordAt12()
        openAnotherThread()
        press("voice.stop")
        sleep(1)
        app.tabBars.buttons["Log"].tap()
        sleep(1)
        press("Voice Mode")
        see("voice.record")
        try recordsWhereItWasPressed("after-stop")
    }

    /// The same while the recording is still leaving the phone: the page says what it waits for.
    func testVoiceModeElsewhereWhileTheRecordingIsSent() throws {
        try recordAt12(hold: 12)
        openAnotherThread()
        press("voice.stop")
        app.tabBars.buttons["Log"].tap()
        press("Voice Mode")
        see("voice.sending", within: 5)
        picture("sending")
        see("voice.record", within: 30)
        try recordsWhereItWasPressed("after-sending")
    }

    private func recordsWhereItWasPressed(_ name: String) throws {
        XCTAssertFalse(element("voice.thinking").exists)
        picture(name)
        press("voice.record")
        see("voice.stop")
        XCTAssertFalse(app.staticTexts["voice.returned"].exists)
        sleep(1)
        let told = try played()
        let pressed = try XCTUnwrap(told.voiceMode.last)
        XCTAssertNotEqual(pressed, 12)
        XCTAssertEqual(Array(told.parents.suffix(2)), [12, pressed])
        XCTAssertEqual(Array(told.sent.suffix(2)), [true, false], "the first went into its own thread")
    }

    /// The reply paused half-way, Text Mode, Home, Voice on Home: a new conversation.
    func testAPausedReplyThenVoiceOnHome() throws {
        try recordAt12()
        press("voice.stop")
        see("voice.continue", within: 40)
        press("Pause")
        press("Text Mode")
        sleep(2)
        app.tabBars.buttons["Home"].tap()
        press("home.voice")
        see("voice.record")
        XCTAssertFalse(element("voice.continue").exists)
        picture("after-a-paused-reply")
        press("voice.record")
        see("voice.stop")
        XCTAssertFalse(app.staticTexts["voice.returned"].exists)
        sleep(1)
        XCTAssertEqual(Array(try played().parents.suffix(2)), [12, nil])
    }

    /// Record, Text Mode, Home: the recording runs on without a page. Voice on Home leads to
    /// it and says so; after Stop its own reply comes.
    func testVoiceOnHomeWhileARecordingRuns() throws {
        try recordAt12()
        press("Text Mode")
        sleep(2)
        app.tabBars.buttons["Home"].tap()
        press("home.voice")
        see("voice.returned")
        picture("led-back")
        press("voice.stop")
        see("voice.thinking")
        XCTAssertFalse(app.staticTexts["voice.returned"].exists)
        see("voice.continue", within: 30)
        press("voice.continue")
        see("voice.stop")
        XCTAssertFalse(app.staticTexts["voice.returned"].exists, "nobody was led back to this one")
        sleep(1)
        let parents = Array(try played().parents.suffix(2))
        XCTAssertEqual(parents.first, 12)
        XCTAssertGreaterThan(try XCTUnwrap(parents.last ?? nil), 500, "under the reply just heard")
    }
}
