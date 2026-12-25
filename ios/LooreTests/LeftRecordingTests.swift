import XCTest
@testable import Loore

/// A recording that waits in a writing form's place (#389, #752, A.247): the form asks first, as
/// the web's does. Its text goes after what is typed and replaces none of it, and the entry gets
/// its audio.
@MainActor
final class LeftRecordingTests: StubbedAppTestCase {
    private typealias Row = DraftServer.Row
    private var server: DraftServer!
    private let place = "GET /api/drafts/"
    private let ask = "POST /api/drafts/streaming/s1/transcribe-remaining"
    private let look = "GET /api/drafts/streaming/s1/status"
    private let discard = "DELETE /api/drafts/streaming/s1/discard"
    private let sendIt = "POST /api/drafts/streaming/s1/save-as-node"
    private let choice = "POST /api/drafts/streaming/s1/settings"
    /// Added to the forms' clock.
    private var later: TimeInterval = 0

    override func setUp() async throws {
        try await super.setUp()
        let server = DraftServer()
        self.server = server
        StubURLProtocol.install { server.respond($0) }
        try account("public", "chat")
    }

    private func account(_ privacy: String, _ aiUsage: String) throws {
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":true,
         "default_privacy_level":"\(privacy)","default_ai_usage":"\(aiUsage)","timezone":"UTC"}
        """))
    }

    override func tearDown() async throws {
        VoiceRecorder.finishing.remove("s1")
        try await super.tearDown()
    }

    /// In the form's place, nobody ended it.
    private func leftBehind(_ textSoFar: String = "The first part.", privacy: String? = nil, aiUsage: String? = nil) {
        server[""] = Row(content: textSoFar, privacy: privacy, aiUsage: aiUsage)
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer(ask, 200, "{}")
    }

    /// Another device holds it; nothing else is in the form's place.
    private func heldElsewhere(_ more: String = "") {
        server.answer(place, 404, #"{"error":"No draft found","live_elsewhere":{"id":3,"session_id":"s1","chunk_count":4\#(more)}}"#)
        server.answer("POST /api/drafts/streaming/s1/claim", 200, #"{"session_id":"s1","next_chunk_index":10000}"#)
        server.answer("POST /api/drafts/streaming/s1/release", 200, "{}")
        server.answer(ask, 200, "{}")
    }

    /// Nothing waits there any more.
    private func gone() {
        server[""] = nil
        server.add([:], to: "")
        server.answersAgain(place)
    }

    private func status(_ state: String, _ text: String, more: String = "") {
        server.answer(look, 200, #"{"session_id":"s1","streaming_status":"\#(state)","content":"\#(text)","chunks":[]\#(more)}"#)
    }

    private func form(_ config: NodeFormConfig = WriteNewEntrySheet.config(craftMode: true)) -> NodeFormModel {
        NodeFormModel(config: config, app: app, defaults: defaults,
                      saveDelay: 60, saveInterval: 60, lookInterval: 0.02, now: { [unowned self] in Date() + later })
    }

    private func open(_ config: NodeFormConfig = WriteNewEntrySheet.config(craftMode: true)) async -> NodeFormModel {
        let model = form(config)
        await model.start()
        return model
    }

    private func type(_ text: String, in model: NodeFormModel) {
        let old = model.content
        model.content = text
        model.contentChanged(from: old, to: text)
    }

    private func recover(_ model: NodeFormModel) async {
        model.takeRecording()
        await model.offerTask?.value
    }

    private func wait(_ what: String, _ condition: () -> Bool) async {
        for _ in 0..<200 where !condition() { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    private func shown(_ model: NodeFormModel) -> String { "\(model.privacy.rawString) \(model.aiUsage.rawString)" }

    // MARK: The offer

    func testTheFormAsksBeforeARecordingsTextComesIn() async {
        leftBehind(privacy: "private")
        let model = await open()
        XCTAssertEqual(model.content, "", "what is text already isn't all of it")
        XCTAssertNil(model.streamingSessionId)
        XCTAssertEqual(shown(model), "public chat")
        XCTAssertEqual([model.offer?.title, model.offer?.note, model.offer?.goOn, model.offer?.dismiss],
                       ["Unfinished Voice recording", "Recover turns the recording into text in this box.", "Recover", "Discard"])
        XCTAssertFalse(calls.contains(ask))

        status("completed", "The first part. And the rest.")
        await recover(model)
        XCTAssertEqual(model.content, "The first part. And the rest.")
        XCTAssertEqual(model.streamingSessionId, "s1")
        XCTAssertEqual(shown(model), "private chat", "what was chosen for it")
        XCTAssertNil(model.offer)
        XCTAssertNil(model.offerProblem)
    }

    func testItsTextGoesAfterWhatIsTyped() async {
        leftBehind("")
        status("finalizing", "One.")
        let model = await open()
        type("Typed before.", in: model)
        XCTAssertNotNil(model.offer, "typing doesn't take the offer away")
        model.takeRecording()
        await wait("the text so far") { model.content == "Typed before.\n\nOne." }
        XCTAssertNil(model.offer)
        XCTAssertTrue(model.isRecoveringAudio)
        XCTAssertFalse(model.canSubmit)
        XCTAssertEqual(model.audioDisabledReason, NodeFormModel.recovering)

        status("completed", "One. Two.")
        await model.offerTask?.value
        XCTAssertEqual(model.content, "Typed before.\n\nOne. Two.")
        XCTAssertTrue(model.canSubmit)
        XCTAssertNil(model.audioDisabledReason)

        // Saved with both, before the form asks what else waits here, and sent with its audio.
        XCTAssertEqual(server[""], Row(content: model.content, privacy: "public", aiUsage: "chat"))
        XCTAssertEqual(calls.last, place)
        server.answer(sendIt, 201, #"{"id":20}"#)
        await model.submit()
        XCTAssertEqual(body(of: sendIt)?["content"] as? String, "Typed before.\n\nOne. Two.")
        XCTAssertNil(model.error)
    }

    /// The last correction of the keyboard, which goes down with the press.
    func testALetterThatComesAfterThePressIsKept() async {
        leftBehind("")
        status("completed", "One.")
        let model = await open()
        type("Typed befor", in: model)
        model.takeRecording()
        type("Typed before.", in: model)
        await model.offerTask?.value
        XCTAssertEqual(model.content, "Typed before.\n\nOne.")
    }

    // MARK: Its words and its settings

    /// Kept under None and Private, taken into a form at Chat and Public. Its words so far stand in
    /// the closed box and nowhere else, whatever is tried there. When the rest doesn't come they go,
    /// and the form is as before.
    func testWordsWithoutTheirRestLeaveNothingBehind() async {
        let before = "Typed before.\n\nOne two three."
        let changes: [(name: String, text: String)] = [
            ("none", before), ("in the middle", "Typed before.\n\nOne 2 three."), ("below", before + " Typed below."),
        ]
        for way in ["nothing new for five minutes", "it goes on elsewhere", "it is gone", "the form is closed"] {
            for change in changes {
                let what = "\(way), change: \(change.name)"
                leftBehind("", privacy: "private", aiUsage: "none")
                status("finalizing", "One two three.")
                var model: NodeFormModel? = await open()
                type("Typed before.", in: model!)
                model!.takeRecording()
                await wait("the words so far") { model!.content == before }
                XCTAssertEqual(shown(model!), "public chat", what)
                type(change.text, in: model!)
                XCTAssertEqual(model!.content, before, what)

                let saves = calls.filter { $0 == "POST /api/drafts/" }.count
                await model!.drafts.suspend()
                XCTAssertEqual(calls.filter { $0 == "POST /api/drafts/" }.count, saves + 1, what)
                let saved = body(of: "POST /api/drafts/")
                XCTAssertEqual(saved?["content"] as? String, "Typed before.", what)
                XCTAssertNil(saved?["ai_usage"], what)

                leftBehind("", privacy: "private", aiUsage: "none")
                switch way {
                case "it goes on elsewhere": status("recording", "One two three.", more: #","live":true"#)
                case "it is gone": server.answer(look, 404)
                case "the form is closed": model = nil
                default: later += 301
                }
                guard let model else { continue }
                await model.offerTask?.value
                XCTAssertEqual(model.content, "Typed before.", what)
                XCTAssertEqual(shown(model), "public chat", what)
                XCTAssertNil(model.streamingSessionId, what)
                XCTAssertNotNil(model.offerProblem, what)
                // Its own again: they can be changed, and are saved as chosen.
                type("Typed before. And after.", in: model)
                model.chooseAIUsage(.train)
                await model.drafts.flush()
                XCTAssertEqual(body(of: "POST /api/drafts/")?["content"] as? String, "Typed before. And after.", what)
                XCTAssertEqual(body(of: "POST /api/drafts/")?["ai_usage"] as? String, "train", what)
                XCTAssertFalse(calls.contains(choice), what)
            }
        }
    }

    /// All of it is there: the form has the stricter of the two settings, and so has its draft. A choice
    /// made then counts as any other.
    func testTheSettingsComeWithTheWholeText() async {
        leftBehind("", privacy: "private", aiUsage: "none")
        status("finalizing", "One.")
        let model = await open()
        type("Typed.", in: model)
        model.takeRecording()
        await wait("the text so far") { model.content == "Typed.\n\nOne." }
        XCTAssertEqual(shown(model), "public chat")
        status("completed", "One. Two.")
        await model.offerTask?.value
        XCTAssertEqual(model.content, "Typed.\n\nOne. Two.")
        XCTAssertEqual(shown(model), "private none")
        await model.drafts.flush()
        XCTAssertEqual(server[""], Row(content: "Typed.\n\nOne. Two.", privacy: "private", aiUsage: "none"))
        model.chooseAIUsage(.chat)
        await model.drafts.flush()
        XCTAssertEqual(server[""]?.aiUsage, "chat")
        XCTAssertEqual(shown(model), "private chat")
    }

    /// What was chosen here before its words came can make them stricter, never more open. Also those of
    /// a recording that ended, which are the form's draft.
    func testAChoiceMadeBeforeItsWordsCameOpensNothing() async {
        status("completed", "Spoken.")
        for ended in [false, true] {
            leftBehind(ended ? "Spoken." : "", privacy: "private", aiUsage: "none")
            if ended { server.add(["session_id": "s1"], to: "") }
            let model = form()
            model.choosePrivacy(.public)
            model.chooseAIUsage(.train)
            await model.start()
            if !ended {
                XCTAssertEqual(shown(model), "public train")
                await recover(model)
            }
            XCTAssertEqual(model.content, "Spoken.")
            XCTAssertEqual(shown(model), "private none", "ended: \(ended)")
            XCTAssertFalse(calls.contains(choice))
            model.chooseAIUsage(.chat)
            XCTAssertEqual(shown(model), "private chat", "ended: \(ended)")
            // Its save is not to arrive after the next one's draft is there.
            await model.drafts.flush()
        }
    }

    /// The server leaves out what is no stricter than what the form starts with when it asks. That can
    /// become more open while the recording waits, and the words keep what it was.
    func testWhatTheServerLeavesOutIsWhatTheFormStartedWithThen() async throws {
        status("completed", "Spoken.")
        for (what, config) in [("an account's default", nil), ("the entry above", NodeFormConfig(parentId: 7))] {
            server.set(["privacy_level": "private", "ai_usage": "chat"], of: 7)
            try account("private", "chat")
            let place = config == nil ? "" : "parent_id=7"
            server[place] = Row(content: "")
            server.add(["session_id": "s1", "has_stored_chunks": true], to: place)
            server.answer(ask, 200, "{}")
            let model = await open(config ?? WriteNewEntrySheet.config(craftMode: true))
            XCTAssertEqual(shown(model), "private chat", what)
            XCTAssertNotNil(model.offer, what)
            try account("public", "train")
            model.followAccountDefaults()
            model.parentPrivacyChanged(.public)
            XCTAssertEqual(model.privacy, .public, what)
            await recover(model)
            XCTAssertEqual(model.content, "Spoken.", what)
            XCTAssertEqual(shown(model), "private chat", what)
            XCTAssertEqual(server[place], Row(content: "Spoken.", privacy: "private", aiUsage: "chat"), what)
        }
    }

    /// Made stricter on another device since it was offered here. Its text can be there by then: it is
    /// the draft of this place.
    func testItsSettingsAreReadAgainAtEveryRecover() async {
        status("completed", "Spoken.")
        for isText in [false, true] {
            leftBehind()
            let model = await open()
            XCTAssertNotNil(model.offer)
            leftBehind("Spoken.", privacy: "private", aiUsage: "none")
            if isText { server.add(["session_id": "s1"], to: "") }
            await recover(model)
            XCTAssertEqual(model.content, "Spoken.")
            XCTAssertEqual(shown(model), "private none", "its text is there: \(isText)")
        }
    }

    /// The account became as strict meanwhile, so the server names neither: they stay as offered.
    func testWhatWasOfferedStaysWhenTheServerNamesItNoMore() async {
        for elsewhere in [false, true] {
            if elsewhere {
                heldElsewhere(#","privacy_level":"private","ai_usage":"none""#)
            } else {
                leftBehind(privacy: "private", aiUsage: "none")
            }
            status("completed", "Spoken.")
            let model = await open()
            server.answersAgain(place)
            leftBehind()
            await recover(model)
            XCTAssertEqual(model.content, "Spoken.")
            XCTAssertEqual(shown(model), "private none", "elsewhere: \(elsewhere)")
        }
    }

    /// `recorded`: what the recording has, whatever this app takes the account's defaults for.
    func testTheRecordingsOwnSettingsCountWhereTheServerNamesThem() async {
        let its = ["privacy_level": "private", "ai_usage": "none"]
        status("completed", "Spoken.")
        // Its text is to come, lies beside a typed one, is held elsewhere, or is there already.
        for (way, more) in [("to come", ["session_id": "s1", "has_stored_chunks": true, "recorded": its]),
                            ("beside", ["interrupted": ["id": 3, "session_id": "s1", "recorded": its]]),
                            ("text", ["session_id": "s1", "recorded": its])] as [(String, [String: Any])] {
            leftBehind(way == "text" ? "Spoken." : "")
            server.add(more, to: "")
            let model = await open()
            if way == "text" {
                XCTAssertNil(model.offer)
            } else {
                XCTAssertEqual(shown(model), "public chat", way)
                await recover(model)
            }
            XCTAssertEqual(model.content, "Spoken.", way)
            XCTAssertEqual(shown(model), "private none", way)
        }
    }

    /// What it has when its text comes counts, not what it had when it was offered. Of a choice made here
    /// since "Recover" that is there, and what it has then, the stricter one: it can have got another since.
    /// One that is still on its way goes before both.
    func testTheAnswerThatBringsTheTextSaysWhatTheRecordingHas() async {
        let states: [(offered: String, now: String, chosen: AIUsage?, isThere: Bool, shown: String)] = [
            ("chat", "none", nil, true, "private none"), ("none", "train", nil, true, "private chat"),
            ("chat", "none", .chat, true, "private none"), ("chat", "none", .chat, false, "private chat"),
            ("chat", "chat", .off, true, "private none"), ("none", "train", .train, true, "private train"),
        ]
        app.recordingSettings.again = 0.05
        for state in states {
            leftBehind("")
            server.add(["session_id": "s1", "has_stored_chunks": true,
                        "recorded": ["privacy_level": "private", "ai_usage": state.offered]], to: "")
            server.answer(choice, state.isThere ? 200 : 503, "{}")
            status("finalizing", "Spo")
            let model = await open()
            model.takeRecording()
            await wait("the text so far") { model.content == "Spo" }
            if let chosen = state.chosen { model.chooseAIUsage(chosen) }
            if state.isThere { await app.recordingSettings.arrived() }
            status("completed", "Spoken.", more: #","recorded":{"privacy_level":"private","ai_usage":"\#(state.now)"}"#)
            await model.offerTask?.value
            XCTAssertEqual(model.content, "Spoken.")
            XCTAssertEqual(shown(model), state.shown, "\(state)")
            server.answer(choice, 200, "{}")
            await app.recordingSettings.arrived()
        }
    }

    /// Chat is chosen here and arrives, then None for the recording on another device, then only the
    /// privacy level here: the first choice isn't sent again with that, also when its answer was still out.
    func testEachChoiceGoesToTheRecordingOnce() async {
        for isAnswered in [true, false] {
            leftBehind("")
            server.add(["session_id": "s1", "has_stored_chunks": true,
                        "recorded": ["privacy_level": "public", "ai_usage": "train"]], to: "")
            server.answer(choice, 200, "{}")
            server.delay(choice, isAnswered ? 0 : 0.3)
            status("finalizing", "Spo")
            let model = await open()
            model.takeRecording()
            await wait("the text so far") { model.content == "Spo" }
            let before = calls.filter { $0 == choice }.count
            model.chooseAIUsage(.chat)
            await wait("sent") { calls.filter { $0 == choice }.count == before + 1 }
            if isAnswered { await app.recordingSettings.arrived() }
            model.choosePrivacy(.private)
            await app.recordingSettings.arrived()
            XCTAssertEqual(calls.filter { $0 == choice }.count, before + 2)
            XCTAssertEqual(body(of: choice) as? [String: String], ["privacy_level": "private"])
            status("completed", "Spoken.", more: #","recorded":{"privacy_level":"private","ai_usage":"none"}"#)
            await model.offerTask?.value
            XCTAssertEqual(shown(model), "private none")
            await model.drafts.flush()
            XCTAssertEqual(server[""]?.aiUsage, "none")
        }
        server.delay(choice, 0)
    }

    /// Chat and Private were chosen here for something else, and None for the recording on another device
    /// since it was offered. The server compares them too: it is told which ones are only this form's.
    func testWhatWasChosenBeforeRecoverCountsOnlyWhereItIsStricterThanWhatTheRecordingHasByThen() async {
        app.recordingSettings.again = 0.05
        leftBehind("")
        server.add(["session_id": "s1", "has_stored_chunks": true,
                    "recorded": ["privacy_level": "public", "ai_usage": "train"]], to: "")
        server.answer(choice, 503)
        status("finalizing", "Spo")
        let model = await open()
        model.chooseAIUsage(.chat)
        model.choosePrivacy(.private)
        model.takeRecording()
        await wait("the text so far") { model.content == "Spo" }
        await wait("they are on their way") { calls.contains(choice) }
        XCTAssertEqual(body(of: choice)?["privacy_level"] as? String, "private")
        XCTAssertEqual(body(of: choice)?["ai_usage"] as? String, "chat")
        XCTAssertEqual(body(of: choice)?["only_stricter"] as? [String], ["ai_usage", "privacy_level"])

        status("completed", "Spoken.", more: #","recorded":{"privacy_level":"public","ai_usage":"none"}"#)
        await model.offerTask?.value
        XCTAssertEqual(model.content, "Spoken.")
        XCTAssertEqual(shown(model), "private none")

        // A choice made since is for its words, whatever it is.
        model.chooseAIUsage(.chat)
        XCTAssertEqual(shown(model), "private chat")
        await wait("it follows") { body(of: choice)?["only_stricter"] as? [String] == ["privacy_level"] }
        XCTAssertEqual(body(of: choice)?["ai_usage"] as? String, "chat")
        server.answer(choice, 200, "{}")
        await app.recordingSettings.arrived()
    }

    /// A choice still on its way to the recording when another form reads its text as a draft.
    func testAChoiceStillOnItsWayComesWithTheText() async {
        leftBehind("")
        status("finalizing", "Spo")
        server.answer(choice, 503)
        var first: NodeFormModel? = await open()
        first?.takeRecording()
        await wait("the text so far") { first?.content == "Spo" }
        first?.chooseAIUsage(.off)
        await wait("the choice is on its way") { calls.contains(choice) }
        first?.formDisappeared()
        first = nil

        leftBehind("Spoken.")
        server.add(["session_id": "s1"], to: "")
        let second = await open()
        XCTAssertEqual(second.content, "Spoken.")
        XCTAssertEqual(shown(second), "public none")
        await second.drafts.flush()
        XCTAssertEqual(server[""]?.aiUsage, "none", "its draft has it too")
        server.answer(choice, 200, "{}")
        app.recordingSettings.forget()
    }

    func testNoWordsWereHeard() async {
        leftBehind("")
        status("completed", "")
        let model = await open()
        type("Typed.", in: model)
        await recover(model)
        XCTAssertEqual(model.content, "Typed.")
        XCTAssertEqual(model.offerProblem, "Loore didn't hear any words in this recording. "
                       + "Its audio is saved with what you write and send here.")
        server.answer(sendIt, 201, #"{"id":20}"#)
        await model.submit()
        XCTAssertTrue(calls.contains(sendIt))
        XCTAssertNil(model.offerProblem)
    }

    /// Nothing is written beside it: the server names it once more, as a dictation that ended without a
    /// text, and it isn't offered to the form that has it. Its sound can be discarded there.
    func testARecordingWithoutWordsIsNotOfferedAgainAndCanBeDiscarded() async {
        leftBehind("")
        status("completed", "")
        let model = await open()
        await recover(model)
        XCTAssertEqual(calls.last, place)
        XCTAssertEqual(model.streamingSessionId, "s1")
        XCTAssertNil(model.offer)
        XCTAssertTrue(model.hasDraft, "\"Discard draft\" is there")
        model.discardDraft()
        await wait("deleted") { server[""] == nil }
        XCTAssertNil(model.offer)
        XCTAssertNil(model.offerProblem)
        XCTAssertFalse(model.hasDraft)
    }

    // MARK: Another device holds it

    func testARecordingHeldElsewhereIsContinuedHere() async {
        heldElsewhere(#","privacy_level":"private","ai_usage":"none""#)
        status("completed", "Spoken there.")
        let model = await open()
        XCTAssertEqual(model.offer?.title, "You have a recording open in another tab or on another device.")
        XCTAssertEqual(model.offer?.note, "Continue it here, and it stops there. The recording is turned into text in this box.")
        XCTAssertEqual([model.offer?.goOn, model.offer?.dismiss], ["Continue here", "Leave it there"])
        await recover(model)
        let asked = calls.filter { $0.contains("/streaming/") && $0 != look }.map { $0.split(separator: "/").last.map(String.init) }
        XCTAssertEqual(asked, ["claim", "release", "transcribe-remaining"])
        XCTAssertEqual(body(of: "POST /api/drafts/streaming/s1/claim")?["take_over"] as? Bool, true)
        XCTAssertEqual(model.content, "Spoken there.")
        XCTAssertEqual(shown(model), "private none")
    }

    /// The other device may have changed them since; now it is a draft of this place.
    func testItsSettingsAreReadAgainOnceItIsHere() async {
        heldElsewhere()
        status("completed", "Spoken there.")
        server.delay(ask, 0.2)
        let model = await open()
        model.takeRecording()
        await wait("released") { calls.contains("POST /api/drafts/streaming/s1/release") }
        leftBehind(privacy: "private")
        server.answersAgain(place)
        await model.offerTask?.value
        XCTAssertEqual(shown(model), "private chat")
    }

    func testLeaveItThereDeletesNothing() async {
        heldElsewhere()
        let model = await open()
        type("Typed.", in: model)
        model.dismissRecording()
        XCTAssertNil(model.offer)
        XCTAssertEqual(model.content, "Typed.")
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertNil(model.offer, "not again in this form")
        XCTAssertEqual(calls, [place])
    }

    // MARK: Discard

    func testADiscardThatIsRefusedSaysSoAndTheOfferStays() async {
        let answers: [(Int, String, String)] = [
            (409, #"{"error":"This recording is still in progress in another tab or on another device.","code":"session_live"}"#,
             LeftRecording.goesOn),
            (503, #"{"error":"Internal server error"}"#, "The recording couldn't be discarded. Please try again."),
        ]
        leftBehind()
        let model = await open()
        for (code, body, words) in answers {
            server.answer(discard, code, body)
            model.dismissRecording()
            XCTAssertTrue(model.isDiscardingRecording)
            await model.offerTask?.value
            XCTAssertEqual(model.offerProblem, words)
            XCTAssertNotNil(model.offer)
            XCTAssertFalse(model.isDiscardingRecording)
        }
        // Gone already: discarded or sent elsewhere.
        server.answer(discard, 404)
        gone()
        model.dismissRecording()
        await model.offerTask?.value
        XCTAssertNil(model.offerProblem)
        XCTAssertNil(model.offer)
    }

    /// The recording hid it, and the next letter would have been saved over it.
    func testTheTypedDraftARecordingHidIsShownAfterDiscard() async {
        server.answer(discard, 200, "{}")
        for typed in ["", "Typed now."] {
            leftBehind()
            let model = await open()
            if !typed.isEmpty { type(typed, in: model) }
            server[""] = Row(content: "Typed yesterday.", privacy: "private")
            server.add([:], to: "")
            model.dismissRecording()
            await model.offerTask?.value
            XCTAssertNil(model.offer)
            XCTAssertEqual(model.content, typed.isEmpty ? "Typed yesterday." : typed)
            XCTAssertEqual(shown(model), typed.isEmpty ? "private chat" : "public chat")
            XCTAssertNil(model.streamingSessionId)
        }
    }

    func testAnotherOneIsOfferedNext() async {
        server.answer(discard, 200, "{}")
        leftBehind()
        let model = await open()
        server.add(["session_id": "s2", "has_stored_chunks": true, "note": "This part came late."], to: "")
        model.dismissRecording()
        await model.offerTask?.value
        XCTAssertEqual(model.offer?.note, "This part came late. Recover turns the recording into text in this box.")
    }

    /// An entry has the audio of one recording.
    func testAnotherOneWaitsUntilTheTextOfTheFirstIsSentOrDiscarded() async {
        leftBehind("")
        status("completed", "Spoken.")
        let model = await open()
        model.takeRecording()
        server.add(["session_id": "s1", "interrupted": ["id": 9, "session_id": "s2", "note": "This part came late."]], to: "")
        await model.offerTask?.value
        XCTAssertEqual(model.streamingSessionId, "s1")
        XCTAssertNil(model.offer)
        model.discardDraft()
        XCTAssertEqual(model.offer?.note, "This part came late. Recover turns the recording into text in this box.")
    }

    /// The newest text beside a recording can be that of another one, which is all text already.
    func testTheTextOfAnotherRecordingIsHeldAsThatRecordingsText() async {
        server[""] = Row(content: "Spok")
        server.add(["session_id": "s2", "has_stored_chunks": true, "older_draft":
                    ["id": 4, "content": "Spoken before.", "session_id": "s1", "note": "This part came late.",
                     "privacy_level": "private"]], to: "")
        server.answer(sendIt, 201, #"{"id":20}"#)
        let model = await open()
        XCTAssertEqual(model.content, "Spoken before.")
        XCTAssertEqual(model.recordingNote, "This part came late.")
        XCTAssertEqual(shown(model), "private chat")
        XCTAssertNil(model.offer, "an entry has the audio of one recording")
        await model.submit()
        XCTAssertTrue(calls.contains(sendIt))
        XCTAssertNotNil(model.offer)
    }

    // MARK: A typed text and a recording in one place (#1027)

    /// Typed, then dictated, and the app was ended before Stop.
    private func typedAndLeftBehind(recordingIsNewer: Bool) {
        if recordingIsNewer {
            server[""] = Row(content: "Spok", privacy: "private")
            server.add(["session_id": "s1", "has_stored_chunks": true, "older_draft":
                        ["id": 4, "content": "Typed.", "updated_at": "2026-12-24T09:00:00Z", "ai_usage": "none"]], to: "")
        } else {
            server[""] = Row(content: "Typed.", aiUsage: "none")
            server.add(["interrupted": ["id": 8, "session_id": "s1", "chunk_count": 2, "privacy_level": "private"]], to: "")
        }
        server.answer(ask, 200, "{}")
        server.answer(discard, 200, "{}")
        server.answer(choice, 200, "{}")
        status("completed", "Spoken.")
    }

    /// Whichever of the two is newer.
    func testTheTextStandsInTheBoxAndTheRecordingIsOffered() async {
        for recordingIsNewer in [true, false] {
            typedAndLeftBehind(recordingIsNewer: recordingIsNewer)
            let model = await open()
            XCTAssertEqual(model.content, "Typed.")
            XCTAssertEqual(shown(model), "public none", "chosen for it")
            XCTAssertEqual(model.offer?.goOn, "Recover")

            await recover(model)
            XCTAssertEqual(model.content, "Typed.\n\nSpoken.")
            XCTAssertEqual(model.streamingSessionId, "s1")
            XCTAssertEqual(shown(model), "private none", "the stricter of the two")
            await app.recordingSettings.arrived()
            let sent = body(of: choice)
            XCTAssertNil(sent?["privacy_level"])
            XCTAssertEqual(sent?["ai_usage"] as? String, "none", "chosen for the entry the two become")
        }
    }

    func testDiscardAtTheOfferLeavesTheTextInTheBox() async {
        for recordingIsNewer in [true, false] {
            typedAndLeftBehind(recordingIsNewer: recordingIsNewer)
            let model = await open()
            type("Typed. And more.", in: model)
            server[""] = Row(content: "Typed.", aiUsage: "none")
            server.add([:], to: "")
            model.dismissRecording()
            await model.offerTask?.value
            XCTAssertNil(model.offer)
            XCTAssertEqual(model.content, "Typed. And more.")
            XCTAssertEqual(shown(model), "public none")
        }
        XCTAssertFalse(calls.contains("DELETE /api/drafts/"))
    }

    func testTheStricterOfTheTwoSettingsHolds() {
        let some = ChosenSettings(privacy: .circles, aiUsage: .train)
        for (other, holds) in [
            (ChosenSettings(privacy: .private, aiUsage: .chat), ChosenSettings(privacy: .private, aiUsage: .chat)),
            (ChosenSettings(privacy: .public, aiUsage: .off), ChosenSettings(privacy: .circles, aiUsage: .off)),
            (some, some), (ChosenSettings(), some), (ChosenSettings(aiUsage: .chat), ChosenSettings(privacy: .circles, aiUsage: .chat)),
        ] {
            XCTAssertEqual(some.strictest(with: other), holds)
            XCTAssertEqual(other.strictest(with: some), holds)
        }
        XCTAssertEqual(some.strictest(with: nil), some)
    }

    /// Only then: a draft the server answers to a form without a name is that form's to go on in and to delete.
    func testTheFormNamesItselfOnlyToAskWhatLiesUnderARecording() async {
        /// The questions for the draft so far, and how many of them named the form.
        func asked() -> [Int] {
            let asked = StubURLProtocol.requests.filter { $0.httpMethod == "GET" && $0.url?.path(percentEncoded: true) == "/api/drafts/" }
            return [asked.count, asked.filter { $0.url?.query()?.contains("form_key=") == true }.count]
        }
        server[""] = Row(content: "Typed.")
        _ = await open()
        XCTAssertEqual(asked(), [1, 0])
        typedAndLeftBehind(recordingIsNewer: false)
        _ = await open()
        XCTAssertEqual(asked(), [2, 0])
        typedAndLeftBehind(recordingIsNewer: true)
        let model = await open()
        XCTAssertEqual(asked(), [4, 1])
        type("Typed. And more.", in: model)
        await model.drafts.flush()
        model.discardDraft()
        await model.drafts.delete()
        let others = StubURLProtocol.requests.filter { $0.httpMethod != "GET" }
        XCTAssertFalse(others.isEmpty)
        XCTAssertFalse(others.contains { $0.url?.query()?.contains("form_key") == true })
        XCTAssertNil(body(of: "POST /api/drafts/")?["form_key"])
    }

    // MARK: The text doesn't come

    func testTheBoxIsAsBeforeAndTheRecordingIsOfferedAgain() async {
        leftBehind()
        server.answer(choice, 200, "{}")
        let model = await open()
        type("Typed.", in: model)
        model.chooseAIUsage(.off)
        for (code, body, words) in [(503, "{}", "The recording couldn't be turned into text. Please try again."),
                                    (402, #"{"error":"monthly_spend_limit_reached","message":"No more this month."}"#,
                                     "No more this month.")] {
            server.answer(ask, code, body)
            await recover(model)
            XCTAssertEqual(model.offerProblem, words)
            XCTAssertEqual(model.content, "Typed.")
            XCTAssertNotNil(model.offer)
            XCTAssertNil(model.streamingSessionId)
        }
        await app.recordingSettings.arrived()
        XCTAssertFalse(calls.contains(choice), "chosen for the typed text")
        // The recording's own draft has none of it.
        leftBehind()
        status("completed", "Spoken.")
        await recover(model)
        XCTAssertEqual(model.content, "Typed.\n\nSpoken.")
        XCTAssertNil(model.offerProblem)
        await app.recordingSettings.arrived()
        XCTAssertEqual(body(of: choice)?["ai_usage"] as? String, "none", "both become one entry")
    }

    func testARecordingTheFormDoesNotGetIsNotOfferedAgain() async {
        let answers: [(Int, String, String)] = [
            (409, "session_live", LeftRecording.goesOn), (404, "session_not_found", LeftRecording.ended),
            (400, "session_not_active", LeftRecording.ended), (404, "", LeftRecording.ended),
            (409, "recording_held", "Open Voice to continue or discard this recording."),
        ]
        for (code, why, words) in answers {
            leftBehind()
            let model = await open()
            type("Typed.", in: model)
            server.answer(ask, code, #"{"error":"no","code":"\#(why)"}"#)
            gone()
            await recover(model)
            XCTAssertEqual(model.offerProblem, words, why)
            XCTAssertEqual(model.content, "Typed.", why)
            XCTAssertNil(model.offer, why)
        }
    }

    /// Resumed on the device it came from, while this form waits for its text.
    func testSomebodyGoesOnRecordingIt() async {
        leftBehind("")
        status("finalizing", "One.")
        let model = await open()
        type("Typed.", in: model)
        model.takeRecording()
        await wait("the text so far") { model.content == "Typed.\n\nOne." }
        gone()
        status("recording", "One.", more: #","live":true"#)
        await model.offerTask?.value
        XCTAssertEqual(model.content, "Typed.")
        XCTAssertEqual(model.offerProblem, LeftRecording.goesOn)
        XCTAssertNil(model.streamingSessionId)
    }

    /// Only an answer says that nothing is new.
    func testAFormGivesUpOnlyWhenTheServerHasNothingNewForFiveMinutes() async throws {
        let recording = try decode(InterruptedDraft.self, #"{"id":3,"session_id":"s1"}"#)
        var time = Date()
        var looks = 0
        var last = 0
        let left = LeftRecording(api: app.api, uploader: app.audio.uploader, lookAgainAfter: 0.01, now: { time })
        // A minute passes with each look.
        func text(until over: @escaping () -> Bool = { false }) async -> LeftRecording.Outcome {
            looks = 0
            return await left.text(of: recording, accepted: {}, onSettings: { _ in }, onText: { _ in }, isOver: {
                looks += 1
                time += 30
                return looks > 60 || over()
            })
        }
        server.answer(ask, 200, "{}")
        status("finalizing", "One.")
        let given = await text()
        XCTAssertEqual(given, .stays("The text of this recording isn't ready yet. Please try again in a few minutes."))
        XCTAssertEqual(looks, 12, "asked before and after each answer")

        // Something new each time.
        let going = await text(until: { [server] in
            last += 1
            server?.answer("GET /api/drafts/streaming/s1/status", 200,
                           #"{"session_id":"s1","streaming_status":"finalizing","content":"One.","completed_chunks":\#(last),"chunks":[]}"#)
            return false
        })
        XCTAssertEqual(going, .formGone)
        XCTAssertGreaterThan(looks, 60)

        // No answer at all.
        server.answer(look, 503)
        let offline = await text()
        XCTAssertEqual(offline, .formGone)
        XCTAssertGreaterThan(looks, 60)
    }

    func testAFormThatIsClosedAsksNothingMore() async {
        leftBehind("")
        status("finalizing", "One.")
        var model: NodeFormModel? = await open()
        weak var closed = model
        model?.takeRecording()
        await wait("looks") { calls.filter { $0 == look }.count > 1 }
        model = nil
        await wait("gone") { closed == nil }
        try? await Task.sleep(nanoseconds: 100_000_000)
        let asked = calls.count
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(calls.count, asked)
        XCTAssertFalse(calls.contains(discard), "it is offered again")
    }

    // MARK: What this phone has of it

    func testAudioStillOnThisPhoneIsSentBeforeItsTextIsAsked() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("left-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let uploader = ChunkUploader(root: root, useBackgroundSession: false)
        app.audio.uploader = uploader
        uploader.delay = { _ in 0.001 }
        uploader.release = { _ in true }
        var online = false
        var arrived = 0
        uploader.transport = { [unowned self] request, _ in
            guard online else { throw URLError(.notConnectedToInternet) }
            XCTAssertFalse(calls.contains(ask))
            arrived += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s1", uploadURL: URL(string: "http://test/s1/audio-chunk")!)
        for number in 0..<2 {
            uploader.enqueue(sessionId: "s1", chunk: RecordedChunk(index: number, data: Data(repeating: 1, count: 40), duration: 15))
        }
        _ = await uploader.settle(sessionId: "s1")
        leftBehind("")
        status("completed", "Spoken.")
        let model = await open()
        await recover(model)
        XCTAssertEqual(model.offerProblem, LeftRecording.textFailed)
        XCTAssertNotNil(model.offer)
        XCTAssertFalse(calls.contains(ask))

        online = true
        await recover(model)
        XCTAssertEqual(arrived, 2)
        XCTAssertEqual(model.content, "Spoken.")
    }

    func testARecordingThisPhoneStillSendsIsNotOffered() async {
        VoiceRecorder.finishing.insert("s1")
        leftBehind()
        let model = await open()
        XCTAssertNil(model.offer)
        XCTAssertEqual(model.content, "")
    }

    // MARK: Its text is in the box already

    func testTheTextOfARecordingThatEndedIsSentWithItsAudio() async {
        let note = "This part of a recording reached Loore after it had ended."
        server[""] = Row(content: "Spoken.", privacy: "private")
        server.add(["session_id": "s1", "note": note], to: "")
        server.answer(sendIt, 201, #"{"id":20}"#)
        let model = await open()
        XCTAssertEqual(model.content, "Spoken.")
        XCTAssertEqual(model.recordingNote, note)
        XCTAssertNil(model.offer)
        await model.submit()
        XCTAssertEqual(body(of: sendIt)?["content"] as? String, "Spoken.")
        XCTAssertEqual(body(of: sendIt)?["privacy_level"] as? String, "private")
        XCTAssertNil(model.recordingNote)
        XCTAssertNil(model.streamingSessionId)
    }

    /// Sent or discarded elsewhere; or an older server answers so for one that nobody ended.
    func testATextWhoseRecordingIsGoneIsSentAsTypedNext() async {
        for (code, body, lets) in [(404, #"{"error":"Streaming session not found"}"#, true),
                                   (400, #"{"error":"Streaming session is not complete"}"#, true),
                                   (409, #"{"error":"no","code":"quota"}"#, false), (503, "{}", false)] {
            server[""] = Row(content: "Spoken.")
            server.add(["session_id": "s1"], to: "")
            server.answer(sendIt, code, body)
            let model = await open()
            await model.submit()
            XCTAssertNotNil(model.error, "\(code)")
            XCTAssertEqual(model.content, "Spoken.")
            XCTAssertEqual(model.streamingSessionId, lets ? nil : "s1", "\(code)")
            guard lets else { continue }
            await model.submit()
            XCTAssertNil(model.error, "\(code)")
            XCTAssertEqual(self.body(of: "POST /api/textmode/start")?["content"] as? String, "Spoken.")
        }
    }

    func testDiscardDraftTakesTheNoteAndTheProblemAway() async {
        server[""] = Row(content: "Spoken.")
        server.add(["session_id": "s1", "note": "This part came late."], to: "")
        let model = await open()
        model.discardDraft()
        XCTAssertNil(model.recordingNote)
        XCTAssertNil(model.streamingSessionId)
        await wait("deleted") { server[""] == nil }

        leftBehind("")
        status("completed", "")
        let other = await open()
        await recover(other)
        XCTAssertNotNil(other.offerProblem)
        other.discardDraft()
        XCTAssertNil(other.offerProblem)
        XCTAssertNil(other.streamingSessionId)
    }

    /// An entry has the text of one recording: a file chosen instead is what goes.
    func testAChosenFileGoesInPlaceOfTheRecordingsText() async throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("left-\(UUID().uuidString).m4a")
        try Data(repeating: 1, count: 2_048).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        server[""] = Row(content: "Spoken.")
        server.add(["session_id": "s1"], to: "")
        server.answer("GET /api/nodes/20/transcription-status", 200, #"{"status":"completed","progress":100,"node_id":20}"#)
        let model = await open()
        model.pickFile(file)
        await model.submit()
        XCTAssertFalse(calls.contains(sendIt))
        XCTAssertTrue(calls.contains("POST /api/nodes/"))
    }

    // MARK: While a dictation runs

    func testWhatIsTypedDuringADictationStays() async {
        let model = await open()
        type("Typed before.", in: model)
        model.dictationStarted()
        model.dictationSession("s1")
        model.dictationTranscript("One.")
        XCTAssertEqual(model.content, "Typed before.\n\nOne.")
        type("Typed before.\n\nOne, corrected.", in: model)
        model.dictationTranscript("One.\n\nTwo.")
        XCTAssertEqual(model.content, "Typed before.\n\nOne, corrected.\n\nTwo.")
        model.dictationFinished(sessionId: "s1", transcript: "One.\n\nTwo.\n\nThree.")
        XCTAssertEqual(model.content, "Typed before.\n\nOne, corrected.\n\nTwo.\n\nThree.")
        XCTAssertNil(model.recordingNote)
        await model.drafts.suspend()
        XCTAssertEqual(server[""]?.content, model.content)
    }

    /// A part whose text was made late, and its place in the text was changed.
    func testTheFormSaysWhenLateWordsAreAtTheEnd() async {
        let model = await open()
        for ends in [false, true] {
            model.dictationStarted()
            XCTAssertNil(model.recordingNote, "it was of the last one")
            model.dictationSession("s1")
            model.dictationTranscript("One.\n\nThree.")
            type("Another text.", in: model)
            if !ends { model.dictationTranscript("One.\n\nTwo.\n\nThree.") }
            model.dictationFinished(sessionId: "s1", transcript: "One.\n\nTwo.\n\nThree.")
            XCTAssertEqual(model.content, "Another text.\n\nTwo.")
            XCTAssertEqual(model.recordingNote, "Some of what you said became text later. It is at the end, because you "
                           + "had changed the text where it belongs.")
            model.discardDraft()
            XCTAssertNil(model.recordingNote)
        }
    }

    // MARK: The words of a dictation keep its settings

    private let reply = NodeFormConfig(parentId: 7)

    /// A reply under a private entry of one's own at Chat, dictated so far.
    private func dictatedReply(_ words: String) async -> NodeFormModel {
        server.set(["privacy_level": "private", "ai_usage": "chat"], of: 7)
        server.answer(choice, 200, "{}")
        let model = await open(reply)
        model.dictationStarted()
        model.dictationSession("s1")
        model.dictationTranscript(words)
        return model
    }

    /// The entry above is made public, at Train.
    private func openTheEntryAbove(_ model: NodeFormModel) async {
        server.set(["privacy_level": "public", "ai_usage": "train"], of: 7)
        model.parentPrivacyChanged(.public)
        await model.parentAIUsageChanged(.train)
    }

    func testTheyKeepThemWhenTheEntryAboveIsMadePublic() async {
        let model = await dictatedReply("Spoken.")
        XCTAssertEqual(shown(model), "private chat")
        await openTheEntryAbove(model)
        XCTAssertEqual(shown(model), "private chat")
        type("Spoken. And typed.", in: model)
        await model.drafts.flush()
        XCTAssertEqual(server["parent_id=7"], Row(content: "Spoken. And typed.", privacy: "private", aiUsage: "chat"),
                       "each save names both")
        model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
        XCTAssertEqual(shown(model), "private chat")

        // Opened again later: its draft says so. And one that was saved without them has what the thread has then.
        let again = await open(reply)
        XCTAssertEqual(shown(again), "private chat")
        server.set(["privacy_level": "private", "ai_usage": "chat"], of: 7)
        server["parent_id=7"] = Row(content: "Spoken.")
        server.add(["session_id": "s1"], to: "parent_id=7")
        let other = await open(reply)
        await openTheEntryAbove(other)
        XCTAssertEqual(shown(other), "private chat")
    }

    /// A choice made since the recording began is for its words too, whatever it is.
    func testAChoiceSinceItBeganCounts() async {
        for before in [true, false] {
            let model = await dictatedReply(before ? "" : "Spoken.")
            model.choosePrivacy(.public)
            model.dictationTranscript("Spoken.")
            XCTAssertEqual(shown(model), "public chat")
            model.dictationFinished(sessionId: "s1", transcript: "Spoken.\n\nAnd more.")
            XCTAssertEqual(shown(model), "public chat")
            await model.drafts.flush()
            XCTAssertEqual(server["parent_id=7"], Row(content: "Spoken.\n\nAnd more.", privacy: "public", aiUsage: "chat"))
            model.discardDraft()
            await model.drafts.delete()
        }
    }

    /// Before the first words, and when none are left and none will come.
    func testWithoutWordsOfItTheFormHasItsOwn() async {
        let model = await dictatedReply("")
        type("Typed.", in: model)
        await openTheEntryAbove(model)
        XCTAssertEqual(shown(model), "public train")
        await model.drafts.flush()
        XCTAssertEqual(server["parent_id=7"], Row(content: "Typed."))

        model.dictationTranscript("Spoken.")
        XCTAssertEqual(model.content, "Typed.\n\nSpoken.")
        XCTAssertEqual(shown(model), "private chat", "what it was spoken under")
        model.discardDraft()
        await model.drafts.delete()
        XCTAssertEqual(shown(model), "public train")
        model.dictationTranscript("Spoken.\n\nAnd more.")
        XCTAssertEqual(model.content, "Spoken.\n\nAnd more.", "all of it")
        XCTAssertEqual(shown(model), "private chat")
        type("", in: model)
        XCTAssertEqual(shown(model), "private chat", "more is to come")

        type("Spoken.", in: model)
        model.dictationFailed("no", spendCapped: false)
        XCTAssertEqual(shown(model), "private chat")
        await model.drafts.flush()
        XCTAssertEqual(server["parent_id=7"], Row(content: "Spoken.", privacy: "private", aiUsage: "chat"))
        type("", in: model)
        XCTAssertEqual(shown(model), "public train")
        // The draft still has them, and Undo brings them back.
        model.chooseAIUsage(.off)
        await model.drafts.flush()
        XCTAssertEqual(server["parent_id=7"], Row(content: "Spoken.", privacy: "private", aiUsage: "none"))
        type("Spoken.", in: model)
        XCTAssertEqual(shown(model), "private none")
        type("", in: model)
        type("Typed anew.", in: model)
        XCTAssertEqual(shown(model), "public none")
        await model.drafts.flush()
        XCTAssertEqual(server["parent_id=7"], Row(content: "Typed anew.", aiUsage: "none"))
    }

    /// The person sees what will be used, and can change it.
    func testTheSimplifiedFormShowsItsSelectorsForThem() async throws {
        func account(_ privacy: String) throws {
            app.useForTesting(api: app.api, user: try decode(CurrentUser.self, """
            {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":false,
             "default_privacy_level":"\(privacy)","default_ai_usage":"chat","timezone":"UTC"}
            """))
        }
        try account("private")
        let model = await open(WriteNewEntrySheet.config(craftMode: false))
        model.dictationStarted()
        model.dictationTranscript("Spoken.")
        XCTAssertFalse(model.showsSelectors, "it shows what every new entry has")
        try account("public")
        model.followAccountDefaults()
        XCTAssertEqual(shown(model), "private chat")
        XCTAssertTrue(model.showsSelectors)
        XCTAssertNil(model.hiddenPrivacyNotice)
        model.choosePrivacy(.public)
        XCTAssertEqual(shown(model), "public chat")
    }

    func testNothingIsOfferedWhileADictationRunsOrItsTextIsInTheBox() async {
        leftBehind()
        let model = await open()
        model.dictationStarted()
        XCTAssertNil(model.offer)
        model.dictationFailed("no", spendCapped: false)
        XCTAssertNotNil(model.offer)
        model.dictationStarted()
        model.dictationFinished(sessionId: "s2", transcript: "Spoken.")
        XCTAssertNil(model.offer)
        model.discardDraft()
        XCTAssertNotNil(model.offer)
    }

    // MARK: The answers

    func testADraftSaysWhichRecordingWaitsInItsPlace() throws {
        let waiting = try decode(Draft.self, #"{"id":5,"content":"So far.","session_id":"s1","has_stored_chunks":true,"chunk_count":2,"privacy_level":"private"}"#)
        XCTAssertTrue(waiting.isUnfinishedRecording)
        XCTAssertEqual(waiting.recordingOnOffer?.sessionId, "s1")
        XCTAssertEqual(waiting.recordingOnOffer?.chosen, ChosenSettings(privacy: .private))
        XCTAssertEqual(waiting.recordingOnOffer?.liveElsewhere, false)

        let ended = try decode(Draft.self, #"{"id":5,"content":"All of it.","session_id":"s1"}"#)
        XCTAssertFalse(ended.isUnfinishedRecording)
        XCTAssertNil(ended.recordingOnOffer)

        let typed = try decode(Draft.self, #"{"id":5,"content":"Typed.","live_elsewhere":{"id":3,"session_id":"s2","chunk_count":4}}"#)
        XCTAssertFalse(typed.isUnfinishedRecording)
        XCTAssertEqual(typed.recordingOnOffer?.sessionId, "s2")
        XCTAssertEqual(typed.recordingOnOffer?.liveElsewhere, true)

        let both = try decode(Draft.self, #"{"id":5,"content":"Typed.","interrupted":{"id":3,"session_id":"s1"},"live_elsewhere":{"id":4,"session_id":"s2"}}"#)
        XCTAssertFalse(both.isUnfinishedRecording)
        XCTAssertEqual(both.recordingOnOffer?.sessionId, "s1", "the one that nobody holds first")
        XCTAssertEqual(both.recordingOnOffer?.liveElsewhere, false)
    }

    func testATypedDraftIsShownBesideARecordingHeldElsewhere() async {
        server[""] = Row(content: "Typed.")
        server.add(["live_elsewhere": ["id": 3, "session_id": "s1", "chunk_count": 4]], to: "")
        let model = await open()
        XCTAssertEqual(model.content, "Typed.")
        XCTAssertNil(model.streamingSessionId)
        XCTAssertEqual(model.offer?.goOn, "Continue here")
    }
}
