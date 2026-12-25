import XCTest

/// An errand from its offer to the person's word on what came back (A.240), against a
/// server whose providers are played (not in CI, nothing is billed). The person is
/// invented. Set, with the `TEST_RUNNER_` prefix:
/// - `LOORE_BACKEND_URL`, `LOORE_SESSION_COOKIE`: the played server and its person.
/// - `LOORE_ERRAND_OFFER`: the reply that holds an offer (`/node/<id>`).
/// - `LOORE_ERRAND_ROUTE`: the page `testShow` opens and photographs.
/// - `LOORE_ERRAND_FLAGS`: the folder where the server looks for the files `down`
///   (no answer about errands), `off` (errands are off) and `fail` (the provider fails).
/// - `LOORE_SCREENSHOT_DIR`, `LOORE_NAME` (the pictures' first word), `LOORE_THEME`,
///   `LOORE_TEXT_SIZE` (e.g. `AccessibilityXL`), `LOORE_LANDSCAPE=1`.
final class ErrandUITests: XCTestCase {
    private var env: [String: String] { ProcessInfo.processInfo.environment }
    private func setting(_ name: String) -> String? { env[name].flatMap { $0.isEmpty ? nil : $0 } }
    private var app: XCUIApplication!
    private var backend: String { setting("LOORE_BACKEND_URL") ?? "http://127.0.0.1:3101" }

    override func setUp() { continueAfterFailure = false }

    override func tearDown() {
        for name in ["down", "off", "fail"] { flag(name, false) }
        XCUIDevice.shared.orientation = .portrait
    }

    // MARK: Helpers

    private func launch(_ route: String, updates: Bool = false, more: [String] = []) throws {
        let cookie = try XCTUnwrap(setting("LOORE_SESSION_COOKIE"), "set TEST_RUNNER_LOORE_SESSION_COOKIE")
        app = XCUIApplication()
        app.launchArguments = ["-LooreEnvironment", "local", "-LooreResetState", "YES", "-LooreSessionCookie", cookie,
                               "-LooreTheme", setting("LOORE_THEME") ?? "dark", "-LooreRoute", route,
                               "-loore.debug.localBackendURL", backend, "-loore.debug.localFrontendURL", backend] + more
        if !updates { app.launchArguments += ["-LooreSkipUpdates", "YES"] }
        if let size = setting("LOORE_TEXT_SIZE") {
            app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategory\(size)"]
        }
        app.launch()
        if setting("LOORE_LANDSCAPE") != nil { XCUIDevice.shared.orientation = .landscapeLeft }
    }

    private func flag(_ name: String, _ on: Bool) {
        guard let folder = setting("LOORE_ERRAND_FLAGS") else { return }
        let file = URL(fileURLWithPath: folder).appendingPathComponent(name)
        if on { try? Data().write(to: file) } else { try? FileManager.default.removeItem(at: file) }
    }

    private func snapshot(_ name: String) {
        let shot = XCUIScreen.main.screenshot()
        let attachment = XCTAttachment(screenshot: shot)
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        guard let dir = setting("LOORE_SCREENSHOT_DIR") else { return }
        let first = setting("LOORE_NAME").map { $0 + "-" } ?? ""
        try? shot.pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(first)\(name).png"))
    }

    @discardableResult
    private func server(_ path: String, put: [String: Any]? = nil) throws -> [String: Any] {
        var request = URLRequest(url: try XCTUnwrap(URL(string: backend + path)))
        if let put {
            request.httpMethod = "PUT"
            request.httpBody = try JSONSerialization.data(withJSONObject: put)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        request.setValue("session=\(setting("LOORE_SESSION_COOKIE") ?? "")", forHTTPHeaderField: "Cookie")
        var result = Data()
        let done = expectation(description: path)
        URLSession.shared.dataTask(with: request) { data, _, _ in result = data ?? Data(); done.fulfill() }.resume()
        wait(for: [done], timeout: 15)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: result) as? [String: Any])
    }

    private func element(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    /// Waits for the page with this heading.
    private func page(_ title: String, timeout: TimeInterval = 20, file: StaticString = #filePath, line: UInt = #line) {
        let heading = app.staticTexts.matching(NSPredicate(format: "identifier == 'errand.title' AND label == %@", title)).firstMatch
        XCTAssertTrue(heading.waitForExistence(timeout: timeout), "no page \"\(title)\"", file: file, line: line)
        usleep(500_000)
    }

    /// Scrolls until the element can be pressed.
    @discardableResult
    private func reach(_ id: String, orNot: Bool = false, file: StaticString = #filePath, line: UInt = #line) -> XCUIElement {
        let it = element(id)
        if orNot, !it.exists { return it }
        XCTAssertTrue(it.waitForExistence(timeout: 15), "\(id) isn't there", file: file, line: line)
        for _ in 0..<25 {
            let frame = it.frame
            if frame.minY > 90, frame.maxY < lowest, it.isHittable { break }
            drag(up: frame.midY > app.frame.midY)
        }
        return it
    }

    /// The lowest point that nothing covers.
    private var lowest: CGFloat {
        let keyboard = app.keyboards.firstMatch
        return keyboard.exists ? keyboard.frame.minY - 50 : app.frame.height - 110
    }

    private func drag(up: Bool) {
        let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: up ? 0.5 : 0.28))
        from.press(forDuration: 0.02, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: up ? 0.28 : 0.5)))
        usleep(250_000)
    }

    /// The cursor goes to the end of the note, which is longer than the screen.
    private func writeAtTheEnd(_ sheet: XCUIElement, _ words: String) {
        for _ in 0..<25 {
            let end = sheet.frame.maxY
            if end > 170, end < lowest { break }
            drag(up: end.isFinite && end >= lowest) // not finite: above the screen
        }
        app.coordinate(withNormalizedOffset: .zero)
            .withOffset(CGVector(dx: sheet.frame.maxX - 12, dy: sheet.frame.maxY - 8)).tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5))
        sheet.typeText(words)
    }

    private func press(_ id: String, file: StaticString = #filePath, line: UInt = #line) {
        reach(id, file: file, line: line).tap()
    }

    /// What stands where: the same after a drag means the page's end was reached.
    private var layout: String {
        app.debugDescription.replacingOccurrences(of: #"0x[0-9a-f]+|elementID: [0-9.]+|Vertical scroll bar.*|value: \d+%"#, with: "",
                                                  options: .regularExpression)
    }

    /// The whole page, picture by picture.
    private func pictures(_ name: String, most: Int = 6) {
        snapshot("\(name)-1")
        var before = layout
        for number in 2..<max(3, most + 1) {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: 0.8))
                .press(forDuration: 0.02, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: 0.2)))
            usleep(900_000)
            let now = layout
            if now == before { break }
            before = now
            snapshot("\(name)-\(number)")
        }
    }

    // MARK: The walk

    /// The offer, the questions, the note changed in the last moment, the way, back.
    func testWholeErrand() throws {
        try offerAndQuestions()
        try noteAndWay()
    }

    /// The same from the note on, with a server that has it already.
    func testNoteAndWay() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_OFFER")))
        press("errand.open")
        try noteAndWay()
    }

    private func offerAndQuestions() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_OFFER"), "set TEST_RUNNER_LOORE_ERRAND_OFFER"))
        reach("errand.write")
        snapshot("01-offer")
        press("errand.write")
        page("The note")
        XCTAssertFalse(element("errand.sheet").exists)
        snapshot("02-writing")
        page("Two questions first", timeout: 30)
        snapshot("03-questions")
        element("errand.answer.0").tap()
        element("errand.answer.0").typeText("Germany")
        snapshot("04-answered")
        // A look at the session, and back: the answer still stands there.
        press("errand.session")
        press("errand.open")
        page("Two questions first")
        XCTAssertEqual(element("errand.answer.0").value as? String, "Germany")
        press("errand.answers")
        XCTAssertTrue(element("errand.sheet").waitForExistence(timeout: 40))
    }

    private func noteAndWay() throws {
        page("The note")
        pictures("05-note")
        // A line that stays the person's (the played note has none), there when the page is opened again.
        let id = try XCTUnwrap(server("/api/nodes/\(offerNode)")["tool_calls_meta"] as? [[String: Any]])
            .compactMap { $0["errand_id"] as? Int }.first
        let errand = "/api/errands/\(try XCTUnwrap(id))"
        try server(errand, put: ["hers": "Whether you sign, and what you tell Ms Pohl."])
        press("errand.session")
        press("errand.open")
        page("The note")
        press("errand.strike")
        XCTAssertTrue(app.buttons["Put it back"].waitForExistence(timeout: 5))
        snapshot("06-struck")
        app.buttons["Put it back"].tap()

        let sheet = app.textViews["errand.sheet"]
        writeAtTheEnd(sheet, "\nThe hall is on the ground floor.")
        snapshot("07-changing")
        XCTAssertTrue(app.staticTexts["Saved."].waitForExistence(timeout: 6))
        // In a tunnel: it isn't saved, it says so, and nothing is lost.
        flag("down", true)
        sheet.typeText(" It has one door.")
        XCTAssertTrue(app.staticTexts["Your changes are not saved yet."].waitForExistence(timeout: 8))
        reach("errand.saved")
        snapshot("08-not-saved")
        press("errand.send")
        XCTAssertTrue(app.staticTexts["Loore did not answer. Try again in a moment."].waitForExistence(timeout: 15))
        snapshot("09-not-sent")
        XCTAssertTrue(sheet.exists)
        flag("down", false)
        XCTAssertTrue(app.staticTexts["Saved."].waitForExistence(timeout: 12))
        // Sent with a change of the last moment, not saved before.
        writeAtTheEnd(sheet, " And two windows.")
        let stood = try XCTUnwrap(sheet.value as? String)
        press("errand.send")
        page("On its way")
        snapshot("10-away-start")
        XCTAssertEqual(try server(errand)["sent"] as? String, stood)
        XCTAssertTrue(stood.hasSuffix("The hall is on the ground floor. It has one door. And two windows."))
        XCTAssertTrue(app.buttons["errand.page"].firstMatch.waitForExistence(timeout: 40))
        snapshot("11-away")
        // Away from the page, and out of the app, and back.
        app.navigationBars.buttons.firstMatch.tap()
        reach("errand.open")
        snapshot("12-offer-sent")
        XCUIDevice.shared.press(.home)
        sleep(3)
        app.activate()
        press("errand.open")
        XCTAssertTrue(app.staticTexts.matching(identifier: "errand.title").firstMatch.waitForExistence(timeout: 10))
        page("It is back", timeout: 150)
        pictures("13-back")
        press("errand.session")
        inTheSession()
    }

    private var offerNode: Int { Int((setting("LOORE_ERRAND_OFFER") ?? "").split(separator: "/").last ?? "") ?? 0 }

    /// The entry with what came back: the answer, Loore's words under it, the rest.
    private func inTheSession() {
        XCTAssertTrue(element("errand.meaning").waitForExistence(timeout: 20))
        sleep(2) // the page has scrolled to the entry
        pictures("14-session")
        let findings = app.buttons.matching(NSPredicate(format: "label ENDSWITH 'findings with their sources'")).firstMatch
        let answer = app.descendants(matching: .any).matching(identifier: "thread.focal").firstMatch
        XCTAssertTrue(answer.exists)
        XCTAssertLessThan(element("errand.meaning").frame.minY, findings.frame.minY)
        press("errand.copyDraft")
        XCTAssertTrue(element("errand.copied").waitForExistence(timeout: 3))
        press("errand.fine")
        XCTAssertTrue(element("errand.isFine").waitForExistence(timeout: 8))
        snapshot("15-fine")
    }

    // MARK: One page

    /// Opens a page and photographs it from top to bottom; with `LOORE_AUDIT=1` the
    /// system's own check of accessibility runs over it too.
    func testShow() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_ROUTE"), "set TEST_RUNNER_LOORE_ERRAND_ROUTE"),
                   updates: setting("LOORE_UPDATES") != nil)
        sleep(5)
        if setting("LOORE_AUDIT") != nil {
            try app.performAccessibilityAudit { issue in
                print("AUDIT \(issue.compactDescription) | \(issue.element?.identifier ?? "-") | \(issue.element?.label.prefix(60) ?? "")")
                return true
            }
        }
        if setting("LOORE_OPEN") != nil { openFolds() }
        pictures("show", most: 12)
    }

    /// Reading a long entry to its end (`LOORE_ERRAND_ROUTE`, its folds opened): each
    /// drag moves it up, and it never jumps back.
    func testReadingToTheEnd() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_ROUTE")))
        let entry = element("thread.focal")
        XCTAssertTrue(entry.waitForExistence(timeout: 20))
        sleep(3)
        openFolds()
        reach("errand.meaning", orNot: true)
        var tops = [entry.frame.minY]
        for _ in 0..<20 {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: 0.8))
                .press(forDuration: 0.02, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: 0.3)))
            usleep(1_000_000)
            tops.append(entry.frame.minY)
            if tops.last == tops.dropLast().last || tops.last?.isFinite != true { break }
        }
        print("AUDIT tops \(tops.map { $0.isFinite ? String(Int($0)) : "gone" }.joined(separator: " "))")
        for (before, after) in zip(tops, tops.dropFirst()) where after.isFinite {
            XCTAssertLessThanOrEqual(after, before + 2, "it jumped back")
        }
    }

    private func openFolds() {
        for fold in app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'errand.fold.'")).allElementsBoundByIndex.reversed() {
            reach(fold.identifier).tap()
        }
    }

    /// "Read all of it in your session", there and back, five times. `LOORE_ERRAND_ROUTE` is
    /// an errand that is back, or the reply that offered it.
    func testReadAllInTheSession() throws {
        let route = try XCTUnwrap(setting("LOORE_ERRAND_ROUTE"))
        try launch(route)
        if route.hasPrefix("/node") { press("errand.open") }
        for round in 1...5 {
            press("errand.session")
            XCTAssertTrue(element("errand.meaning").waitForExistence(timeout: 20), "round \(round)")
            sleep(1)
            app.navigationBars.buttons.firstMatch.tap()
            XCTAssertTrue(element("errand.session").waitForExistence(timeout: 10), "round \(round)")
        }
    }

    /// From the offering reply: the note sent, back, and "Read all of it in your session".
    func testFromSendToTheSession() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_OFFER")))
        press("errand.open")
        press("errand.send")
        page("It is back", timeout: 150)
        if setting("LOORE_SCROLL") != nil { pictures("hang") }
        press("errand.session")
        XCTAssertTrue(element("errand.meaning").waitForExistence(timeout: 20))
        sleep(1)
        XCTAssertTrue(element("errand.meaning").exists)
    }

    // MARK: Other ways

    func testNotNow() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_OFFER")))
        press("errand.notNow")
        XCTAssertTrue(element("errand.write").waitForNonExistence(timeout: 8))
        XCTAssertTrue(element("errand.offer").exists)
        XCTAssertFalse(element("errand.open").exists)
        snapshot("not-now")
    }

    /// Errands were switched off: the address leads nowhere. An offer from before still
    /// has its buttons (the reply's record says so, on the web too); the press says it.
    func testOff() throws {
        flag("off", true)
        try launch("/errands/1")
        page("This errand is not there")
        snapshot("off-errand")
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_OFFER")))
        press("errand.write")
        XCTAssertTrue(element("errand.problem").waitForExistence(timeout: 8))
        XCTAssertFalse(element("errand.open").exists)
        snapshot("off-offer")
    }

    /// On its way: "Stop", then the errand is sent again with what is missing, and deleted.
    func testStopAgainAndDelete() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_ROUTE")))
        page("The note")
        press("errand.send")
        page("On its way")
        XCTAssertTrue(app.buttons["errand.page"].firstMatch.waitForExistence(timeout: 40))
        // Above the trail, which grows below it.
        XCTAssertLessThan(element("errand.stop").frame.maxY, app.buttons["errand.page"].firstMatch.frame.minY)
        press("errand.stop")
        page("Stopped")
        pictures("stopped")
        press("errand.again")
        element("errand.missing").tap()
        element("errand.missing").typeText("The town is Weimar.")
        snapshot("missing")
        press("errand.addMissing")
        page("The note")
        let sheet = app.textViews["errand.sheet"]
        XCTAssertTrue(sheet.waitForExistence(timeout: 10))
        XCTAssertTrue((sheet.value as? String ?? "").contains("The town is Weimar."))
        pictures("again")
        press("errand.delete")
        XCTAssertTrue(element("errand.confirmDelete").waitForExistence(timeout: 5))
        snapshot("delete")
        element("errand.keep").tap()
        press("errand.delete")
        XCTAssertTrue(element("errand.confirmDelete").waitForExistence(timeout: 5))
        element("errand.confirmDelete").tap()
        XCTAssertTrue(element("thread.focal").waitForExistence(timeout: 15))
    }

    /// The provider does not answer: the note comes back without a result.
    func testFailed() throws {
        try launch(try XCTUnwrap(setting("LOORE_ERRAND_ROUTE")))
        page("The note")
        flag("fail", true)
        press("errand.send")
        page("It came back without a result", timeout: 240)
        pictures("failed")
    }

    /// The offer after a spoken reply: the session goes on, the note is a link.
    func testVoice() throws {
        try launch("/voice?parent=\(offerNode)&resume=\(offerNode)")
        reach("errand.write")
        snapshot("voice-offer")
        press("errand.write")
        XCTAssertTrue(element("errand.open").waitForExistence(timeout: 15))
        XCTAssertTrue(element("voice.continue").exists || app.buttons["Continue"].exists)
        snapshot("voice-open")
        press("errand.open")
        page("Two questions first", timeout: 30)
        press("errand.session")
        XCTAssertTrue(element("errand.open").waitForExistence(timeout: 10))
        press("errand.open")
        page("Two questions first")
        press("errand.dontWrite")
        XCTAssertTrue(element("errand.offer").waitForExistence(timeout: 10))
        XCTAssertFalse(element("errand.open").exists)
        snapshot("voice-dropped")
    }

    /// Home, after it came back: one line under "While you were away".
    func testWhileYouWereAway() throws {
        try launch("/", updates: true)
        XCTAssertTrue(app.staticTexts["Your errand is back"].waitForExistence(timeout: 20))
        snapshot("home-line")
        // The link is what this notice is for: its button is the last one.
        XCTAssertGreaterThan(app.buttons["Take a look"].frame.minX, app.buttons["Got it"].frame.maxX)
        app.buttons["Take a look"].tap()
        XCTAssertTrue(element("errand.meaning").waitForExistence(timeout: 20))
    }
}
