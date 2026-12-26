import SwiftUI
import XCTest
@testable import Loore

/// A form that writes, and the server whose answers take their time (docs/DRAFTS.md).
@MainActor
class WritingFormTestCase: StubbedAppTestCase {
    typealias Row = DraftServer.Row
    var server: DraftServer!
    /// What the hosts were given: the page goes on, or it stays for what was written since.
    var goesOn: [NodeFormResult] = []
    var stays: [NodeFormResult] = []

    struct Place {
        let name: String, config: NodeFormConfig, start: String, send: String
    }

    static let newEntry = Place(name: "", config: WriteNewEntrySheet.config(craftMode: true), start: "", send: "POST /api/nodes/")
    static let reply = Place(name: "parent_id=7", config: NodeFormConfig(parentId: 7), start: "", send: "POST /api/nodes/")
    static let edit = Place(name: "node_id=9",
                            config: NodeFormConfig(edit: .init(nodeId: 9, initialContent: "An entry.", initialPrivacy: .public,
                                                               initialAIUsage: .chat)),
                            start: "An entry.", send: "PUT /api/nodes/9")
    let places = [newEntry, reply, edit]

    override func setUp() async throws {
        try await super.setUp()
        (goesOn, stays) = ([], [])
        let server = DraftServer()
        self.server = server
        StubURLProtocol.install { server.respond($0) }
        defaults.set("true", forKey: DefaultsKey.publicReplyAck)
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(false, forKey: DefaultsKey.autoGenerate)
        app.writings.again = 60
        try signIn()
    }

    func signIn(_ account: Int = 5) throws {
        server.account = account
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, """
        {"id":\(account),"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":true,
         "default_privacy_level":"public","default_ai_usage":"chat","timezone":"UTC"}
        """))
    }

    /// Long pauses: what a test sees saved was saved because of what it did, not because time passed.
    func form(_ place: Place, asksAgainAfter: TimeInterval = 60) -> NodeFormModel {
        let model = NodeFormModel(config: place.config, app: app, defaults: defaults, saveDelay: 60,
                                  firstRetry: asksAgainAfter, lookInterval: 0.02)
        model.onSuccess = { [unowned self] in goesOn.append($0) }
        model.onSavedMeanwhile = { [unowned self] in stays.append($0) }
        return model
    }

    func open(_ place: Place, asksAgainAfter: TimeInterval = 60) async -> NodeFormModel {
        let model = form(place, asksAgainAfter: asksAgainAfter)
        await model.start()
        return model
    }

    /// Two forms at one place with a text each: in the second something was typed before the server had
    /// answered it. Opened without that, it would go on with the first one's text.
    func openTwo(_ place: Place) async -> (NodeFormModel, NodeFormModel) {
        let first = await open(place)
        write("The first form's.", in: first)
        await first.writing.suspend()
        let question = "GET /api/drafts/"
        let asked = calls.filter { $0 == question }.count
        server.delay(question, 0.2)
        let second = form(place)
        let opening = Task { await second.start() }
        await eventually("the second has asked") { calls.filter { $0 == question }.count > asked }
        write("The second form's.", in: second)
        await opening.value
        server.delay(question, 0)
        XCTAssertFalse(first.writing === second.writing)
        XCTAssertEqual([first.content, second.content], ["The first form's.", "The second form's."])
        return (first, second)
    }

    func close(_ model: NodeFormModel) async {
        model.closed()
        await arrived(model)
    }

    func arrived(_ model: NodeFormModel) async { await app.writings.arrived(at: model.writing.place) }

    /// `@nonobjc`, as `send` below: Objective-C sees a test case's methods, and there an asynchronous one can't take a
    /// closure that doesn't escape. Only a build says so, no type check.
    @nonobjc func eventually(_ what: String, _ condition: () -> Bool) async {
        for _ in 0..<200 where !condition() { try? await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    /// Send, and what happens before its answer is there.
    @nonobjc func send(_ model: NodeFormModel, _ place: Place, meanwhile: () async -> Void = {}) async {
        server.delay(place.send, 0.4)
        let before = calls.filter { $0 == place.send }.count
        let sending = Task { await model.submit() }
        await eventually("sent") { calls.filter { $0 == place.send }.count > before }
        await meanwhile()
        await sending.value
        await arrived(model)
        server.delay(place.send, 0)
    }

    func bodies(_ call: String) -> [[String: Any]] {
        StubURLProtocol.requests.filter { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" == call }
            .compactMap { $0.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } }
    }

    func sentTexts(_ place: Place) -> [String] { bodies(place.send).compactMap { $0["content"] as? String } }

    func shown(_ model: NodeFormModel) -> String { "\(model.privacy.rawString) \(model.aiUsage.rawString)" }
}

/// The answer to Send is for what was sent. What was written since stays, in the form and as a draft (#1014).
final class ChangedAfterSendTests: WritingFormTestCase {
    /// The answer comes while the person types on: above the keyboard they see what became of what they sent.
    func testWhatWasSentIsSaidAboveTheKeyboard() async {
        func rowAboveTheKeyboard(_ model: NodeFormModel) -> CGFloat {
            let host = PinnedFormActions()
            host.pin(PinnedFormRow(owner: ObjectIdentifier(model), model: model, slot: DictationSlot(), idSuffix: "new",
                                   send: {}, upload: {}))
            let bar = PinnedFormActionsBar(host: host, horizontalPadding: 24, background: .black).environment(app)
            return UIHostingController(rootView: bar).sizeThatFits(in: CGSize(width: 390, height: 2000)).height
        }
        for place in places {
            let model = await open(place)
            write("First.", in: model)
            let before = rowAboveTheKeyboard(model)
            await send(model, place) { write("First. And more.", in: model) }
            XCTAssertNotNil(model.savedMeanwhile, place.name)
            XCTAssertGreaterThan(rowAboveTheKeyboard(model), before + 15, place.name)
        }
    }

    func testMoreIsTypedInTheSameFormItStaysToBeSentOnItsOwn() async {
        for place in places {
            (goesOn, stays) = ([], [])
            let model = await open(place)
            write("First.", in: model)
            await model.writing.suspend()
            await send(model, place) { write("First. And more.", in: model) }
            XCTAssertEqual(model.content, "First. And more.", place.name)
            XCTAssertFalse(model.isGone)
            XCTAssertFalse(model.loading)
            XCTAssertNotNil(model.savedMeanwhile, place.name)
            XCTAssertEqual([goesOn.count, stays.count], [0, 1], "the page stays where it is")
            await eventually("only what was typed since is a draft") { server.texts(place.name) == ["First. And more."] }
            await eventually("the key goes with what was sent") {
                SendKeys.copy(parentId: place.config.parentId, defaults: defaults) == nil
            }

            await send(model, place)
            XCTAssertEqual(sentTexts(place).suffix(2), ["First.", "First. And more."])
            XCTAssertTrue(model.isGone)
            XCTAssertNil(model.savedMeanwhile)
            XCTAssertEqual([goesOn.count, stays.count], [1, 1], place.name)
            XCTAssertEqual(server.texts(place.name), [], place.name)
            let sent = bodies(place.send).suffix(2)
            if place.config.isEdit {
                XCTAssertEqual(sent.map { $0["base_content"] as? String }, ["An entry.", "First."])
            } else {
                XCTAssertEqual(Set(sent.map { $0["send_key"] as? String }).count, 2, "an entry of its own")
            }
            await close(model)
        }
    }

    /// The first form is closed by then. The answer finds the one that was opened after it.
    func testClosedOpenedAgainAndChangedItStays() async {
        for place in places {
            (goesOn, stays) = ([], [])
            let first = await open(place)
            write("First.", in: first)
            var second: NodeFormModel!
            await send(first, place) {
                first.closed()
                second = await open(place)
                XCTAssertEqual(second.content, "First.")
                write("First. And more.", in: second)
            }
            XCTAssertEqual(second.content, "First. And more.", place.name)
            XCTAssertNotNil(second.savedMeanwhile, place.name)
            XCTAssertEqual([goesOn.count, stays.count], [0, 1], place.name)
            await eventually("a draft") { server.texts(place.name) == ["First. And more."] }
            await close(second)
        }
    }

    func testClosedAndOpenedAgainUnchangedOrEmptiedThePageGoesOn() async {
        for place in places {
            for text in ["First.", ""] {
                (goesOn, stays) = ([], [])
                let first = await open(place)
                write("First.", in: first)
                var second: NodeFormModel!
                await send(first, place) {
                    first.closed()
                    second = await open(place)
                    write(text, in: second)
                }
                XCTAssertEqual([goesOn.count, stays.count], [1, 0], "\(place.name) \(text)")
                XCTAssertEqual(second.content, place.config.isEdit ? "First." : "", "it lets go of it, for an edit it is the entry's text")
                XCTAssertNil(second.savedMeanwhile)
                XCTAssertEqual(server.texts(place.name), [], "\(place.name) \(text)")
                await close(second)
                XCTAssertEqual(server.texts(place.name), [], "\(place.name) \(text)")
                server.set(["content": "An entry."], of: 9)
            }
        }
    }

    func testChangedAndClosedBeforeTheAnswerItIsThereAtTheNextOpening() async {
        for place in places {
            (goesOn, stays) = ([], [])
            let first = await open(place)
            write("First.", in: first)
            await send(first, place) {
                write("First. And more.", in: first)
                first.closed()
            }
            XCTAssertEqual([goesOn.count, stays.count], [1, 0], "nothing is open there any more")
            await eventually("a draft") { server.texts(place.name) == ["First. And more."] }
            if place.config.isEdit { server.set(["content": "First."], of: 9) }
            let next = await open(place)
            XCTAssertEqual(next.content, "First. And more.", place.name)
            await close(next)
        }
    }

    func testRefusedNothingIsSaidToBeSavedAndTheChangedTextStays() async {
        for place in places {
            server.answer(place.send, 500)
            let model = await open(place)
            write("First.", in: model)
            await send(model, place) { write("First. And more.", in: model) }
            XCTAssertNotNil(model.error)
            XCTAssertNil(model.savedMeanwhile)
            XCTAssertEqual(model.content, "First. And more.")
            XCTAssertFalse(calls.contains("DELETE /api/drafts/"))
            await close(model)
            XCTAssertEqual(server.texts(place.name), ["First. And more."])
            server.answersAgain(place.send)
        }
    }

    func testDiscardDraftThenTakesOnlyTheChangedText() async {
        for place in places {
            let model = await open(place)
            write("First.", in: model)
            await send(model, place) { write("First. And more.", in: model) }
            await eventually("a draft") { server.texts(place.name) == ["First. And more."] }
            model.discardDraft()
            await arrived(model)
            XCTAssertEqual(model.content, place.config.isEdit ? "First." : "", "what was sent is the entry's text now")
            XCTAssertNil(model.savedMeanwhile)
            XCTAssertEqual(server.texts(place.name), [])
            await close(model)
        }
    }

    /// The same words under another setting are another entry; a space is not, nor a choice taken back.
    func testWhatIsAnotherText() async {
        let changes: [(String, (NodeFormModel) -> Void, Bool)] = [
            ("a setting", { $0.chooseAIUsage(.off) }, true),
            ("a space", { [unowned self] in write("First. ", in: $0) }, false),
            ("a setting taken back", { $0.chooseAIUsage(.off); $0.chooseAIUsage(.chat) }, false),
        ]
        for (what, change, isAnother) in changes {
            (goesOn, stays) = ([], [])
            let model = await open(Self.newEntry)
            write("First.", in: model)
            await send(model, Self.newEntry) { change(model) }
            XCTAssertEqual([goesOn.count, stays.count], isAnother ? [0, 1] : [1, 0], what)
            if isAnother {
                XCTAssertEqual(shown(model), "public none")
                await eventually("a draft") { server[""] == Row(content: "First.", aiUsage: "none") }
                model.discardDraft()
            }
            await close(model)
            XCTAssertEqual(server.texts(""), [], what)
        }
    }

    /// Its next Save asks nothing about the replies again: the settings are the entry's by now.
    func testAnEditThatStaysGoesOnFromTheSettingsJustSaved() async {
        var config = Self.edit.config
        config.edit?.hasChildren = true
        let place = Place(name: "node_id=9", config: config, start: "An entry.", send: "PUT /api/nodes/9")
        let model = await open(place)
        write("First.", in: model)
        model.choosePrivacy(.private)
        await model.submit()
        XCTAssertTrue(model.showScopeDialog)
        server.delay(place.send, 0.4)
        model.answerScope(true)
        await eventually("sent") { calls.contains(place.send) }
        write("First. And more.", in: model)
        await model.dialogSubmit?.value
        XCTAssertEqual(shown(model), "private chat")
        XCTAssertEqual(bodies(place.send).last?["apply_to_descendants"] as? Bool, true)

        await model.submit()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(bodies(place.send).last?["privacy_level"] as? String, "private")
        XCTAssertNil(bodies(place.send).last?["apply_to_descendants"])
        XCTAssertTrue(model.isGone)
    }

    /// The server doesn't store a change of the spaces around the text. The next Save names the text it
    /// has, else it would be refused as if the entry had been changed somewhere else.
    func testAnEditThatStaysGoesOnFromTheTextThatWasStored() async {
        let (other, model) = await openTwo(Self.edit)
        write("An entry. ", in: other)
        write("An entry. ", in: model)
        await send(model, Self.edit) { write("An entry. And more.", in: model) }
        XCTAssertEqual(sentTexts(Self.edit), ["An entry. "])
        XCTAssertEqual([goesOn.count, stays.count], [0, 1])
        XCTAssertEqual(other.content, "An entry.", "the other form let go of the same text")
        XCTAssertEqual(other.writing.base, "An entry.")
        await send(model, Self.edit)
        XCTAssertEqual(sentTexts(Self.edit).last, "An entry. And more.")
        XCTAssertEqual(bodies(Self.edit.send).map { $0["base_content"] as? String }, ["An entry.", "An entry."])
    }

    /// Sent from the form that was opened after it, before the first answer: each has its own entry.
    func testTheChangedTextIsSentBeforeTheFirstAnswer() async {
        let first = await open(Self.newEntry)
        write("First.", in: first)
        var second: NodeFormModel!
        await send(first, Self.newEntry) {
            first.closed()
            second = await open(Self.newEntry)
            write("First. And more.", in: second)
            await second.submit()
        }
        await arrived(second)
        XCTAssertEqual(sentTexts(Self.newEntry), ["First.", "First. And more."])
        XCTAssertTrue(second.isGone)
        XCTAssertEqual(server.texts(""), [])
        XCTAssertEqual(goesOn.count + stays.count, 2)
        await eventually("no key is left") { SendKeys.copy(parentId: nil, defaults: defaults) == nil }
    }

    /// The deletion of what was sent takes long: what was typed since is saved meanwhile, and stays.
    func testASlowDeletionLeavesWhatWasTypedSince() async {
        let model = await open(Self.newEntry)
        write("First.", in: model)
        await model.writing.suspend()
        server.delay("DELETE /api/drafts/", 0.5)
        await send(model, Self.newEntry) { write("First. And more.", in: model) }
        await model.writing.flush()
        XCTAssertEqual(server.texts(""), ["First. And more."])
        // The next form asks once the deletion was answered.
        server.delay("DELETE /api/drafts/", 0)
        await close(model)
        let next = await open(Self.newEntry)
        XCTAssertEqual(next.content, "First. And more.")
    }

    /// Another device's text lies under the one shown: neither Send nor "Discard draft" takes it.
    func testTheDraftUnderTheOneShownStays() async {
        for sends in [true, false] {
            server[""] = Row(content: "Written elsewhere.")
            server.put(Row(content: "Shown here."), at: "")
            let model = await open(Self.newEntry)
            XCTAssertEqual(model.content, "Shown here.")
            XCTAssertEqual(model.olderDraft?.content, "Written elsewhere.")
            XCTAssertFalse(model.canUseOlderDraft, "to copy from, or to discard")
            if sends { await model.submit() } else { model.discardDraft() }
            await arrived(model)
            XCTAssertEqual(server.texts(""), ["Written elsewhere."])
            await close(model)

            let next = await open(Self.newEntry)
            XCTAssertEqual(next.content, "Written elsewhere.")
            await close(next)
        }
        // "Discard" at the one on offer takes only that one.
        server.put(Row(content: "Shown here."), at: "")
        let model = await open(Self.newEntry)
        model.discardOlderDraft()
        await arrived(model)
        XCTAssertNil(model.olderDraft)
        XCTAssertEqual(server.texts(""), ["Shown here."])
        XCTAssertEqual(model.content, "Shown here.")
    }

    private var deletions: [[String: String]] {
        StubURLProtocol.requests.filter { $0.httpMethod == "DELETE" && $0.url?.path(percentEncoded: true) == "/api/drafts/" }
            .map { request in
                let items = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
                return Dictionary(items.map { ($0.name, $0.value ?? "") }) { first, _ in first }
            }
    }

    /// After a Send the deletion names the entry, and an earlier state of the text goes with it. After a
    /// discard its words may be nowhere else: the one that was copied stays.
    func testOnlyTheDeletionAfterASendTakesAnEarlierStateOfTheText() async {
        for place in [Self.newEntry, Self.reply] {
            for sends in [true, false] {
                server[place.name] = Row(content: "Written elsewhere.", aiUsage: "none")
                server.put(Row(content: "Shown here."), at: place.name)
                let model = await open(place)
                XCTAssertEqual(model.olderDraft?.content, "Written elsewhere.", place.name)
                XCTAssertEqual(model.olderDraftNote?.hasSuffix(" Copy what you need into the form. It was set to AI usage None."),
                               true, model.olderDraftNote ?? "")
                model.chooseAIUsage(.off)
                XCTAssertEqual(model.olderDraftNote?.hasSuffix(" Copy what you need into the form."), true, "the form shows it too")
                write("Written elsewhere. And here.", in: model)
                await model.writing.suspend()
                if sends { await model.submit() } else { model.discardDraft() }
                await arrived(model)
                XCTAssertEqual(server.texts(place.name), sends ? [] : ["Written elsewhere."], place.name)
                XCTAssertEqual(deletions.last?["entry_id"] != nil, sends, place.name)
                XCTAssertNotNil(deletions.last?["draft_id"], "for a server from before")
                await close(model)
            }
        }
        XCTAssertEqual(deletions.compactMap { $0["entry_id"] }, ["20", "21"])
    }

    /// Another edit on the entry's text of now is one of its own. One from before the entry changed goes
    /// with the Save (`StaleSaveTests`).
    func testASaveOfAnEditLeavesAnotherOneOnThePresentText() async {
        server["node_id=9"] = Row(content: "An entry, changed elsewhere.")
        server.put(Row(content: "An entry, changed here."), at: "node_id=9")
        let model = await open(Self.edit)
        XCTAssertEqual(model.content, "An entry, changed here.")
        XCTAssertEqual(model.olderDraft?.content, "An entry, changed elsewhere.")
        await model.submit()
        await arrived(model)
        XCTAssertTrue(model.isGone)
        XCTAssertEqual(server.texts("node_id=9"), ["An entry, changed elsewhere."])
        XCTAssertFalse(deletions.contains { $0["entry_id"] != nil })
    }

    // MARK: A recording's text

    private let saveAsNode = "POST /api/drafts/streaming/s1/save-as-node"

    private func dictated(_ words: String) async -> NodeFormModel {
        server.answer(saveAsNode, 201, #"{"id":20}"#)
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        let model = await open(Self.newEntry)
        model.dictationStarted()
        model.dictationSession("s1")
        model.dictationFinished(sessionId: "s1", transcript: words)
        return model
    }

    /// The sound belongs to the entry that was made of it.
    func testMoreIsTypedAfterADictatedTextWasSentItIsATypedText() async {
        let place = Place(name: "", config: Self.newEntry.config, start: "", send: saveAsNode)
        let model = await dictated("Said aloud.")
        await send(model, place) { write("Said aloud. And typed.", in: model) }
        XCTAssertNil(model.streamingSessionId)
        XCTAssertNil(model.recordingNote)
        XCTAssertNotNil(model.savedMeanwhile)
        await eventually("a draft") { server.texts("") == ["Said aloud. And typed."] }
        XCTAssertNil(bodies("POST /api/drafts/").last?["session_id"])
        await model.submit()
        XCTAssertEqual(sentTexts(Self.newEntry), ["Said aloud. And typed."])
        XCTAssertEqual(calls.filter { $0 == saveAsNode }.count, 1)
        XCTAssertEqual(bodies(saveAsNode).last?["form_key"] as? String, model.writing.key)
        XCTAssertNotNil(bodies(saveAsNode).last?["revision"] as? Int)
    }

    /// A dictation begun in the form that was opened after Send: the answer leaves it alone.
    func testADictationBegunMeanwhileGoesOn() async {
        let first = await open(Self.newEntry)
        write("First.", in: first)
        var second: NodeFormModel!
        await send(first, Self.newEntry) {
            first.closed()
            second = await open(Self.newEntry)
            second.dictationStarted()
            second.dictationSession("s1")
            second.dictationTranscript("Said")
        }
        XCTAssertTrue(second.isRecording)
        XCTAssertNotNil(second.savedMeanwhile)
        XCTAssertEqual([goesOn.count, stays.count], [0, 1])
        second.dictationFinished(sessionId: "s1", transcript: "Said aloud.")
        XCTAssertEqual(second.content, "First.\n\nSaid aloud.")
        XCTAssertEqual(second.streamingSessionId, "s1")
        await close(second)
        XCTAssertEqual(server.texts(""), ["First.\n\nSaid aloud."])
    }

    // MARK: An audio file

    private func file() throws -> URL {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("sent-\(UUID().uuidString).m4a")
        try Data(repeating: 1, count: 2_048).write(to: file)
        addTeardownBlock { try? FileManager.default.removeItem(at: file) }
        return file
    }

    /// The text beside a file isn't in it. "Remove" brings it back, and it stays a draft when the file is sent.
    func testATextBesideAFileStays() async throws {
        server.answer("GET /api/nodes/20/transcription-status", 200, #"{"status":"completed","progress":100,"node_id":20}"#)
        let model = await open(Self.newEntry)
        write("Typed.", in: model)
        await model.writing.suspend()
        model.pickFile(try file())
        XCTAssertEqual(model.content, "")
        model.pickFile(try file())
        model.uploadedFile = nil
        XCTAssertEqual(model.content, "Typed.", "also when another file was chosen in between")
        model.pickFile(try file())
        await model.submit()
        XCTAssertNil(model.error)
        XCTAssertEqual(goesOn.count, 1)
        await arrived(model)
        XCTAssertEqual(server.texts(""), ["Typed."])
        XCTAssertFalse(calls.contains("DELETE /api/drafts/"))
        await close(model)
        let next = await open(Self.newEntry)
        XCTAssertEqual(next.content, "Typed.")
    }

    /// Chosen in the form opened after Send: that one stays with it.
    func testAFileChosenMeanwhileStays() async throws {
        let sound = try file()
        let first = await open(Self.newEntry)
        write("First.", in: first)
        var second: NodeFormModel!
        await send(first, Self.newEntry) {
            first.closed()
            second = await open(Self.newEntry)
            second.pickFile(sound)
        }
        XCTAssertNotNil(second.uploadedFile)
        XCTAssertEqual([goesOn.count, stays.count], [0, 1])
        second.uploadedFile = nil
        XCTAssertEqual(second.content, "", "the text was sent")
        XCTAssertEqual(server.texts(""), [])
    }

    // MARK: Two forms on the screen

    /// Text mode stays open behind "Write New Entry". They have one text, and what is chosen for it in
    /// one is sent by the other.
    func testTwoFormsOfOnePlaceHaveOneText() async {
        var textMode = NodeFormConfig(parentId: nil)
        textMode.submitOverride = { [app = app!, defaults = defaults!] in
            try await TextModeView.submit($0, app: app, defaults: defaults)
        }
        let behind = await open(Place(name: "", config: textMode, start: "", send: ""))
        write("One text.", in: behind)
        let inFront = await open(Self.newEntry)
        XCTAssertEqual(inFront.content, "One text.")
        inFront.chooseAIUsage(.off)
        write("One text, changed.", in: inFront)
        XCTAssertEqual(behind.content, "One text, changed.")
        XCTAssertEqual(shown(behind), "public none")
        await close(inFront)
        await behind.submit()
        XCTAssertFalse(calls.contains("POST /api/textmode/start"))
        let sent = bodies("POST /api/nodes/").last
        XCTAssertEqual(sent?["content"] as? String, "One text, changed.")
        XCTAssertEqual(sent?["ai_usage"] as? String, "none")
        await arrived(behind)
        XCTAssertEqual(server.texts(""), [])
    }

    private func reply(_ privacy: PrivacyLevel, _ aiUsage: AIUsage) -> Place {
        Place(name: "parent_id=7", config: NodeFormConfig(parentId: 7, parentPrivacy: privacy, parentAIUsage: aiUsage, parentOwned: true),
              start: "", send: "POST /api/nodes/")
    }

    /// Two pages of one entry of the person's own, and the entry is made public on one of them: the
    /// other's form goes by it too, and asks before it sends a public reply.
    func testBothFormsKnowThatTheEntryAboveIsPublicNow() async {
        server.set(["privacy_level": "private", "ai_usage": "none"], of: 7)
        defaults.removeObject(forKey: DefaultsKey.publicReplyAck)
        let first = await open(reply(.private, .off))
        write("Written under a private entry.", in: first)
        XCTAssertEqual(shown(first), "private none")
        let second = await open(reply(.private, .off))
        server.set(["privacy_level": "public", "ai_usage": "chat"], of: 7)
        second.parentPrivacyChanged(.public)
        await second.parentAIUsageChanged(.chat)
        for form in [first, second] {
            XCTAssertEqual(shown(form), "public chat")
            XCTAssertTrue(form.asksPublicReply)
            XCTAssertFalse(form.lockPrivacy)
        }
        await first.submit()
        XCTAssertEqual(first.dialog, .publicReply)
        XCTAssertFalse(calls.contains("POST /api/nodes/"))
        first.choosePrivacy(.private)
        XCTAssertFalse(second.asksPublicReply)
    }

    /// A page can show an older state of the entry. What the server has said counts for the text, also
    /// when the form that asked is closed; and the page's copy doesn't, if the server gives no answer.
    func testAFormWithAnOlderCopyOfTheEntryLeavesTheTextUnderTheSettingsItHas() async {
        for (place, entry) in [(reply(.public, .chat), 7), (Self.edit, 9)] {
            for isClosed in [false, true] {
                let what = "\(place.name) \(isClosed ? "closed" : "open")"
                server.answersAgain("GET /api/nodes/\(entry)")
                server.set(["privacy_level": "private", "ai_usage": "none"], of: entry)
                let first = await open(place)
                write("Written.", in: first)
                XCTAssertEqual(shown(first), "private none", "as the server has it: \(what)")
                if isClosed {
                    server.isOffline = true
                    await close(first)
                    server.isOffline = false
                }
                server.answer("GET /api/nodes/\(entry)", 503)
                let second = await open(place)
                XCTAssertEqual(second.content, "Written.", what)
                XCTAssertEqual(shown(second), "private none", what)
                XCTAssertEqual(shown(first), "private none", what)
                if place.config.isEdit { XCTAssertEqual(second.openedPrivacy, .private, "no question about the replies: \(what)") }

                // The server's next answer does.
                server.answersAgain("GET /api/nodes/\(entry)")
                server.set(["privacy_level": "circles", "ai_usage": "chat"], of: entry)
                let third = await open(place)
                XCTAssertEqual(shown(third), "circles chat", what)
                XCTAssertEqual(shown(second), "circles chat", what)
                third.discardDraft()
                for form in [first, second, third] { await close(form) }
            }
        }
    }

    /// Both pages were loaded before the connection went, and say different things of the entry.
    func testOfTwoPagesCopiesTheStricterOneCounts() async {
        server.isOffline = true
        for (one, other) in [(reply(.public, .chat), reply(.private, .off)), (reply(.private, .off), reply(.public, .chat)),
                             (reply(.private, .chat), reply(.public, .off))] {
            let first = await open(one)
            write("Written.", in: first)
            let second = await open(other)
            XCTAssertEqual(second.content, "Written.")
            XCTAssertEqual([shown(first), shown(second)], ["private none", "private none"])
            second.discardDraft()
            for form in [first, second] { await close(form) }
        }
        server.isOffline = false
    }

    func testAnOlderAnswerChangesNothing() {
        let (open, strict) = (ChosenSettings(privacy: .public, aiUsage: .train), ChosenSettings(privacy: .private, aiUsage: .off))
        let (early, late) = (Writing.moment(), Writing.moment())
        var settings = PlaceSettings()
        settings.take(open, from: .account)
        XCTAssertEqual(settings.all, open)
        XCTAssertEqual(settings.ofEntry, ChosenSettings(), "nothing is known of the entry yet")
        settings.take(strict, isOwn: true, from: .page)
        XCTAssertEqual(settings.ofEntry, strict)
        settings.take(ChosenSettings(privacy: .public), from: .known(late))
        settings.take(ChosenSettings(privacy: .private, aiUsage: .chat), isOwn: false, from: .known(early))
        XCTAssertEqual(settings.all, ChosenSettings(privacy: .public, aiUsage: .chat), "asked before the level was changed")
        XCTAssertFalse(settings.isUnderOwn)
        settings.take(strict, isOwn: true, from: .page)
        XCTAssertEqual(settings.all, ChosenSettings(privacy: .public, aiUsage: .chat))
        XCTAssertFalse(settings.isUnderOwn)

        // A form that goes on with a text from the phone brings what it knows.
        var kept = PlaceSettings()
        kept.take(settings)
        XCTAssertEqual(kept.all, settings.all)
        var other = PlaceSettings()
        other.take(open, isOwn: true, from: .page)
        kept.take(other)
        XCTAssertEqual(kept.all, settings.all)
        XCTAssertFalse(kept.isUnderOwn)
    }

    /// When the same text is sent from one of two forms the other lets go of it, and of the key it was
    /// once pressed with: the same words written there again are a new entry.
    func testTheSameTextInAnotherFormGoesWithItsKey() async {
        let (other, model) = await openTwo(Self.newEntry)
        write("The same.", in: other)
        write("The same.", in: model)
        other.writing.sendKey = "pressed there before"
        model.writing.sendKey = "pressed here"
        await send(model, Self.newEntry) {
            _ = SendKeys.key(parentId: nil, own: "pressed there before", defaults: defaults)
        }
        XCTAssertNil(other.writing.text)
        XCTAssertNil(other.writing.sendKey)
        XCTAssertNil(SendKeys.copy(parentId: nil, defaults: defaults))
    }

    /// The same text sent from both, one shortly after the other: the phone's copy of the key goes with the
    /// last answer that needs it, though the automatic replies are still being asked for.
    func testTwoFormsSendTheSameTextAndNoKeyIsLeft() async {
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        for entry in 20...25 {
            server.answer("POST /api/nodes/\(entry)/llm", 202, #"{"node_id":\#(entry + 100),"status":"pending"}"#)
            server.delay("POST /api/nodes/\(entry)/llm", 2)
        }
        let cases: [(what: String, first: TimeInterval, second: TimeInterval, own: String?, isOne: Bool)] = [
            ("two forms with one text", 0.3, 0.6, nil, true),
            ("the first answer comes first, one key", 0.3, 0.6, nil, false),
            ("the second answer comes first, a key for each", 0.8, 0.1, "pressed there before", false),
        ]
        for (what, slow, quick, own, isOne) in cases {
            let before = calls.filter { $0 == Self.newEntry.send }.count
            let (first, second) = await isOne ? (open(Self.newEntry), open(Self.newEntry)) : openTwo(Self.newEntry)
            for model in [first, second] {
                write("The same.", in: model)
                model.choosePrivacy(.private)
            }
            XCTAssertEqual(first.writing === second.writing, isOne, what)
            if let own { second.writing.sendKey = own }
            server.delay(Self.newEntry.send, slow)
            let one = Task { await first.submit() }
            await eventually("the first is sent") { calls.filter { $0 == Self.newEntry.send }.count == before + 1 }
            server.delay(Self.newEntry.send, quick)
            let two = Task { await second.submit() }
            await eventually("the second is sent") { calls.filter { $0 == Self.newEntry.send }.count == before + 2 }
            await eventually("no key is left: \(what)") { SendKeys.copy(parentId: nil, defaults: defaults) == nil }
            XCTAssertTrue(first.loading && second.loading, "the replies are still being asked for: \(what)")
            await one.value
            await two.value
            XCTAssertNil(SendKeys.copy(parentId: nil, defaults: defaults), what)
            await close(first)
            await close(second)
        }
    }
}

/// The question for the place's draft gets no answer, or a late one (#1024).
final class DraftNotLoadedTests: WritingFormTestCase {
    func testWithoutAnAnswerItSaysSoAsksAgainAndShowsTheDraft() async {
        for place in places {
            server[place.name] = Row(content: "Yesterday.")
            server.answer("GET /api/drafts/", 503)
            let model = await open(place, asksAgainAfter: 0.05)
            XCTAssertTrue(model.draftNotChecked, place.name)
            XCTAssertEqual(model.content, place.start)
            XCTAssertTrue(model.ready, "it can be written in")
            server.answersAgain("GET /api/drafts/")
            await eventually("asked again") { !model.draftNotChecked }
            XCTAssertEqual(model.content, "Yesterday.", place.name)
            XCTAssertNil(model.olderDraft)
            await close(model)
        }
    }

    func testWhatIsTypedMeanwhileIsADraftOfItsOwn() async {
        for place in places {
            server[place.name] = Row(content: "Yesterday.")
            server.answer("GET /api/drafts/", 503)
            let model = await open(place, asksAgainAfter: 0.05)
            write("Today.", in: model)
            await model.writing.suspend()
            server.answersAgain("GET /api/drafts/")
            await eventually("asked again") { !model.draftNotChecked }
            XCTAssertEqual(model.content, "Today.")
            XCTAssertEqual(model.olderDraft?.content, "Yesterday.", place.name)
            XCTAssertEqual(server.texts(place.name), ["Today.", "Yesterday."])
            await close(model)
        }
    }

    /// Something was begun before the draft is in: it is offered below, and never comes into the box.
    func testADraftThatComesLateIsOffered() async throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("late-\(UUID().uuidString).m4a")
        try Data(repeating: 1, count: 2_048).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        let begun: [(String, (NodeFormModel) -> Void)] = [
            ("typed", { [unowned self] in write("Today.", in: $0) }),
            ("Record", { $0.dictationStarted() }),
            ("a file", { $0.pickFile(file) }),
        ]
        for (what, begin) in begun {
            server[""] = Row(content: "Yesterday.")
            server.delay("GET /api/drafts/", 0.3)
            let model = form(Self.newEntry)
            let opening = Task { await model.start() }
            let asked = calls.filter { $0 == "GET /api/drafts/" }.count
            await eventually("asked") { calls.filter { $0 == "GET /api/drafts/" }.count > asked }
            begin(model)
            await opening.value
            XCTAssertEqual(model.olderDraft?.content, "Yesterday.", what)
            XCTAssertNotEqual(model.content, "Yesterday.", what)
            server.delay("GET /api/drafts/", 0)
            if what == "Record" { model.dictationFinished(sessionId: "s1", transcript: "Today.") }
            model.uploadedFile = nil
            if what == "a file" { write("Today.", in: model) }
            XCTAssertEqual(model.content, "Today.", what)
            await close(model)
            XCTAssertEqual(server.texts(""), ["Today.", "Yesterday."], what)
        }
    }

    func testSendPressedBeforeTheDraftIsInDoesNotDeleteIt() async {
        server[""] = Row(content: "Yesterday.")
        server.delay("GET /api/drafts/", 0.2)
        let model = form(Self.newEntry)
        let opening = Task { await model.start() }
        await eventually("asked") { calls.contains("GET /api/drafts/") }
        write("Today.", in: model)
        await send(model, Self.newEntry) { await opening.value }
        XCTAssertEqual(sentTexts(Self.newEntry), ["Today."])
        XCTAssertEqual(goesOn.count, 1)
        XCTAssertEqual(server.texts(""), ["Yesterday."])
    }

    func testARefusalIsNoReasonToAskAgainAndAClosedFormStopsAsking() async {
        server.answer("GET /api/drafts/", 403)
        let refused = await open(Self.newEntry, asksAgainAfter: 0.05)
        XCTAssertFalse(refused.draftNotChecked)
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(calls, ["GET /api/drafts/"])

        server.answer("GET /api/drafts/", 503)
        let model = await open(Self.reply, asksAgainAfter: 0.05)
        await close(model)
        try? await Task.sleep(nanoseconds: 100_000_000)
        let asked = calls.count
        try? await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(calls.count, asked)
    }

    func testItAsksAtOnceWhenTheConnectionIsBack() async {
        server.answer("GET /api/drafts/", 503)
        let model = await open(Self.newEntry)
        server.answersAgain("GET /api/drafts/")
        // Its wait has to have begun.
        try? await Task.sleep(nanoseconds: 100_000_000)
        NotificationCenter.default.post(name: NetworkStatus.cameBack, object: nil)
        await eventually("asked again") { !model.draftNotChecked }
    }

    /// The question that was on its way then still fails. The next one follows at once, not after the pause.
    func testItAsksAtOnceWhenTheConnectionCameBackWhileItAsked() async {
        server[""] = Row(content: "Yesterday.")
        server.answer("GET /api/drafts/", 503)
        server.delay("GET /api/drafts/", 0.2)
        let model = form(Self.newEntry)
        let opening = Task { await model.start() }
        for asked in 1...2 {
            await eventually("asked \(asked)") { calls.filter { $0 == "GET /api/drafts/" }.count == asked }
            if asked == 2 { server.answersAgain("GET /api/drafts/") }
            NotificationCenter.default.post(name: NetworkStatus.cameBack, object: nil)
        }
        await eventually("asked again") { model.content == "Yesterday." }
        await opening.value
        XCTAssertFalse(model.draftNotChecked)
        await close(model)
    }

    /// The last letters of a closed form are there before the next form asks.
    func testTheNextFormWaitsForTheLastSaveOfTheOneBefore() async {
        for place in places {
            let first = await open(place)
            server.delay("POST /api/drafts/", 0.3)
            write("The last letter", in: first)
            await first.writing.suspend()
            write("The last letters.", in: first)
            first.closed()
            let next = await open(place)
            XCTAssertEqual(next.content, "The last letters.", place.name)
            let drafts = calls.filter { $0.hasSuffix("/api/drafts/") }
            XCTAssertEqual(drafts.last, "GET /api/drafts/", place.name)
            await close(next)
            XCTAssertEqual(server.texts(place.name), ["The last letters."], "one draft")
        }
    }

    /// One draft for a place, and the next save goes into it: both texts are in the box.
    func testOnAServerFromBeforeATextTypedMeanwhileComesAfterTheDraft() async {
        server.isFromBefore = true
        server[""] = Row(content: "Yesterday.", aiUsage: "none")
        server.delay("GET /api/drafts/", 0.2)
        let model = form(Self.newEntry)
        let opening = Task { await model.start() }
        await eventually("asked") { calls.contains("GET /api/drafts/") }
        write("Today.", in: model)
        await opening.value
        XCTAssertEqual(model.content, "Yesterday.\n\nToday.")
        XCTAssertEqual(shown(model), "public none")
        XCTAssertNil(model.olderDraft)
        await close(model)
        XCTAssertEqual(server.texts(""), ["Yesterday.\n\nToday."])
    }
}
