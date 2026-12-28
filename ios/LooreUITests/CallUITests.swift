import XCTest

/// A live call (`docs/LIVE-CALL.md`, "iPhone") from the Voice screen to its thread in
/// the Log, without a model, a microphone or a loudspeaker: `scripts/call_server.js`
/// is the server and the transcription, and the app plays sound files as the person
/// (`-LooreDebugCallSound`). Not in CI.
///
/// Inputs (`TEST_RUNNER_` environment): `LOORE_CALL_SERVER` (`http://127.0.0.1:5091`),
/// `LOORE_CALL_SOUND` (the folder the server was started with), `LOORE_SCREENSHOT_DIR`,
/// and for the look of a run `LOORE_THEME` (`dark`), `LOORE_TEXT_SIZE`
/// (`AccessibilityL`), `LOORE_LANDSCAPE` (`1`).
final class CallUITests: XCTestCase {
    private var env: [String: String] { ProcessInfo.processInfo.environment }
    private var shots = 0
    private var app: XCUIApplication!

    override func setUp() {
        continueAfterFailure = false
    }

    override func tearDown() {
        XCUIDevice.shared.orientation = .portrait
        app?.terminate()
    }

    // MARK: Helpers

    private func value(_ name: String) -> String? { env[name].flatMap { $0.isEmpty ? nil : $0 } }

    private func snapshot(_ name: String) {
        shots += 1
        let shot = XCUIScreen.main.screenshot()
        guard let folder = value("LOORE_SCREENSHOT_DIR") else { return }
        let file = String(format: "%@-%02d-%@.png", look, shots, name)
        try? shot.pngRepresentation.write(to: URL(fileURLWithPath: folder).appendingPathComponent(file))
    }

    private var look: String {
        [value("LOORE_THEME") ?? "dark", value("LOORE_TEXT_SIZE") == nil ? nil : "large",
         value("LOORE_LANDSCAPE") == nil ? nil : "side"].compactMap { $0 }.joined(separator: "-")
    }

    /// `/test` of the server: its mode is changed, and what has happened comes back.
    @discardableResult
    private func server(_ mode: [String: Any]? = nil) throws -> [String: Any] {
        guard let origin = value("LOORE_CALL_SERVER") else { throw XCTSkip("set TEST_RUNNER_LOORE_CALL_SERVER") }
        var request = URLRequest(url: try XCTUnwrap(URL(string: origin + "/test")))
        if let mode {
            request.httpMethod = "POST"
            request.httpBody = try JSONSerialization.data(withJSONObject: mode)
        }
        var body: Data?
        let done = expectation(description: "server")
        URLSession.shared.dataTask(with: request) { data, _, _ in
            body = data
            done.fulfill()
        }.resume()
        wait(for: [done], timeout: 10)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(body)) as? [String: Any])
    }

    private func happened(_ what: String) throws -> [[String: Any]] {
        (try server()["events"] as? [[String: Any]] ?? []).filter { $0["what"] as? String == what }
    }

    private func launch(explained: Bool, route: String = "/voice", liveCall: Bool = true) throws {
        try server(["down": false, "start": NSNull(), "turn": NSNull(), "signedOut": false, "aiUsage": "chat",
                    "liveCall": liveCall])
        let folder = try XCTUnwrap(value("LOORE_CALL_SOUND"))
        app = XCUIApplication()
        app.launchArguments += ["-LooreEnvironment", "local", "-LooreResetState", "YES", "-LooreSessionCookie", "ines",
                                "-LooreSkipUpdates", "YES", "-LooreTheme", value("LOORE_THEME") ?? "dark",
                                "-LooreRoute", route, "-LooreDebugCallSound", folder,
                                "-loore.debug.localBackendURL", value("LOORE_CALL_SERVER") ?? ""]
        app.launchArguments += ["-loore_call_explained", explained ? "YES" : "NO"]
        if let size = value("LOORE_TEXT_SIZE") {
            app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategory" + size]
        }
        if value("LOORE_LANDSCAPE") != nil { XCUIDevice.shared.orientation = .landscapeLeft }
        app.launch()
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private var state: String { element("call.state").exists ? element("call.state").label : "" }

    private func wait(_ what: String, _ seconds: TimeInterval = 20, _ isTrue: () throws -> Bool) throws {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end {
            if try isTrue() { return }
            RunLoop.current.run(until: Date().addingTimeInterval(0.1))
        }
        snapshot("failed")
        XCTFail("not in \(seconds) s: \(what); the call says \"\(state)\"")
    }

    private func pass(_ seconds: TimeInterval) { RunLoop.current.run(until: Date().addingTimeInterval(seconds)) }

    /// As a phone call that comes, and one that is over (`CallController`, Debug builds).
    private func notify(_ name: String) {
        CFNotificationCenterPostNotification(CFNotificationCenterGetDarwinNotifyCenter(),
                                             CFNotificationName("org.loore.debug.call.\(name)" as CFString), nil, nil, true)
    }

    private func startFromVoice() throws {
        let link = element("voice.startCall")
        XCTAssertTrue(link.waitForExistence(timeout: 20), "Start a call on the Voice screen")
        link.tap()
    }

    // MARK: The walks

    /// The whole conversation: the first wait for a press, every state once, End, the thread, the Log.
    func testWholeCall() throws {
        try launch(explained: false)
        XCTAssertTrue(element("voice.startCall").waitForExistence(timeout: 20))
        snapshot("voice")
        try startFromVoice()
        XCTAssertTrue(element("call.start").waitForExistence(timeout: 5), "the first time the call waits for a press")
        pass(1)
        snapshot("before")
        element("call.start").tap()
        try wait("the call is on") { self.state == "Listening" }
        pass(0.4)
        snapshot("listening")
        var seen: [String] = []
        var last = ""
        // Every state, a moment after it came.
        try wait("the conversation is over", 260) {
            let now = self.state
            if now != last {
                last = now
                seen.append(now)
                self.pass(now == "Thinking" ? 0.3 : 2.5)
                if seen.count <= 14 { self.snapshot(now.lowercased()) }
            }
            let turns = try self.happened("turn")
            return (turns.last?["text"] as? String ?? "").contains("about the spring") && now == "Speaking"
        }
        try wait("Loore has finished", 30) { self.state == "Listening" }
        pass(1)
        XCTAssertGreaterThan(try happened("stop").count, 0, "she interrupted Loore")
        element("call.end").tap()
        XCTAssertTrue(element("thread.focal").waitForExistence(timeout: 15), "the thread opens")
        pass(1)
        snapshot("thread")
        XCTAssertFalse(element("call.state").exists)
        XCTAssertEqual(try happened("not found").filter { ($0["path"] as? String ?? "").contains("call") }.count, 0)
        try wait("the recordings are sent", 15) { try !self.happened("recording").isEmpty }
        app.tabBars.buttons["Log"].tap()
        pass(2)
        snapshot("log")
    }

    /// Mute, the places, a phone call, a lost connection, End without a connection.
    func testStates() throws {
        try launch(explained: true)
        try startFromVoice()
        try wait("the call starts by the press") { self.state == "Listening" }
        try wait("words") { self.element("call.words").exists }
        pass(3)
        snapshot("words")
        try wait("Loore speaks", 60) { self.state == "Speaking" }
        pass(1)
        snapshot("speaking")

        element("call.mute").tap()
        pass(1)
        snapshot("muted-while-Loore-speaks")
        XCTAssertEqual(element("call.mute").label, "Unmute")
        element("call.mute").tap()

        element("call.place").tap()
        pass(1)
        snapshot("places")
        app.buttons["Phone"].firstMatch.tap()
        pass(0.5)
        XCTAssertEqual(element("call.place").label, "Sound: Phone")
        notify("headset")
        pass(0.5)
        snapshot("headset")

        notify("hold")
        try wait("a phone call takes the sound") { self.element("call.continue").exists }
        pass(0.5)
        snapshot("held")
        element("call.continue").tap()
        try wait("it goes on") { self.element("call.mute").exists && self.state != "No microphone" }
        pass(1)
        snapshot("goes-on")

        try server(["down": true])
        try wait("the connection is gone") { self.state == "Reconnecting" }
        pass(1)
        snapshot("reconnecting")
        try server(["down": false])
        try wait("it is back", 30) { self.state != "Reconnecting" }
        snapshot("back")

        element("call.mute").tap()
        try wait("Muted", 40) { self.state == "Muted" }
        snapshot("muted")
        element("call.mute").tap()

        element("call.end").tap()
        XCTAssertTrue(element("thread.focal").waitForExistence(timeout: 15), "the thread opens")
    }

    /// The connection is gone when the call ends: the words stand on the screen until they are saved.
    func testLastWordsWithoutConnection() throws {
        try launch(explained: true)
        try startFromVoice()
        try wait("words") { self.element("call.words").exists }
        pass(4)
        try server(["down": true])
        pass(1)
        element("call.end").tap()
        pass(0.5)
        snapshot("ending")
        try wait("the words that are not saved") { self.element("call.unsaved").exists }
        pass(0.5)
        snapshot("not-saved-yet")
        XCTAssertFalse(element("call.startAgain").exists, "it still tries")
        try server(["down": false])
        try wait("saved, and the thread opens", 40) { self.element("thread.focal").exists }
        snapshot("saved")
        XCTAssertFalse(try happened("end").isEmpty)
    }

    /// Why a call does not start; and the sign-in the server no longer takes during one.
    func testRefusals() throws {
        try launch(explained: true)
        XCTAssertTrue(element("voice.startCall").waitForExistence(timeout: 20))
        for reason in ["none", "hour", "limit", "thread"] {
            try server(["start": reason])
            try startFromVoice()
            XCTAssertTrue(element("call.problem").waitForExistence(timeout: 10), reason)
            pass(0.7)
            snapshot("refused-\(reason)")
            XCTAssertTrue(element("call.start").isEnabled)
            app.navigationBars.buttons.firstMatch.tap()
            XCTAssertTrue(element("voice.startCall").waitForExistence(timeout: 5))
        }
        try server(["start": NSNull(), "down": true])
        try startFromVoice()
        XCTAssertTrue(element("call.problem").waitForExistence(timeout: 20))
        pass(0.7)
        snapshot("refused-no-connection")
        try server(["down": false])
        element("call.start").tap()
        try wait("the second try") { self.state == "Listening" }
        try wait("words") { self.element("call.words").exists }
        pass(4)
        try server(["signedOut": true])
        try wait("the sign-in is over", 60) { self.element("call.why").exists }
        pass(0.5)
        snapshot("signed-out")
        XCTAssertTrue(element("call.unsaved").exists, "what they said last can be copied")
        element("call.copy").tap()
        XCTAssertEqual(element("call.copy").label, "Copied")
        element("call.signIn").tap()
        try wait("the sign-in screen") { !self.element("call.why").exists }
        pass(1.5)
        snapshot("sign-in")
    }

    /// A link to a call: its page waits for the button, and without live calls Voice opens.
    func testALinkToACall() throws {
        try launch(explained: true, route: "/call?node=501")
        XCTAssertTrue(element("call.start").waitForExistence(timeout: 20))
        pass(1)
        snapshot("link")
        XCTAssertTrue(try happened("start").isEmpty, "a link starts nothing")
        app.terminate()
        try launch(explained: true, route: "/call?node=501", liveCall: false)
        XCTAssertTrue(element("voice.record").waitForExistence(timeout: 20))
        pass(1)
        snapshot("link-without-live-calls")
        XCTAssertFalse(element("call.start").exists)
        XCTAssertFalse(element("voice.startCall").exists)
    }

    /// The card on the lock screen, and Mute on it (iOS 18).
    func testLockScreen() throws {
        try launch(explained: true)
        try startFromVoice()
        try wait("words") { self.element("call.words").exists }
        let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        let lock = NSSelectorFromString("pressLockButton")
        XCUIDevice.shared.perform(lock)
        pass(2)
        XCUIDevice.shared.press(.home) // the screen goes on, still locked
        pass(3)
        if springboard.buttons["Allow"].exists { springboard.buttons["Allow"].tap() }
        pass(1)
        snapshot("lock-screen")
        let mute = springboard.buttons["Mute"].firstMatch
        XCTAssertTrue(mute.waitForExistence(timeout: 5), "Mute on the lock screen")
        mute.tap()
        pass(4)
        snapshot("lock-screen-muted")
        XCTAssertTrue(springboard.buttons["Unmute"].firstMatch.exists)
        app.activate()
        pass(1.5) // the page comes up from the lock screen
        try wait("the page says so, too") { self.element("call.mute").exists && self.element("call.mute").label == "Unmute" }
        element("call.end").tap()
        XCTAssertTrue(element("thread.focal").waitForExistence(timeout: 20), "the thread opens")
        XCUIDevice.shared.press(.home)
        XCUIDevice.shared.perform(lock)
        pass(2)
        XCUIDevice.shared.press(.home)
        pass(2)
        snapshot("lock-screen-after")
        XCTAssertFalse(springboard.staticTexts["Call with Loore"].exists)
    }

    /// Nobody speaks for three minutes.
    func testSilence() throws {
        try launch(explained: true)
        try startFromVoice()
        try wait("the call is on") { self.state == "Listening" }
        pass(20)
        snapshot("silence")
        try wait("the call ends", 220) { self.element("call.why").exists }
        pass(0.5)
        snapshot("silence-over")
        XCTAssertFalse(element("call.openThread").exists, "nothing was said, so there is no thread")
    }
}
