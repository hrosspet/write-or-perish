import XCTest
@testable import Loore

/// Errands (A.240, docs/ERRANDS.md): the words of each state, the order of the parts
/// under what came back, and that what is sent is what stood on the sheet.
/// Ines and everything about her is invented.
@MainActor
final class ErrandTests: StubbedAppTestCase {
    static let note = "What is the person liable for who signs for the hall?"
    static let line = "I could find out what you would be liable for, before you sign."
    static let reply = "You put it back again.\n\n### Errand\n\(line)"
    static let back = """
        ### What came back

        You would be liable for what you cause.

        One quoted sentence wasn't found on its page.

        **How sure this is.** The rule stands in the law.

        **What it rests on**

        1. Whoever harms another has to pay. [§ 823](https://law.example/823)
           "Wer vorsätzlich ..."

        2. Towns insure groups. [Town](https://town.example/)

        **What wasn't found**

        - What the word means in this town's form.

        **A draft**

        Dear Ms [name],

        **Now yours.** Ringing the town.
        """

    /// The server's view of errand 7, with `fields` in place of the note's.
    private func view(_ fields: [String: Any] = [:]) -> String {
        var all: [String: Any] = [
            "id": 7, "state": "note", "step": NSNull(), "node_id": 30, "again_of": NSNull(), "next_id": NSNull(),
            "intention": "Let the repair café live without me", "questions": [[String: Any]](), "text": Self.note,
            "hers": "Whether you sign.", "left_out": ["the name of the town"], "sent": "", "provider": "Anthropic",
            "waiting": false, "trail": [[String: Any]](), "result": NSNull(), "result_node_id": NSNull(),
            "meaning": "", "error": NSNull(), "message": NSNull(), "fine": false, "sent_at": NSNull(),
            "finished_at": NSNull(),
        ]
        all.merge(fields) { _, new in new }
        return String(data: try! JSONSerialization.data(withJSONObject: all), encoding: .utf8)!
    }

    private func errand(_ fields: [String: Any] = [:]) throws -> Errand { try decode(Errand.self, view(fields)) }

    private static let sentAt = "2027-01-04T21:10:00Z"
    private var away: [String: Any] {
        ["state": "away", "step": "searching", "sent": Self.note, "sent_at": Self.sentAt]
    }

    private func model(_ times: ErrandModel.Times = .init(poll: 0.05, save: 0.05, saveAgain: 0.05, leave: 0)) -> ErrandModel {
        ErrandModel(id: 7, api: app.api, desk: app.errands, times: times)
    }

    private func eventually(_ condition: @escaping () -> Bool) async -> Bool {
        for _ in 0..<60 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    private func texts(of call: String) -> [String] {
        StubURLProtocol.requests.compactMap { request in
            guard "\(request.httpMethod ?? "") \(request.url?.path ?? "")" == call, let data = request.httpBody,
                  let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
            return body["text"] as? String
        }
    }

    private func refusal(_ message: String, code: String, status: Int = 409) -> StubResponse {
        .json(status, "{\"error\": \"\(message)\", \"code\": \"\(code)\"}")
    }

    // MARK: Words

    func testTheOfferIsTheLineUnderItsHeading() {
        XCTAssertEqual(ErrandText.splitOffer(Self.reply), .init(rest: "You put it back again.", line: Self.line))
        XCTAssertEqual(ErrandText.splitOffer("A\n\n#### errand  \n\nOne line.\n\nAfter."),
                       .init(rest: "A\n\n\n\nAfter.", line: "One line."))
        XCTAssertEqual(ErrandText.splitOffer("No offer here.\n"), .init(rest: "No offer here.\n", line: ""))
        XCTAssertEqual(ErrandText.splitOffer("A\n\n### Errand\n\n### Feedback\nx").line, "")
        XCTAssertEqual(ErrandText.splitOffer("The errand\nis a word.").line, "")
        XCTAssertEqual(ErrandText.splitOffer(nil).line, "")
    }

    func testThePartsOfWhatCameBackInTheirOrder() throws {
        let meta = [ToolCallMeta(name: "_errand", raw: ["errand_id": 7, "part": "result"])]
        let parts = try XCTUnwrap(ErrandText.resultParts(meta, content: Self.back))
        XCTAssertTrue(parts.lead.hasPrefix("### What came back"))
        XCTAssertTrue(parts.lead.contains("You would be liable for what you cause."))
        XCTAssertTrue(parts.lead.hasSuffix("One quoted sentence wasn't found on its page."))
        XCTAssertEqual(parts.sections.map(\.title),
                       ["", "2 findings with their sources", "What wasn't found", "A draft", ""])
        XCTAssertTrue(parts.sections[0].text.hasPrefix("**How sure this is.** The rule"))
        XCTAssertTrue(parts.sections[1].text.hasPrefix("1. Whoever harms"))
        XCTAssertEqual(parts.sections[3].text, "Dear Ms [name],")
        XCTAssertEqual(ErrandText.errandOfResult(meta), 7)
        // One finding, and any other entry.
        let one = ErrandText.resultParts(meta, content: "A\n\n**What it rests on**\n\n1. One. [x](https://x.example)")
        XCTAssertEqual(one?.sections.map(\.title), ["1 finding with its source"])
        XCTAssertNil(ErrandText.resultParts([ToolCallMeta(name: "_errand", raw: ["errand_id": 7, "part": "meaning"])],
                                            content: Self.back))
        XCTAssertNil(ErrandText.resultParts(nil, content: Self.back))
    }

    func testWhatWasDoneAtOnceStandsUnderOneLineAndTheHostAsItComes() throws {
        let trail: [[String: Any]] = [
            ["kind": "search", "line": "The law", "words": "liability hall", "url": "", "host": ""],
            ["kind": "page", "line": "", "words": "", "url": "https://law.example/1", "host": "law.example, part 1 of 3"],
            ["kind": "page", "line": "The town", "words": "", "url": "https://town.example/", "host": "town.example"],
            ["kind": "reread", "line": "Reading again", "words": ""],
        ]
        var it = try errand(away.merging(["trail": trail]) { _, n in n })
        let groups = ErrandText.together(it.trail)
        XCTAssertEqual(groups.map(\.line), ["The law", "The town", "Reading again"])
        XCTAssertEqual(groups[0].steps.map(\.host), ["", "law.example, part 1 of 3"])
        XCTAssertNil(groups[0].steps[0].url)
        XCTAssertEqual(ErrandText.trail(it).count, 4)
        XCTAssertEqual(ErrandText.now(it), "Looking further")
        XCTAssertTrue(ErrandText.canStop(it))
        it.step = "rereading"
        XCTAssertEqual(ErrandText.trail(it).count, 3)
        XCTAssertEqual(ErrandText.now(it), "Reading its answer again against the pages")
        XCTAssertTrue(ErrandText.canStop(it))
        for (step, words) in [("writing_up", "Writing down what it found"),
                              ("checking", "Opening the pages again, to see whether every quoted sentence stands there"),
                              ("meaning", "Loore is writing what it means for you")] {
            it.step = step
            XCTAssertEqual(ErrandText.now(it), words)
            XCTAssertEqual(ErrandText.canStop(it), step == "writing_up")
        }
        it.waiting = true
        XCTAssertEqual(ErrandText.now(it), "Waiting for its turn")
        XCTAssertEqual(ErrandText.now(try errand(away)), "Looking for a start")
    }

    func testEveryEndSaysWhatHappened() throws {
        func ending(_ fields: [String: Any]) throws -> [String] {
            let end = ErrandText.ending(try errand(fields))
            return [end.title, end.said]
        }
        let sent: [String: Any] = ["sent": Self.note, "sent_at": Self.sentAt]
        func with(_ more: [String: Any]) -> [String: Any] { sent.merging(more) { _, new in new } }
        XCTAssertEqual(try ending(with(["state": "back", "result": ["answer": "What you cause."]])),
                       ["It is back", "What you cause."])
        XCTAssertEqual(try ending(with(["state": "back"])), ["It is back", "You deleted what came back."])
        XCTAssertEqual(try ending(with(["state": "stopped"])),
                       ["Stopped", "You stopped it. What it had looked at until then stands here."])
        XCTAssertEqual(try ending(with(["state": "failed", "message": "It took too long."])),
                       ["It came back without a result", "It took too long."])
        XCTAssertEqual(try ending(["state": "failed", "message": "Loore could not write it."]),
                       ["The note was not written", "Loore could not write it."])
    }

    func testRemarksAreOptional() throws {
        XCTAssertEqual(try errand(["state": "back", "result": ["answer": "A"]]).result?.remarks, [])
        XCTAssertEqual(try errand(["state": "back", "result": ["answer": "A", "remarks": ["One.", "Two."]]]).result?.remarks,
                       ["One.", "Two."])
    }

    func testWhereTheTextGoes() {
        XCTAssertEqual(ErrandText.whereItGoes("OpenAI"),
                       "The text on the sheet is all that goes out. It goes to OpenAI, the provider of your model, which "
                       + "searches the web with words from it and passes them to a search company.")
        XCTAssertTrue(ErrandText.whereItGoes(nil).contains("It goes to the provider of your model which searches"))
    }

    // MARK: Under a reply

    func testTheOfferWaitsUntilItIsAnswered() {
        typealias Offer = ErrandOfferView
        func standing(_ raw: [String: JSONValue], _ pressed: Offer.Pressed? = nil, deleted: Set<Int> = []) -> Offer.Standing {
            Offer.standing(ToolCallMeta(name: "propose_errand", raw: raw), nodeId: 41, pressed: pressed, deleted: deleted)
        }
        let waits: [String: JSONValue] = ["status": "success", "apply_status": "pending_approval"]
        XCTAssertEqual(standing(waits), .init(waiting: true, errandId: nil))
        XCTAssertEqual(standing(waits, .init(nodeId: 41, errandId: 7)), .init(waiting: false, errandId: 7))
        XCTAssertEqual(standing(waits, .init(nodeId: 41)), .init(waiting: false, errandId: nil))
        // A press under another reply says nothing about this one.
        XCTAssertEqual(standing(waits, .init(nodeId: 40, errandId: 7)), .init(waiting: true, errandId: nil))
        XCTAssertEqual(standing(["apply_status": "completed", "errand_id": 7]), .init(waiting: false, errandId: 7))
        XCTAssertEqual(standing(["apply_status": "dismissed", "errand_id": nil]), .init(waiting: false, errandId: nil))
        // Deleted on its page: no way to it any more.
        XCTAssertEqual(standing(waits, .init(nodeId: 41, errandId: 7), deleted: [7]), .init(waiting: false, errandId: nil))
        XCTAssertEqual(ErrandText.writtenAfterYes([ToolCallMeta(name: "apply_errand", raw: ["status": "success", "errand_id": 7])]), 7)
        XCTAssertNil(ErrandText.writtenAfterYes([ToolCallMeta(name: "apply_errand", raw: ["status": "error"])]))
    }

    private func thread(content: String, meta: String, owner: Int = 5) async -> ThreadModel {
        let text = String(data: try! JSONSerialization.data(withJSONObject: [content]), encoding: .utf8)!.dropFirst().dropLast()
        StubURLProtocol.install { request in
            request.url?.path == "/api/nodes/41" ? .json(200, """
                {"id":41,"content":\(text),"node_type":"llm","llm_model":"claude-opus-5.5","llm_task_status":"completed",
                 "user":{"id":\(owner),"username":"ines"},"human_owner_id":\(owner),"parent_user_id":\(owner),
                 "privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[],
                 "tool_calls_meta":\(meta)}
                """) : .json(404, "{\"error\": \"Not found\"}")
        }
        let model = ThreadModel(nodeId: 41, awaitLLM: nil, app: app)
        await model.start()
        return model
    }

    func testTheOfferIsTakenOutOfTheReplyOnlyWhereErrandsAreOn() async {
        let on = await thread(content: Self.reply, meta: #"[{"name":"propose_errand","status":"success","apply_status":"pending_approval"}]"#)
        XCTAssertTrue(on.hasErrandOffer)
        XCTAssertEqual(on.replyText, "You put it back again.")
        XCTAssertNil(on.errandOfResult)
        let off = await thread(content: Self.reply, meta: "null")
        XCTAssertFalse(off.hasErrandOffer)
        XCTAssertEqual(off.replyText, Self.reply)
    }

    func testOnlyTheAnswerStandsInTheEntryTheRestUnderIt() async {
        let meta = #"[{"name":"_errand","errand_id":7,"part":"result"}]"#
        let mine = await thread(content: Self.back, meta: meta)
        XCTAssertEqual(mine.errandOfResult, 7)
        XCTAssertFalse(mine.replyText.contains("How sure"))
        XCTAssertEqual(mine.errandParts?.sections.count, 5)
        let words = await thread(content: "On 10 October it ran without you.", meta: #"[{"name":"_errand","errand_id":7,"part":"meaning"}]"#)
        XCTAssertEqual(words.errandOfResult, 7)
        XCTAssertNil(words.errandParts)
        XCTAssertEqual(words.replyText, "On 10 October it ran without you.")
        let someoneElses = await thread(content: Self.back, meta: meta, owner: 9)
        XCTAssertNil(someoneElses.errandOfResult)
        XCTAssertEqual(someoneElses.replyText, Self.back)
    }

    func testWhatStandsDirectlyUnderTheAnswer() throws {
        let sections = [ErrandText.Section(title: "", text: "**How sure this is.** x")]
        let back = try errand(["state": "back", "meaning": "On 10 October it ran without you."])
        XCTAssertEqual(ErrandUnderResult.words(back, sections: sections), .said("On 10 October it ran without you."))
        // The server's sentence in their place.
        XCTAssertEqual(ErrandUnderResult.words(try errand(["state": "back", "meaning": "Loore hasn't compared this with your entries."]),
                                               sections: sections), .said("Loore hasn't compared this with your entries."))
        XCTAssertEqual(ErrandUnderResult.words(try errand(away), sections: sections), .writing)
        // Gone, or errands are off: only the entry's own parts.
        XCTAssertEqual(ErrandUnderResult.words(nil, sections: sections), .none)
        // Under Loore's words themselves they are not said twice.
        XCTAssertEqual(ErrandUnderResult.words(back, sections: []), .none)
    }

    func testCardsLeaveOutTheOffersHeading() {
        var data = BubbleData(id: 1, content: Self.reply, llmModel: "claude-opus-5.5")
        XCTAssertEqual(data.text, "You put it back again.\n\n\(Self.line)")
        data.content = "### What came back\n\nThe answer."
        XCTAssertEqual(data.text, "What came back\n\nThe answer.")
        data.llmModel = nil
        XCTAssertEqual(data.text, "### What came back\n\nThe answer.")
    }

    func testTheAddressOfAnErrand() {
        let route = AppRoute.parse("/errands/7", environment: .production)
        XCTAssertEqual(route, .errand(id: 7))
        XCTAssertEqual(AppRoute.parse("https://loore.org/errands/7", environment: .production), .errand(id: 7))
        XCTAssertEqual(AppRoute.parse("/errands/x", environment: .production), .home)
        XCTAssertNil(route?.preferredTab)
        XCTAssertEqual(route?.webPath, "/errands/7")
        XCTAssertEqual(APIPath.canonical(APIPath.errands + "/"), "/api/errands")
        XCTAssertEqual(APIPath.errand(7, "send"), "/api/errands/7/send")
    }

    func testOnlyALongEntryStandsOutsideTheLazyStack() {
        XCTAssertTrue(ThreadRows.lazy(contentLength: ThreadRows.longEntry, errandResult: false))
        XCTAssertFalse(ThreadRows.lazy(contentLength: ThreadRows.longEntry + 1, errandResult: false))
        XCTAssertFalse(ThreadRows.lazy(contentLength: 10, errandResult: true))
    }

    /// "Read all of it in your session" from an errand opened in Voice leads to the thread:
    /// the Voice screen can't show what came back.
    func testBackToTheSessionOnlyWhereItIsUnderThePage() {
        XCTAssertTrue(ErrandPage.cameFrom(.thread(id: 7, awaitLLM: nil), session: 7, voice: false))
        XCTAssertFalse(ErrandPage.cameFrom(.thread(id: 8, awaitLLM: nil), session: 7, voice: true))
        XCTAssertTrue(ErrandPage.cameFrom(.voice(parentId: 7, resumeLLMId: nil), session: 7, voice: true))
        XCTAssertFalse(ErrandPage.cameFrom(.voice(parentId: 7, resumeLLMId: nil), session: 7, voice: false))
        XCTAssertFalse(ErrandPage.cameFrom(nil, session: 7, voice: true))
    }

    func testLookingIsTheMainButtonOfItsNoticeOnly() throws {
        func notice(_ type: String, _ link: String) throws -> UpdateNotification {
            try JSONDecoder().decode(UpdateNotification.self, from: Data(
                #"{"id": 1, "type": "\#(type)", "title": "Your errand is back", "link": \#(link)}"#.utf8))
        }
        XCTAssertTrue(try notice("errand", #""/node/235""#).lookFirst)
        XCTAssertFalse(try notice("errand", "null").lookFirst)
        XCTAssertFalse(try notice("profile_ready", #""/profile""#).lookFirst)
    }

    func testOtherPlacesThatNameWhatAnErrandBrought() {
        XCTAssertEqual(ForeignTextKind(rawString: "errand"), .errand)
        XCTAssertEqual(ToolApprovalGroup.reason([.errand]),
                       "This thread holds text you didn't write (what an errand brought back), so Loore asks before the AI changes your data.")
        XCTAssertEqual(PrivacySelectorView.keptFromTrainRepliesNote(2, reason: "It holds what an errand found."),
                       "2 replies stay at Chat. It holds what an errand found.")
        XCTAssertEqual(ToolCallMeta(name: "propose_errand").sharedLabel, "Errand offered")
        XCTAssertEqual(ToolCallMeta(name: "apply_errand", raw: ["status": "success"]).sharedLabel, "Note for the errand")
    }

    // MARK: What is sent is what stood there

    func testAnUnsavedChangeGoesOutWithTheSend() async {
        StubURLProtocol.install { [self] request in
            request.url?.path.hasSuffix("/send") == true ? .json(200, view(away)) : .json(200, view())
        }
        let model = model(.init(poll: 5, save: 60, saveAgain: 60, leave: 0))
        await model.load()
        XCTAssertEqual(model.text, Self.note)
        model.change(Self.note + " In Germany.")
        await model.send()
        XCTAssertEqual(texts(of: "POST /api/errands/7/send"), [Self.note + " In Germany."])
        XCTAssertEqual(texts(of: "PUT /api/errands/7"), [])
        XCTAssertEqual(model.errand?.state, .away)
        model.leave()
        await model.save()
        XCTAssertEqual(texts(of: "PUT /api/errands/7"), [], "nothing is saved after it went")
    }

    /// The keyboard may correct the last word as it goes: nobody has read that.
    func testWhatStoodThereAtThePressGoesNotWhatTheKeyboardMadeOfItAfterwards() async {
        StubURLProtocol.install { [self] request in
            request.url?.path.hasSuffix("/send") == true ? .json(200, view(away)) : .json(200, view())
        }
        let model = model(.init(poll: 5, save: 60, saveAgain: 60, leave: 0))
        await model.load()
        model.change("Ring the towm")
        let stood = model.text
        model.change("Ring the town")
        await model.send(stood)
        XCTAssertEqual(texts(of: "POST /api/errands/7/send"), ["Ring the towm"])
    }

    func testAFailedSaveNeverSendsTheOldText() async {
        StubURLProtocol.install { [self] request in
            if request.httpMethod == "PUT" { return .json(500, "{}") }
            return request.url?.path.hasSuffix("/send") == true ? .json(200, view(away)) : .json(200, view())
        }
        let model = model(.init(poll: 5, save: 0.01, saveAgain: 60, leave: 0))
        await model.load()
        model.change("The new text.")
        let failed = await eventually { model.savedLine == ErrandModel.unsaved }
        XCTAssertTrue(failed)
        XCTAssertEqual(model.text, "The new text.")
        await model.send()
        XCTAssertEqual(texts(of: "POST /api/errands/7/send"), ["The new text."])
    }

    func testARefusedSendKeepsTheTextSaysWhyAndSavesIt() async {
        StubURLProtocol.install { [self] request in
            if request.url?.path.hasSuffix("/send") == true {
                return refusal("You have reached this month's usage.", code: "capped")
            }
            if request.httpMethod == "PUT" { return .json(200, view(["text": "The new text."])) }
            return .json(200, view())
        }
        let model = model(.init(poll: 5, save: 60, saveAgain: 60, leave: 0))
        await model.load()
        model.change("The new text.")
        await model.send()
        XCTAssertEqual(model.press.problem, "You have reached this month's usage.")
        XCTAssertEqual(model.errand?.state, .note)
        XCTAssertEqual(model.text, "The new text.")
        XCTAssertFalse(model.leaving)
        XCTAssertFalse(app.spendCapped)
        let saved = await eventually { model.savedLine == ErrandModel.saved }
        XCTAssertTrue(saved)
        XCTAssertEqual(texts(of: "PUT /api/errands/7"), ["The new text."])
    }

    func testAnAnswerToASaveThatComesAfterTheSendChangesNothing() async {
        StubURLProtocol.install { [self] request in
            if request.httpMethod == "PUT" {
                var late = StubResponse.json(200, view(["text": "The new text."]))
                late.chunkDelay = 0.4
                return late
            }
            return request.url?.path.hasSuffix("/send") == true ? .json(200, view(away)) : .json(200, view())
        }
        let model = model(.init(poll: 5, save: 0, saveAgain: 60, leave: 0))
        await model.load()
        model.change("The new text.")
        let asked = await eventually { self.calls.contains("PUT /api/errands/7") }
        XCTAssertTrue(asked)
        await model.send()
        XCTAssertEqual(model.errand?.state, .away)
        try? await Task.sleep(nanoseconds: 600_000_000)
        XCTAssertEqual(model.errand?.state, .away)
        XCTAssertEqual(model.savedLine, "")
    }

    func testAnEmptySheetCannotBeSentAndTwoPressesAreOne() async {
        StubURLProtocol.install { [self] request in
            guard request.url?.path.hasSuffix("/send") == true else { return .json(200, view()) }
            var slow = StubResponse.json(200, view(away))
            slow.chunkDelay = 0.2
            return slow
        }
        let model = model(.init(poll: 5, save: 60, saveAgain: 60, leave: 0))
        await model.load()
        model.change("  \n")
        XCTAssertFalse(model.canSend)
        await model.send()
        XCTAssertEqual(calls.filter { $0.hasSuffix("/send") }.count, 0)
        model.change("Again.")
        async let first: Void = model.send()
        async let second: Void = model.send()
        _ = await (first, second)
        XCTAssertEqual(calls.filter { $0.hasSuffix("/send") }.count, 1)
    }

    func testNothingButThePressSends() async {
        StubURLProtocol.install { [self] _ in .json(200, view()) }
        let model = model()
        await model.load()
        model.change("Another text.")
        await model.save()
        model.leave()
        await model.strike()
        await model.watch()
        XCTAssertFalse(calls.contains { $0.hasPrefix("POST") })
    }

    // MARK: Saving

    func testALostConnectionSaysSoAndSavesByItselfLater() async {
        var offline = true
        StubURLProtocol.install { [self] request in
            guard request.httpMethod == "PUT" else { return .json(200, view()) }
            if offline { return StubResponse(failWith: URLError(.notConnectedToInternet)) }
            return .json(200, view(["text": "Written in a tunnel."]))
        }
        let model = model()
        await model.load()
        model.change("Written in a tunnel.")
        let said = await eventually { model.savedLine == ErrandModel.unsaved }
        XCTAssertTrue(said)
        offline = false
        let saved = await eventually { model.savedLine == ErrandModel.saved }
        XCTAssertTrue(saved)
        XCTAssertEqual(model.text, "Written in a tunnel.")
        XCTAssertNil(app.errands.notes[7])
    }

    func testWordsThatCouldNotBeSavedAreThereWhenThePageIsOpenedAgain() async {
        var offline = true
        StubURLProtocol.install { [self] request in
            guard request.httpMethod == "PUT" else { return .json(200, view()) }
            return offline ? StubResponse(failWith: URLError(.notConnectedToInternet)) : .json(200, view(["text": "Kept."]))
        }
        let first = model(.init(poll: 5, save: 60, saveAgain: 60, leave: 0))
        await first.load()
        first.change("Kept.")
        first.leave()
        let tried = await eventually { self.calls.contains("PUT /api/errands/7") && first.savedLine == ErrandModel.unsaved }
        XCTAssertTrue(tried)
        offline = false
        let again = model()
        await again.load()
        XCTAssertEqual(again.text, "Kept.")
        let saved = await eventually { again.savedLine == ErrandModel.saved }
        XCTAssertTrue(saved)
    }

    func testATextTooLongSaysSo() async {
        StubURLProtocol.install { [self] request in
            request.httpMethod == "PUT"
                ? refusal("This note is too long to send: it can have 8,000 characters.", code: "note_too_long", status: 400)
                : .json(200, view())
        }
        let model = model()
        await model.load()
        model.change(String(repeating: "x", count: 8001))
        let said = await eventually { model.press.problem != nil }
        XCTAssertTrue(said)
        XCTAssertEqual(model.press.problem, "This note is too long to send: it can have 8,000 characters.")
        XCTAssertEqual(model.text.count, 8001)
        XCTAssertEqual(model.savedLine, ErrandModel.unsaved)
    }

    func testStrikingAndPuttingBack() async {
        StubURLProtocol.install { [self] request in
            guard request.httpMethod == "PUT", let data = request.httpBody,
                  let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return .json(200, view()) }
            return .json(200, view(["hers": body["hers"] ?? "?"]))
        }
        let model = model()
        await model.load()
        await model.strike()
        XCTAssertEqual(model.errand?.hers, "")
        XCTAssertEqual(model.struck, "Whether you sign.")
        await model.strike()
        XCTAssertEqual(model.errand?.hers, "Whether you sign.")
    }

    // MARK: The states

    func testItIsReadAgainUntilItIsBack() async {
        var looks = 0
        StubURLProtocol.install { [self] _ in
            looks += 1
            return .json(200, looks < 3 ? view(away) : view(["state": "back", "sent": Self.note, "sent_at": Self.sentAt,
                                                             "result": ["answer": "A"], "meaning": "M"]))
        }
        let model = model()
        await model.watch()
        XCTAssertEqual(model.errand?.state, .back)
        XCTAssertEqual(looks, 3)
    }

    func testNothingThereWhereErrandsAreOff() async {
        StubURLProtocol.install { _ in .json(404, "{\"error\": \"Not found\"}") }
        let model = model()
        await model.watch()
        XCTAssertTrue(model.gone)
        XCTAssertNil(model.errand)
        XCTAssertEqual(calls, ["GET /api/errands/7"])
    }

    func testNoAnswerAtFirstSaysSo() async {
        StubURLProtocol.install { _ in StubResponse(failWith: URLError(.notConnectedToInternet)) }
        let model = model()
        await model.load()
        XCTAssertFalse(model.gone)
        XCTAssertEqual(model.loadProblem, "Loore did not answer. Try again in a moment.")
    }

    func testDontWriteItDropsTheErrand() async {
        StubURLProtocol.install { [self] request in
            request.httpMethod == "POST" ? .json(200, "{\"ok\": true, \"gone\": true}") : .json(200, view(["state": "writing", "text": ""]))
        }
        let model = model()
        await model.load()
        let dropped = await model.stop()
        XCTAssertTrue(dropped)
        XCTAssertEqual(app.errands.deleted, [7])
        app.errands.reset()
        XCTAssertEqual(app.errands.deleted, [])
    }

    func testStopWhileItIsAway() async {
        StubURLProtocol.install { [self] request in
            .json(200, view(request.httpMethod == "POST" ? ["state": "stopped", "sent_at": Self.sentAt] : away))
        }
        let model = model()
        await model.load()
        let dropped = await model.stop()
        XCTAssertFalse(dropped)
        XCTAssertEqual(model.errand?.state, .stopped)
        XCTAssertEqual(calls.last, "POST /api/errands/7/stop")
    }

    func testTheAnswersGoAsTheyStandAndAreKeptWhileOneLooksAtTheSession() async {
        let asks: [String: Any] = ["state": "questions", "text": "", "questions": [["q": "Which country?"], ["q": "An association?"]]]
        StubURLProtocol.install { [self] request in
            .json(200, view(request.httpMethod == "POST" ? ["state": "writing"] : asks))
        }
        let first = model()
        await first.load()
        XCTAssertEqual(first.answers, ["", ""])
        first.answers[0] = "Germany"
        let again = model()
        await again.load()
        XCTAssertEqual(again.answers, ["Germany", ""])
        await again.answerQuestions()
        XCTAssertEqual(body(of: "POST /api/errands/7/answers")?["answers"] as? [String], ["Germany", ""])
        XCTAssertEqual(again.errand?.state, .writing)
        XCTAssertNil(app.errands.answers[7])
    }

    func testSentFromAnotherDeviceMeanwhile() async {
        var sent = false
        StubURLProtocol.install { [self] request in
            if request.httpMethod == "POST" { sent = true; return refusal("This errand has moved on meanwhile.", code: "not_now") }
            return .json(200, view(sent ? away : [:]))
        }
        let model = model(.init(poll: 5, save: 60, saveAgain: 60, leave: 0))
        await model.load()
        await model.send()
        XCTAssertEqual(model.errand?.state, .away)
        XCTAssertEqual(model.press.problem, "This errand has moved on meanwhile.")
    }
}
