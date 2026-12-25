import XCTest
import SwiftUI
import UIKit
@testable import Loore

/// The note's text between the sheet, this phone and the server: what was taken back stays
/// away, and no unsaved word goes without a sentence (review of #998). The server is played;
/// it keeps a note as `errand_text.seen_text` does. Everything about Ines is invented.
@MainActor
final class ErrandNoteTests: StubbedAppTestCase {
    private static let note = "What is the person liable for who signs for the hall?\n\nThe hall is lent by the town."
    /// Unicode 16; the server's Python has Unicode 15.
    private static let newEmoji = "\u{1FAE9}"
    /// `errand_text.seen_text` leaves signs out of these that `ErrandText.seen` keeps.
    private static let signed = [note + "\nBy Friday\u{203C}\u{FE0F}", note + "\nI am tired of it " + newEmoji]
    private var server = ErrandNoteTests.note
    private var state = "note"
    private var sent = ""
    /// No request arrives.
    private var offline = false
    /// The request arrives, its answer doesn't.
    private var answerLost = false
    /// After that request nothing arrives any more.
    private var lastContact = false
    private var slow: TimeInterval = 0

    private func seen(_ text: String) -> String {
        // The server takes the sign that makes a picture of "‼" away, and an emoji it doesn't know yet.
        text.replacingOccurrences(of: "\u{203C}\u{FE0F}", with: "\u{203C}", options: .literal)
            .replacingOccurrences(of: Self.newEmoji, with: "", options: .literal)
            .components(separatedBy: "\n")
            .map { $0.replacingOccurrences(of: #"[ \t]+$"#, with: "", options: .regularExpression) }
            .joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func view() -> StubResponse {
        let away = state == "away"
        let all: [String: Any] = [
            "id": 7, "state": state, "step": away ? "searching" : NSNull(), "node_id": 30, "next_id": NSNull(),
            "intention": "", "questions": [[String: Any]](), "text": server, "hers": "", "left_out": [String](), "sent": sent,
            "provider": "Anthropic", "waiting": false, "trail": [[String: Any]](), "result": NSNull(),
            "result_node_id": NSNull(), "meaning": "", "error": NSNull(), "message": NSNull(), "fine": false,
            "sent_at": away ? "2027-01-04T21:10:00Z" : NSNull(),
        ]
        return .json(200, String(data: try! JSONSerialization.data(withJSONObject: all), encoding: .utf8)!)
    }

    override func setUp() async throws {
        try await super.setUp()
        StubURLProtocol.install { [self] request in
            if offline { return StubResponse(failWith: URLError(.notConnectedToInternet)) }
            if state == "gone" { return .json(404, "{\"error\": \"Not found\"}") }
            let body = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
            let send = request.url?.path.hasSuffix("/send") == true
            if request.httpMethod == "PUT" || send {
                guard state == "note" else {
                    return .json(409, "{\"error\": \"This errand has moved on meanwhile.\", \"code\": \"not_now\"}")
                }
                server = seen(body["text"] as? String ?? server)
                if send { state = "away"; sent = server }
                if lastContact { offline = true }
                if answerLost || lastContact { return StubResponse(failWith: URLError(.networkConnectionLost)) }
                var answer = view()
                answer.chunkDelay = slow
                return answer
            }
            return view()
        }
    }

    private func page(save: TimeInterval = 0.05, again: TimeInterval = 60) -> ErrandModel {
        ErrandModel(id: 7, api: app.api, desk: app.errands, times: .init(poll: 5, save: save, saveAgain: again, leave: 0))
    }

    private func eventually(_ condition: @escaping () -> Bool) async -> Bool {
        for _ in 0..<60 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    private func pause(_ time: TimeInterval) async { try? await Task.sleep(nanoseconds: UInt64(time * 1_000_000_000)) }

    /// Waits for a line under the note.
    private func says(_ line: String, _ page: ErrandModel, file: StaticString = #filePath, line at: UInt = #line) async {
        let said = await eventually { page.savedLine == line }
        XCTAssertTrue(said, "not said: \(line)", file: file, line: at)
    }

    // MARK: Taken back

    func testWhatWasTakenBackStaysAway() async {
        let it = page(save: 0.9)
        await it.load()
        it.change(Self.note + " My neighbour Karl signs too.") // pasted
        it.change(Self.note) // and undone
        XCTAssertNil(app.errands.notes[7])
        await pause(1.1)
        await it.look() // the app comes back
        await says(ErrandModel.saved, it)
        XCTAssertEqual(it.text, Self.note)
        XCTAssertEqual(server, Self.note)
    }

    func testWhatWasTakenBackStaysAwayWhenThePageIsOpenedAgain() async {
        let it = page(save: 0.9)
        await it.load()
        it.change(Self.note + "x")
        it.change(Self.note)
        it.leave()
        let again = page()
        await again.load()
        XCTAssertEqual(again.text, Self.note)
        XCTAssertEqual(calls.filter { $0.hasPrefix("PUT") }, [], "nothing to save")
    }

    /// Taken back while its save was on the way, and the page left: the server is told.
    func testWhatWasTakenBackDuringItsSaveIsTakenBackOnTheServerToo() async {
        slow = 0.3
        let it = page(save: 0)
        await it.load()
        it.change(Self.note + " My neighbour Karl signs too.")
        let asked = await eventually { self.server.hasSuffix("signs too.") }
        XCTAssertTrue(asked)
        it.change(Self.note)
        it.leave()
        let back = await eventually { self.server == Self.note }
        XCTAssertTrue(back)
        let again = page()
        await again.load()
        XCTAssertEqual(again.text, Self.note)
    }

    /// The save arrived, its answer didn't; then the words are taken back without a connection.
    func testWhatWasTakenBackAfterALostAnswerStaysAwayWhenThePageIsOpenedAgain() async {
        let it = page()
        await it.load()
        answerLost = true
        it.change(Self.note + " My neighbour Karl signs too.")
        await says(ErrandModel.unsaved, it)
        XCTAssertTrue(server.hasSuffix("signs too."))
        offline = true
        answerLost = false
        it.change(Self.note)
        await says(ErrandModel.unsaved, it)
        it.leave()
        await pause(0.3)
        offline = false
        let again = page()
        await again.load()
        XCTAssertEqual(again.text, Self.note)
        let back = await eventually { self.server == Self.note }
        XCTAssertTrue(back)
        XCTAssertNil(again.behind)
    }

    // MARK: Not saved

    func testWordsAfterAPauseAtASpaceAreKept() async {
        let it = page()
        await it.load()
        it.change(Self.note + "\nThe hall is ")
        await says(ErrandModel.saved, it)
        offline = true
        it.change(Self.note + "\nThe hall is on the ground floor and has one door.")
        await says(ErrandModel.unsaved, it)
        it.leave()
        await pause(0.3)
        offline = false
        let again = page()
        await again.load()
        XCTAssertTrue(again.text.hasSuffix("has one door."))
        await says(ErrandModel.saved, again)
        XCTAssertTrue(server.hasSuffix("has one door."))
        XCTAssertNil(again.behind)
        XCTAssertNil(app.errands.notes[7])
    }

    func testWordsAfterALostAnswerAreKept() async {
        let it = page()
        await it.load()
        answerLost = true
        it.change(Self.note + "\nThe hall is")
        await says(ErrandModel.unsaved, it)
        offline = true
        it.change(Self.note + "\nThe hall is on the ground floor.")
        await says(ErrandModel.unsaved, it)
        it.leave()
        await pause(0.3)
        offline = false
        answerLost = false
        let again = page()
        await again.load()
        XCTAssertTrue(again.text.hasSuffix("ground floor."))
    }

    /// The save arrived and its answer was lost: a look at the errand says so.
    func testASaveWhoseAnswerWasLostCountsOnceTheErrandIsRead() async {
        let it = page()
        await it.load()
        answerLost = true
        it.change(Self.note + " In Germany. ")
        await says(ErrandModel.unsaved, it)
        answerLost = false
        await pause(1.1)
        await it.look()
        XCTAssertEqual(it.savedLine, ErrandModel.saved)
        XCTAssertEqual(it.text, Self.note + " In Germany. ", "the sheet stays as it is")
        XCTAssertNil(app.errands.notes[7])
    }

    /// Another text on the server than any this phone knows: nobody knows which is the
    /// later. The server's stands on the sheet, the words beside it.
    func testANoteChangedInAnotherPlaceIsNotWrittenOver() async {
        let it = page()
        await it.load()
        offline = true
        it.change(Self.note + "\nThe hall has one door.")
        await says(ErrandModel.unsaved, it)
        it.leave()
        await pause(0.3)
        offline = false
        server = "Who pays for the windows?"
        let again = page()
        await again.load()
        await pause(0.3)
        XCTAssertEqual(again.text, "Who pays for the windows?")
        XCTAssertEqual(server, "Who pays for the windows?")
        XCTAssertEqual(again.behind?.sentence, "The note was changed in another place. What you wrote here isn't in it.")
        XCTAssertEqual(again.behind?.words, "What is the person liable for who signs for the hall?\nThe hall is lent by the town.\nThe hall has one door.")
        again.change("Who pays for the windows?\nThe hall has one door.")
        XCTAssertNotNil(again.behind, "they stay until the page is left")
        await again.send()
        XCTAssertEqual(sent, "Who pays for the windows?\nThe hall has one door.")
        XCTAssertNotNil(again.behind, "two of its lines are still not in it")
    }

    func testAnUnchangedSheetTakesWhatWasWrittenInAnotherPlace() async {
        let it = page()
        await it.load()
        server = "Who pays for the windows?"
        await pause(1.1)
        await it.look()
        XCTAssertEqual(it.text, "Who pays for the windows?")
        XCTAssertNil(it.behind)
        XCTAssertEqual(calls.filter { $0.hasPrefix("PUT") }, [])
    }

    /// The same errand open in two tabs: the page that is up counts.
    func testThePageThatIsUpSavesItsWordsNotTheOneBelow() async {
        let below = page(again: 0.2)
        await below.load()
        offline = true
        below.change("The first text.")
        await says(ErrandModel.unsaved, below)
        below.leave()
        let up = page(again: 0.2)
        await up.load() // no answer, and nothing is lost by it
        XCTAssertEqual(app.errands.notes[7]?.text, "The first text.")
        offline = false
        await up.load()
        XCTAssertEqual(up.text, "The first text.")
        await says(ErrandModel.saved, up)
        up.change("The second text.")
        await says(ErrandModel.saved, up)
        await pause(0.5)
        XCTAssertEqual(server, "The second text.")
        await below.look()
        XCTAssertEqual(below.text, "The second text.")
        XCTAssertNil(below.behind)
    }

    // MARK: Gone out

    func testWordsWrittenAfterASendWhoseAnswerWasLost() async {
        let it = page()
        await it.load()
        // The press arrives; from then on nothing does.
        lastContact = true
        await it.send()
        XCTAssertEqual(it.errand?.state, .note)
        XCTAssertEqual(it.press.problem, ErrandText.noAnswer)
        it.change(Self.note + " It has one door.")
        offline = false
        let on = await eventually { it.errand?.state == .away }
        XCTAssertTrue(on)
        XCTAssertEqual(it.behind?.sentence, "The note had already gone out. What you wrote after that isn't in it.")
        XCTAssertEqual(it.behind?.words, "The hall is lent by the town. It has one door.")
        XCTAssertNil(it.press.problem)
        XCTAssertEqual(sent, Self.note)
        await it.load()
        XCTAssertNotNil(it.behind, "until the page is left")
        XCTAssertNil(app.errands.notes[7])
    }

    /// Nothing was written after the press: nothing is said.
    func testASendWhoseAnswerWasLostSaysNothingOfWords() async {
        let it = page(save: 60)
        await it.load()
        it.change(Self.note + " In Germany. ")
        answerLost = true
        await it.send()
        XCTAssertEqual(it.errand?.state, .away)
        XCTAssertNil(it.press.problem)
        XCTAssertNil(it.behind)
        XCTAssertEqual(sent, Self.note + " In Germany.")
    }

    /// The server leaves out a sign that this phone keeps: the line went out all the same.
    func testSentBeforeItWasSavedWithASignTheServerLeavesOut() async {
        for text in Self.signed {
            (server, state, sent) = (Self.note, "note", "")
            let it = page(save: 60)
            await it.load()
            it.change(text)
            await it.send()
            XCTAssertEqual(it.errand?.state, .away)
            XCTAssertNotEqual(sent, text)
            XCTAssertNil(it.behind)
            it.leave()
        }
    }

    func testTheSameWhenTheAnswerToSendItWasLost() async {
        for text in Self.signed {
            (server, state, sent, answerLost) = (Self.note, "note", "", true)
            let it = page(save: 60)
            await it.load()
            it.change(text)
            await it.send()
            XCTAssertEqual(it.errand?.state, .away)
            XCTAssertNil(it.behind)
            it.leave()
        }
    }

    /// What was written after that press, and nothing else, stands beside the note.
    func testOnlyTheLaterWordsAreNamedBesideASignTheServerLeavesOut() async {
        let it = page(save: 60)
        await it.load()
        it.change(Self.signed[0])
        lastContact = true
        await it.send()
        it.change(Self.signed[0] + "\nIt has one door.")
        offline = false
        await it.load()
        XCTAssertEqual(it.errand?.state, .away)
        XCTAssertEqual(it.behind?.sentence, "The note had already gone out. What you wrote after that isn't in it.")
        XCTAssertEqual(it.behind?.words, "It has one door.")
    }

    /// The same with a save: nothing was changed in another place.
    func testASaveWhoseAnswerWasLostWithASignTheServerLeavesOut() async {
        for text in Self.signed {
            (server, state, sent, answerLost) = (Self.note, "note", "", true)
            let it = page()
            await it.load()
            it.change(text)
            await says(ErrandModel.unsaved, it)
            answerLost = false
            await it.load()
            XCTAssertNil(it.behind)
            XCTAssertEqual(it.text, text, "the sheet stays as it is")
            XCTAssertEqual(it.savedLine, ErrandModel.saved)
            it.leave()
        }
    }

    /// A sign alone that was added in another place counts as a change there.
    func testASignAddedInAnotherPlaceIsNotWrittenOver() async {
        let it = page()
        await it.load()
        offline = true
        it.change(Self.note + " Mine.")
        await says(ErrandModel.unsaved, it)
        server = Self.note + " \u{1F642}"
        offline = false
        await it.load()
        XCTAssertEqual(it.text, Self.note + " \u{1F642}")
        XCTAssertEqual(it.behind?.sentence, "The note was changed in another place. What you wrote here isn't in it.")

        // The same errand open in another tab: its sheet takes the sign too.
        let below = page()
        await below.load()
        server = Self.note + " \u{1F642}\u{1F642}"
        let above = page()
        await above.load()
        await below.load()
        XCTAssertEqual(below.text, Self.note + " \u{1F642}\u{1F642}")
    }

    func testSentFromAnotherDeviceWhileWordsWereNotSaved() async {
        let it = page()
        await it.load()
        offline = true
        it.change(Self.note + "\nThe hall has one door.")
        await says(ErrandModel.unsaved, it)
        it.leave()
        await pause(0.3)
        offline = false
        state = "away"
        sent = Self.note
        let again = page()
        await again.load()
        XCTAssertEqual(again.behind?.sentence, ErrandText.alreadyOut)
        XCTAssertEqual(again.behind?.words, "The hall has one door.")
        XCTAssertNil(app.errands.notes[7])
    }

    /// Changed and sent there, nothing unsaved here: there is nothing to say.
    func testSentFromAnotherDeviceWithAnotherText() async {
        let it = page()
        await it.load()
        state = "away"
        sent = "Who pays for the windows?"
        await pause(1.1)
        await it.look()
        XCTAssertEqual(it.errand?.state, .away)
        XCTAssertNil(it.behind)
    }

    func testDeletedInAnotherPlaceWhileWordsWereNotSaved() async {
        let it = page()
        await it.load()
        state = "gone"
        it.change(Self.note + "\nThe hall has one door.")
        let gone = await eventually { it.gone }
        XCTAssertTrue(gone)
        XCTAssertEqual(it.behind?.sentence, "What you wrote last was not saved.")
        XCTAssertTrue(it.behind?.words.hasSuffix("The hall has one door.") == true)
    }

    // MARK: The sheet

    private struct Host: View {
        let model: ErrandModel
        var body: some View {
            ScrollView {
                SheetText(text: model.text, label: "The note", identifier: "sheet", editable: true,
                          onChange: { model.change($0) }).padding()
            }
        }
    }

    /// A space before the cursor in the middle of the note; a look at another app and back.
    func testTheCursorStaysWhenTheAppComesBack() async throws {
        let it = page()
        await it.load()
        let window = UIWindow(frame: UIScreen.main.bounds)
        if let scene = UIApplication.shared.connectedScenes.first as? UIWindowScene { window.windowScene = scene }
        window.rootViewController = UIHostingController(rootView: Host(model: it))
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        await pause(0.5)
        func all(_ view: UIView) -> [UIView] { [view] + view.subviews.flatMap(all) }
        let sheet = try XCTUnwrap(all(window).compactMap { $0 as? UITextView }.first)
        sheet.becomeFirstResponder()
        let line = (sheet.text as NSString).range(of: "for the hall?")
        sheet.selectedRange = NSRange(location: NSMaxRange(line), length: 0)
        sheet.insertText(" It is ")
        await says(ErrandModel.saved, it)
        let before = sheet.selectedRange.location
        await pause(1.1)
        await it.look()
        await pause(0.3)
        XCTAssertEqual(sheet.selectedRange.location, before)
        sheet.insertText("in Weimar.")
        XCTAssertTrue(it.text.hasPrefix("What is the person liable for who signs for the hall? It is in Weimar."))
    }

    /// The errand's page as it opens with words that are not in the errand; drawn for the eye
    /// with `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set.
    func testThePageShowsTheWordsThatAreNotInTheErrand() async throws {
        let words = Self.note + "\nThe hall has one door, and it sticks when it rains."
        for (name, now, style) in [("away-dark", "away", UIUserInterfaceStyle.dark), ("away-light", "away", .light),
                                   ("note-light", "note", .light), ("gone-dark", "gone", .dark)] {
            app.errands.notes[7] = .init(known: [.init("An older note.")], text: words)
            state = now
            sent = now == "away" ? Self.note : ""
            app.router.setPath([.errand(id: 7)], for: .reflect)
            let window = UIWindow(frame: UIScreen.main.bounds)
            if let scene = UIApplication.shared.connectedScenes.first as? UIWindowScene { window.windowScene = scene }
            window.overrideUserInterfaceStyle = style
            window.rootViewController = UIHostingController(rootView: MainTabView().environment(app))
            window.makeKeyAndVisible()
            // Where the errand is not there, they stay: a link to it may be wrong for now only.
            let taken = await eventually { now == "gone" || self.app.errands.notes[7] == nil }
            XCTAssertTrue(taken, name)
            await pause(0.8)
            if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
                let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                    _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
                }
                try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("errand-behind-\(name).png"))
            }
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    // MARK: The same text

    /// The server's own examples (`test_errand_doors.py`), and the ends of lines. What it
    /// leaves out only in some places stays here, so that no change is passed over.
    func testTwoTextsAreTheSameHereAsOnTheServer() {
        for (text, seen) in [
            ("Germany\u{E004D}\u{E0041}", "Germany"),
            ("No\u{200B}bo\u{200E}dy \u{2062}is\u{2060} paid\u{FEFF}", "Nobody is paid"),
            ("lia\u{AD}bility", "liability"), ("x\u{FE01}y\u{E0101}z", "xyz"), ("a\0b\u{8}c", "abc"),
            ("می\u{200C}خواهم", "می\u{200C}خواهم"),
            ("👩\u{200D}👧 ❤\u{FE0F} 1\u{FE0F}\u{20E3}", "👩\u{200D}👧 ❤\u{FE0F} 1\u{FE0F}\u{20E3}"),
            ("Zwei Zeilen\n\n- mit Umlaut: ä, é, ň\tund Tab", "Zwei Zeilen\n\n- mit Umlaut: ä, é, ň\tund Tab"),
            ("  one \t\r\ntwo\u{A0}\rthree\u{2028}four\u{3000}five \n\n", "one\ntwo\nthree\nfour five"),
        ] {
            XCTAssertEqual(ErrandText.seen(text), seen)
            XCTAssertEqual(ErrandText.seen(seen), seen)
        }
        let kept = ErrandDesk.Version("One \nTwo", kept: "One\nTwo")
        XCTAssertTrue(kept.holds("One\nTwo  "))
        XCTAssertFalse(kept.holds("One\nTwo."))
    }

    func testAnAnswerIsCountedAsTheServerCountsIt() {
        XCTAssertEqual(ErrandText.answer(String(repeating: "x", count: 1001)).unicodeScalars.count, 1000)
        // One picture of five code points: 200 fit, and none is cut in two.
        let family = String(repeating: "👩\u{200D}👧\u{200D}👦", count: 201)
        XCTAssertEqual(ErrandText.answer(family).count, 200)
        XCTAssertEqual(ErrandText.answer("Only the four of us"), "Only the four of us")
    }
}
