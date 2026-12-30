import XCTest

/// Recordings that are live conversations (`docs/LIVE-CALL.md`, "iPhone"), from Record
/// to the thread in the Log, without a model, a microphone or a loudspeaker:
/// `scripts/call_server.js` is the server and the transcription, and the app plays
/// sound files as the person (`-LooreDebugCallSound`). Not in CI.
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
        wait(for: [done], timeout: 60)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(body)) as? [String: Any])
    }

    /// Since this test began: a walk of several has one server.
    private func happened(_ what: String) throws -> [[String: Any]] {
        let events = try server()["events"] as? [[String: Any]] ?? []
        if earlier == nil { earlier = events.count }
        return events.dropFirst(earlier ?? 0).filter { $0["what"] as? String == what }
    }
    private var earlier: Int?

    private func launch(route: String = "/voice", liveCall: Bool = true) throws {
        _ = try happened("")
        try server(["down": false, "start": NSNull(), "record": NSNull(), "turn": NSNull(), "signedOut": false,
                    "aiUsage": "chat", "liveCall": liveCall, "openAfter": 0, "startAfter": 0, "offers": false,
                    "firstWord": 900, "closing": "aloud", "closingWords": 20_000, "closingDone": 35_000, "closingCard": false])
        let folder = try XCTUnwrap(value("LOORE_CALL_SOUND"))
        app = XCUIApplication()
        app.launchArguments += ["-LooreEnvironment", "local", "-LooreResetState", "YES", "-LooreSessionCookie", "ines",
                                "-LooreSkipUpdates", "YES", "-LooreTheme", value("LOORE_THEME") ?? "dark",
                                "-LooreRoute", route, "-LooreDebugCallSound", folder,
                                "-loore.debug.localBackendURL", value("LOORE_CALL_SERVER") ?? ""]
        if let size = value("LOORE_TEXT_SIZE") {
            app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategory" + size]
        }
        if value("LOORE_LANDSCAPE") != nil { XCUIDevice.shared.orientation = .landscapeLeft }
        app.launch()
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private var state: String { element("call.state").exists ? element("call.state").label : "" }

    private func wait(_ what: String, _ seconds: TimeInterval = 20, _ isTrue: () throws -> Bool) throws {
        // GitHub's machine needs seconds for one look at the screen.
        let end = Date().addingTimeInterval(max(seconds * 3, 40))
        while Date() < end {
            if try isTrue() { return }
            RunLoop.current.run(until: Date().addingTimeInterval(0.1))
        }
        snapshot("failed")
        XCTFail("not in \(seconds) s: \(what); the screen says \"\(state)\"")
    }

    private func pass(_ seconds: TimeInterval) { RunLoop.current.run(until: Date().addingTimeInterval(seconds)) }

    /// As a phone call that comes, and one that is over (`CallController`, Debug builds).
    private func notify(_ name: String) {
        CFNotificationCenterPostNotification(CFNotificationCenterGetDarwinNotifyCenter(),
                                             CFNotificationName("org.loore.debug.call.\(name)" as CFString), nil, nil, true)
    }

    private func record() throws {
        let button = element("voice.record")
        XCTAssertTrue(button.waitForExistence(timeout: 20), "Record on the Voice screen")
        button.tap()
    }

    /// Stop, and the spoken reply after it: the usual one, or Loore's closing words.
    private func stopAndHearTheReply() throws {
        element("voice.stop").tap()
        try wait("the usual reply", 30) { self.element("voice.continue").exists }
        XCTAssertEqual(state, "")
        pass(2)
        snapshot("reply-is-heard")
    }

    /// Where Loore has answered everything already, there is no reply after Stop. What stands
    /// there then: "Continue" under a reply, or Record.
    private func stopAndWait(_ name: String? = nil) throws -> XCUIElement {
        element("voice.stop").tap()
        if let name {
            pass(0.5)
            snapshot(name)
        }
        try wait("the usual reply, or Record", 45) {
            self.element("voice.continue").exists || self.element("voice.record").exists
        }
        return element("voice.continue").exists ? element("voice.continue") : element("voice.record")
    }

    private func openLog() {
        app.tabBars.buttons["Log"].tap()
        pass(2)
    }

    // MARK: The walks

    /// One way to speak: Record, a conversation with every state once, Stop, Loore's closing
    /// words, Record again, and the thread with an answer that was spoken over.
    func testWholeConversation() throws {
        try launch()
        XCTAssertTrue(element("voice.record").waitForExistence(timeout: 20))
        XCTAssertFalse(element("voice.startCall").exists)
        snapshot("voice")
        try record()
        pass(0.2)
        snapshot("pressed")
        try wait("it is live") { self.state == "Listening" }
        pass(0.4)
        snapshot("listening")
        var seen: [String] = []
        var last = ""
        var isSlow = false
        // Every state, a moment after it came.
        try wait("the last question", 260) {
            let now = self.state
            if now != last {
                last = now
                seen.append(now)
                self.pass(now == "Thinking" ? 0.3 : 2.5)
                if seen.count <= 14 { self.snapshot(now.lowercased()) }
            }
            let said = try self.happened("turn").last?["text"] as? String ?? ""
            // Stop has to come before Loore begins to answer the last question: over its voice
            // Stop means silence.
            if said.contains("nobody"), !isSlow {
                isSlow = true
                try self.server(["firstWord": 6000])
            }
            return said.contains("about the spring")
        }
        XCTAssertGreaterThan(try happened("stop").count, 0, "she spoke over Loore")
        XCTAssertGreaterThan(try happened("let go").count, 0, "what is answered leaves the recording")
        try server(["closingCard": true])
        element("voice.stop").tap()
        try wait("Record is back at once", 5) { self.element("voice.record").exists }
        XCTAssertTrue(element("voice.noting").exists)
        XCTAssertFalse(element("voice.thinking").exists)
        snapshot("noting")
        try wait("the closing words are said", 30) { self.element("voice.continue").exists }
        try wait("and shown") { self.element("voice.closing").exists }
        snapshot("closing-words")
        // Paused, its line comes to rest.
        if element("voice.playPause").label == "Pause" {
            element("voice.playPause").tap()
            pass(4)
            snapshot("closing-words-paused")
            element("voice.playPause").tap()
        }
        try wait("all is noted", 30) { !self.element("voice.noting").exists }
        XCTAssertTrue(element("voice.closing").exists)
        let task = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "Call her on Sunday")).firstMatch
        try wait("the change it proposes is a card") { task.exists }
        snapshot("closed-with-a-card")
        XCTAssertTrue(try happened("finalize").isEmpty, "Stop was answered in the conversation")

        // The next recording is live again.
        element("voice.continue").tap()
        try wait("it is live again") { ["Listening", "Thinking"].contains(self.state) }
        snapshot("live-again")
        element("voice.stop").tap()
        openLog()
        snapshot("log")
        app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "I")).firstMatch.tap()
        XCTAssertTrue(element("thread.focal").waitForExistence(timeout: 15))
        // Above the newest answer, where the thread opens. A closed card shows only what was
        // said; the rest stands in the open one.
        let said = app.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@", "That's a hard thing to see")).firstMatch
        for _ in 0..<12 where !said.exists || !said.isHittable {
            app.swipeDown()
            pass(0.5)
        }
        snapshot("thread")
        let open = app.buttons.matching(NSPredicate(format: "label == %@", "Expand preview")).allElementsBoundByIndex
            .filter { $0.frame.minY >= said.frame.minY }.min { $0.frame.minY < $1.frame.minY }
        open?.tap()
        pass(1)
        snapshot("thread-spoken-over")
        XCTAssertTrue(element("answer.neverSaid").exists, "You spoke here. Loore didn't say the rest:")
        XCTAssertEqual(try happened("not found").filter { ($0["path"] as? String ?? "").contains("call") }.count, 0)
    }

    /// Mute, the places, a phone call, a lost connection that comes back.
    func testStates() throws {
        try launch()
        try record()
        try wait("the press starts both") { self.state == "Listening" }
        try wait("words") { self.element("call.words").exists }
        pass(3)
        snapshot("words")
        // Also with the phone on its side.
        XCTAssertLessThan(element("voice.stop").frame.maxY, app.tabBars.firstMatch.frame.minY, "Stop above the tabs")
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

        notify("hold")
        try wait("a phone call takes the sound") { self.element("voice.resume").exists }
        pass(0.5)
        snapshot("held")
        XCTAssertEqual(element("voice.resume").label, "Continue")
        element("voice.resume").tap()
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
        _ = try stopAndWait()
    }

    /// Whatever happens to the conversation, the recording has every word, and nobody is
    /// alarmed.
    func testTheRecordingGoesOnAlone() throws {
        // Not started: too many in an hour.
        try launch()
        try server(["start": "hour"])
        try record()
        try wait("a recording as ever") { self.state == "Recording" }
        pass(2)
        snapshot("not-live")
        XCTAssertTrue(element("voice.elapsed").exists)
        XCTAssertTrue(element("call.explanation").label.contains("Loore answers when you press Stop."))
        element("call.mute").tap()
        try wait("Muted") { self.state == "Muted" }
        snapshot("not-live-muted")
        element("call.mute").tap()
        try stopAndHearTheReply()
        XCTAssertEqual(try happened("finalize").count, 1)
        // Somebody who is silent after the connection has gone sees "Reconnecting" until it is back.
        if ProcessInfo.processInfo.environment["LOORE_CALL_FIRST_HALF"] != nil { return }

        // The connection goes in the middle of it, for longer than it is waited for.
        try server(["start": NSNull()])
        element("voice.continue").tap()
        try wait("live") { self.state == "Listening" }
        try server(["down": true])
        try wait("it says so") { self.state == "Reconnecting" }
        try wait("the recording is all there is", 60) { self.state == "Recording" }
        pass(1)
        snapshot("went-on-alone")
        try server(["down": false])
        pass(2)
        try stopAndHearTheReply()
        XCTAssertEqual(try happened("finalize").count, 2)
    }

    /// After Stop: closing words that are only shown, none at all, and Record before they begin.
    func testLooreClosesTheConversation() throws {
        for closing in ["silent", "nothing", "failed", "aloud"] {
            // The app waits 2 s for the server's answer to Stop; GitHub's machine can need longer.
            for attempt in 1...4 {
                try launch()
                try server(["closing": closing, "closingWords": 20_000, "closingDone": 35_000])
                let before = try happened("timing").count
                try record()
                // As it begins to sound, Stop would let this answer end: a slow machine says
                // "Speaking" seconds before.
                try wait("Loore is heard", 60) { try self.happened("timing").count > before }
                pass(1.5)
                element("voice.stop").tap()
                try wait("Record is back at once", 5) { self.element("voice.record").exists }
                if element("voice.noting").exists { break }
                XCTAssertLessThan(attempt, 4, "Loore notes it down")
            }
            let place = element("voice.record").frame
            switch closing {
            case "silent":
                try wait("its words") { self.element("voice.closing").exists }
                snapshot("closing-silent")
                XCTAssertEqual(element("voice.record").frame, place, "Record stays where it is")
                try wait("all is noted") { !self.element("voice.noting").exists }
                XCTAssertFalse(element("voice.continue").exists, "nothing is played")
                snapshot("closing-silent-done")
            case "nothing", "failed":
                try wait("nothing is said of it") { !self.element("voice.noting").exists }
                XCTAssertFalse(element("voice.closing").exists)
                snapshot("closing-\(closing)")
            default:
                element("voice.record").tap()
                try wait("it is live again", 30) { self.state == "Listening" }
                XCTAssertFalse(element("voice.closing").exists)
                let last = try happened("the closing turn").last?["reply"] as? Int
                XCTAssertEqual(try happened("start").last?["node"] as? Int, last, "under the closing turn")
                pass(4)
                XCTAssertFalse(element("voice.continue").exists, "its words are not said any more")
                snapshot("closing-record")
            }
        }
    }

    /// The server takes long to open the recording: what is said from the press on is heard
    /// all the same, and Stop counts, too.
    func testASlowServerCostsNoWord() throws {
        try launch()
        try server(["openAfter": 6000])
        try record()
        pass(4)
        XCTAssertEqual(state, "Starting")
        snapshot("slow-starting")
        try wait("the words from before") {
            self.element("call.words").exists && self.element("call.words").label.contains("sister")
        }
        snapshot("slow-words")
        try wait("Loore answers them", 60) { self.state == "Speaking" }
        XCTAssertTrue((try happened("turn").first?["text"] as? String ?? "").hasPrefix("Hi."), "from the first word on")
        // As Loore begins: this answer is said to its end.
        let next = try stopAndWait("slow-last-answer")

        let before = try happened("turn").count + happened("finalize").count
        next.tap()
        pass(4)
        XCTAssertEqual(state, "Starting")
        element("voice.stop").tap()
        pass(0.3)
        snapshot("slow-stop")
        try wait("the usual reply", 40) { self.element("voice.continue").exists }
        snapshot("slow-reply")
        XCTAssertGreaterThan(try happened("turn").count + happened("finalize").count, before, "what was said has its answer")
    }

    /// A full connection: the answer to the conversation's start takes seven seconds longer
    /// than the recording's. It says "Starting", and then has every word. Without any answer
    /// the recording is all there is, and the screen says why.
    func testTheStartIsAnsweredLate() throws {
        try launch()
        try server(["openAfter": 2000, "startAfter": 9000])
        try record()
        pass(7)
        XCTAssertEqual(state, "Starting")
        snapshot("late-starting")
        try wait("Loore answers", 60) { self.state == "Speaking" }
        let turns = try happened("turn")
        XCTAssertTrue((turns.first?["text"] as? String ?? "").hasPrefix("Hi."), "from the first word on")
        snapshot("late-speaking")
        let next = try stopAndWait()

        try server(["openAfter": 0, "startAfter": 40_000])
        next.tap()
        pass(15)
        XCTAssertEqual(state, "Starting")
        try wait("the recording is all there is", 20) { self.state == "Recording" }
        XCTAssertEqual(element("call.explanation").label, "The connection is slow. Loore answers after Stop.")
        snapshot("late-recording")
        try stopAndHearTheReply()
        XCTAssertGreaterThan(try happened("finalize").count, 0)
    }

    /// Voice is left while the server still opens the recording: what was said is offered as
    /// unfinished.
    func testLeavingBeforeTheRecordingIsOpen() throws {
        try launch()
        try server(["openAfter": 6000, "offers": true])
        try record()
        pass(4)
        XCTAssertEqual(state, "Starting")
        element("voice.stop").tap()
        app.navigationBars.buttons.element(boundBy: 0).tap()
        pass(1)
        snapshot("left")
        try server(["openAfter": 0])
        try wait("it is on the server", 40) { try self.happened("release").count == 1 }
        XCTAssertEqual(try happened("finalize").count, 0)
        let voice = element("home.voice")
        (voice.exists ? voice : element("home.reflect")).tap()
        XCTAssertTrue(app.buttons["Continue recording"].waitForExistence(timeout: 20))
        pass(1)
        snapshot("left-offered")
    }

    /// The server is in trouble for the start, and the person is still there: it is said, and
    /// offered by itself as soon as the server is well again.
    func testAStartThatFailsKeepsWhatWasSaid() throws {
        try launch()
        try server(["openAfter": 4000, "offers": true, "record": "trouble"])
        try record()
        let message = app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "What you said is kept")).firstMatch
        XCTAssertTrue(message.waitForExistence(timeout: 15))
        snapshot("start-failed")
        // From the first try that fails it is on the screen, and Record can be pressed.
        XCTAssertTrue(element("voice.kept").waitForExistence(timeout: 15))
        XCTAssertTrue(element("voice.record").isEnabled)
        snapshot("kept")
        try server(["openAfter": 0, "record": NSNull()])
        XCTAssertTrue(app.buttons["Continue recording"].waitForExistence(timeout: 40))
        pass(1)
        snapshot("start-failed-offered")
        XCTAssertEqual(try happened("release").count, 1)
    }

    /// "Just listen": from then on Loore only listens (a folder whose answer to the words
    /// is `[silent until stop]`).
    func testJustListen() throws {
        try launch()
        try record()
        try wait("it was asked to only listen", 60) { self.state == "Listening until you press Stop" }
        pass(1)
        snapshot("until-stop")
        let turns = try happened("turn").count
        pass(15)
        XCTAssertEqual(try happened("turn").count, turns, "no pause is a question any more")
        try stopAndHearTheReply()
    }

    /// What refuses a recording says so as it always has.
    func testRefusals() throws {
        try launch()
        for reason in ["none", "limit", "thread"] {
            try server(["record": reason])
            try record()
            pass(2)
            snapshot("refused-\(reason)")
            XCTAssertEqual(state, "", reason)
            if element("voice.aiBlock.back").exists { element("voice.aiBlock.back").tap() }
            app.terminate()
            try launch()
        }
        try server(["down": true])
        try record()
        pass(3)
        snapshot("refused-no-connection")
        XCTAssertEqual(state, "")
    }

    /// The old address of a call, and the app with the switch off.
    func testSwitchedOffNothingIsNew() throws {
        try launch(route: "/call?node=501", liveCall: false)
        XCTAssertTrue(element("voice.record").waitForExistence(timeout: 20))
        XCTAssertTrue(try happened("start").isEmpty, "a link starts nothing")
        pass(1)
        snapshot("off")
        try record()
        XCTAssertTrue(element("voice.elapsed").waitForExistence(timeout: 60))
        pass(2)
        snapshot("off-recording")
        XCTAssertFalse(element("call.state").exists)
        XCTAssertFalse(element("call.mute").exists)
        XCTAssertTrue(try happened("start").isEmpty)
        XCTAssertEqual(try happened("recording begins").last?["parent"] as? Int, 501, "in the link's thread")
    }

    /// The card on the lock screen, and Mute and Stop on it (iOS 18).
    func testLockScreen() throws {
        try launch()
        try record()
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
        springboard.buttons["Unmute"].firstMatch.tap()
        pass(2)
        springboard.buttons["Stop and send"].firstMatch.tap()
        pass(4)
        snapshot("lock-screen-reply")
        app.activate()
        try wait("the usual reply", 30) { self.element("voice.continue").exists }
    }

    /// Nobody speaks for three minutes (a folder without sound files).
    func testSilence() throws {
        try launch()
        try record()
        try wait("it is live") { self.state == "Listening" }
        pass(20)
        snapshot("silence")
        // Three minutes. Nothing was answered yet, so it ends as with Stop: the recording has
        // what live may not have heard, and is never dropped without a word.
        try wait("it ends", 220) { self.element("voice.continue").exists }
        XCTAssertEqual(try happened("finalize").count, 1)
        snapshot("silence-over")
    }
}
