import XCTest
@testable import Loore

// Save a link on the References screen (web `SaveLinkField.test.js`): the
// answer, what each outcome shows, the link in pasted text, refusals, the
// request, and the line on a reference saved without its text.

final class SaveLinkModelTests: XCTestCase {
    private let itemJSON = #"{"id":9,"source":"web_clip","external_id":"a","title":"The essay","preview":"Text","url":"https://example.com/essay","has_tts":false,"surfaced_count":0}"#

    func testTheAnswerDecodes() throws {
        let answer = try decode(SaveLinkAnswer.self, #"{"created":true,"id":9,"source":"web_clip","title":"The essay","truncated":false,"text_missing":true,"reason":"too_short","item":\#(itemJSON)}"#)
        XCTAssertTrue(answer.created)
        XCTAssertFalse(answer.updated)
        XCTAssertEqual(answer.id, 9)
        XCTAssertTrue(answer.textMissing)
        XCTAssertEqual(answer.reason, "too_short")
        XCTAssertEqual(answer.item?.title, "The essay")
        // What a clipper token gets: no id, no item.
        let bare = try decode(SaveLinkAnswer.self, #"{"created":false,"updated":false,"source":"web_clip","truncated":false,"text_missing":false}"#)
        XCTAssertNil(bare.id)
        XCTAssertNil(bare.item)
    }

    func testEachOutcomeAndWhatItSays() throws {
        let saved = try decode(SaveLinkAnswer.self, #"{"created":true,"id":9,"text_missing":false,"item":\#(itemJSON)}"#)
        let outcome = SaveLinkModel.outcome(of: saved)
        guard case .saved(let item) = outcome else { return XCTFail("\(outcome)") }
        XCTAssertEqual(item?.id, 9)
        XCTAssertEqual(outcome.toast?.text, "Saved")

        let unread = try decode(SaveLinkAnswer.self, #"{"created":true,"id":9,"source":"web_clip","text_missing":true}"#)
        XCTAssertEqual(SaveLinkModel.outcome(of: unread), .savedWithoutText(nil, tweet: false))
        XCTAssertEqual(SaveLinkModel.outcome(of: unread).toast?.text,
                       "Saved the link. Loore could not read this page; open it to paste the text.")
        let tweet = try decode(SaveLinkAnswer.self, #"{"created":true,"id":9,"source":"twitter_bookmark","text_missing":true}"#)
        XCTAssertEqual(SaveLinkModel.outcome(of: tweet).toast?.text,
                       "Saved the link. Loore could not read this tweet; open it to paste the text.")

        let known = try decode(SaveLinkAnswer.self, #"{"created":false,"updated":false,"id":4,"text_missing":false}"#)
        XCTAssertEqual(SaveLinkModel.outcome(of: known), .alreadySaved(id: 4, item: nil))
        XCTAssertEqual(SaveLinkModel.outcome(of: known).toast?.text, "Already in your references")

        let filled = try decode(SaveLinkAnswer.self, #"{"created":false,"updated":true,"id":4,"text_missing":false}"#)
        XCTAssertEqual(SaveLinkModel.outcome(of: filled), .textFilledIn(id: 4, item: nil))
        XCTAssertEqual(SaveLinkModel.outcome(of: filled).toast?.text, "Saved. The text is in now.")

        let still = try decode(SaveLinkAnswer.self, #"{"created":false,"updated":false,"id":4,"source":"web_clip","text_missing":true}"#)
        XCTAssertEqual(SaveLinkModel.outcome(of: still), .stillWithoutText(id: 4, item: nil, tweet: false))
        XCTAssertEqual(SaveLinkModel.outcome(of: still).toast?.text,
                       "Already in your references. Loore still could not read this page; open it to paste the text.")
        XCTAssertEqual(SaveLinkModel.outcome(of: still).savedBefore?.id, 4)

        XCTAssertNil(SaveLinkOutcome.refused("No.").toast)
        XCTAssertNil(SaveLinkOutcome.refused("No.").savedBefore)
    }

    func testTheLinkInPastedText() {
        XCTAssertEqual(SaveLinkModel.link(fromPasted: "  https://example.com/a?b=1 \n"), "https://example.com/a?b=1")
        XCTAssertEqual(SaveLinkModel.link(fromPasted: "Look at this: https://example.com/essay."), "https://example.com/essay")
        XCTAssertEqual(SaveLinkModel.link(fromPasted: "https://en.wikipedia.org/wiki/Foo_(bar)"),
                       "https://en.wikipedia.org/wiki/Foo_(bar)")
        XCTAssertEqual(SaveLinkModel.link(fromPasted: " example.com/a "), "example.com/a")
    }

    func testARefusalIsTheServersSentence() {
        let notALink = APIError.server(status: 400, body: ServerErrorBody(
            error: "That is not a link. Paste an address that starts with https://.", code: "not_a_link"))
        XCTAssertEqual(SaveLinkModel.refusalMessage(for: notALink),
                       "That is not a link. Paste an address that starts with https://.")
        let cap = APIError.server(status: 429, body: ServerErrorBody(
            error: "You saved many pages today. Please try again tomorrow", code: "too_many_clips"))
        XCTAssertEqual(SaveLinkModel.refusalMessage(for: cap), "You saved many pages today. Please try again tomorrow.")
        let offline = APIError.transport(code: NSURLErrorNotConnectedToInternet, description: "offline")
        XCTAssertEqual(SaveLinkModel.refusalMessage(for: offline), "Loore could not be reached. Try again.")
        XCTAssertEqual(SaveLinkModel.refusalMessage(for: APIError.server(status: 500, body: nil)),
                       "Loore could not be reached. Try again.")
    }

    @MainActor
    func testSaveIsOffUntilThereIsALink() {
        let model = SaveLinkModel()
        XCTAssertFalse(model.canSave)
        model.link = "   "
        XCTAssertFalse(model.canSave)
        model.link = "https://example.com"
        XCTAssertTrue(model.canSave)
    }

    @MainActor
    func testPasteFillsTheFieldWithTheLink() {
        let model = SaveLinkModel()
        model.paste(["Read https://example.com/essay, it is good"])
        XCTAssertEqual(model.link, "https://example.com/essay")
        model.paste([])
        XCTAssertEqual(model.link, "https://example.com/essay")
    }

    /// The first-visit stories (2026-12-14, the web's PR 910): with External
    /// references off, the sheet says that what is saved is kept and when Loore
    /// searches it; only where the switch exists.
    func testTheReferencesOffLineFollowsTheSwitch() throws {
        XCTAssertEqual(SaveLinkCopy.referencesOffBefore + SaveLinkCopy.referencesOffLink + SaveLinkCopy.referencesOffAfter,
                       "External references are off. What you save here is kept, and Loore searches and quotes it "
                       + "only after you turn them on in Account.")
        let off = try decode(CurrentUser.self,
                             #"{"id": 1, "external_content_available": true, "external_content_enabled": false}"#)
        XCTAssertTrue(SaveLinkCopy.referencesOff(off))
        let on = try decode(CurrentUser.self,
                            #"{"id": 1, "external_content_available": true, "external_content_enabled": true}"#)
        XCTAssertFalse(SaveLinkCopy.referencesOff(on))
        let noSwitch = try decode(CurrentUser.self,
                                  #"{"id": 1, "external_content_available": false, "external_content_enabled": false}"#)
        XCTAssertFalse(SaveLinkCopy.referencesOff(noSwitch), "no switch on this server: nothing to turn on")
        XCTAssertFalse(SaveLinkCopy.referencesOff(nil))
    }
}

@MainActor
final class SaveLinkRequestTests: StubbedAppTestCase {
    func testSaveSendsTheLinkAndEmptiesTheField() async throws {
        StubURLProtocol.install { _ in
            .json(201, #"{"created":true,"id":9,"source":"web_clip","title":"The essay","truncated":false,"text_missing":false,"item":{"id":9,"source":"web_clip","title":"The essay","preview":"Text","has_tts":false,"surfaced_count":0}}"#)
        }
        let model = SaveLinkModel(link: "  https://example.com/essay ")
        let outcome = await model.save(api: app.api)
        XCTAssertEqual(calls, ["POST /api/external/save-link"])
        XCTAssertEqual(body(of: "POST /api/external/save-link")?["url"] as? String, "https://example.com/essay")
        guard case .saved(let item)? = outcome else { return XCTFail("\(String(describing: outcome))") }
        XCTAssertEqual(item?.title, "The essay")
        XCTAssertEqual(model.link, "")
        XCTAssertFalse(model.saving)
        XCTAssertNil(model.refusal)
    }

    func testARefusalKeepsTheLinkUntilItChanges() async {
        StubURLProtocol.install { _ in
            .json(400, #"{"error":"Loore could not open that address as a public web page. Check the link.","code":"not_public"}"#)
        }
        let model = SaveLinkModel(link: "http://10.0.0.1/admin")
        let outcome = await model.save(api: app.api)
        XCTAssertEqual(outcome, .refused("Loore could not open that address as a public web page. Check the link."))
        XCTAssertEqual(model.refusal, "Loore could not open that address as a public web page. Check the link.")
        XCTAssertEqual(model.link, "http://10.0.0.1/admin")
        model.link = "https://example.com/"
        XCTAssertNil(model.refusal)
    }

    func testNothingIsSentWithoutALink() async {
        let model = SaveLinkModel(link: " ")
        let outcome = await model.save(api: app.api)
        XCTAssertNil(outcome)
        XCTAssertEqual(calls, [])
    }
}

final class ReferenceTextMissingTests: XCTestCase {
    func testOnlyALoadedEmptyTextIsMissing() throws {
        let empty = try decode(ExternalItem.self, #"{"id":1,"source":"web_clip","title":"A paid article","preview":"","url":"https://example.com/a","content":"","has_tts":false,"surfaced_count":0}"#)
        XCTAssertTrue(ReferenceDetailView.textMissing(empty))
        // A list row has no text loaded: nothing is missing.
        let row = try decode(ExternalItem.self, #"{"id":2,"source":"web_clip","title":"T","preview":"p","url":"https://example.com/a","has_tts":false,"surfaced_count":0}"#)
        XCTAssertFalse(ReferenceDetailView.textMissing(row))
        let full = try decode(ExternalItem.self, #"{"id":3,"source":"web_clip","title":"T","preview":"p","content":"Text.","has_tts":false,"surfaced_count":0}"#)
        XCTAssertFalse(ReferenceDetailView.textMissing(full))
        // A video's stored text is its description, behind its toggle.
        let video = try decode(ExternalItem.self, #"{"id":4,"source":"web_clip","title":"A talk","preview":"","url":"https://www.youtube.com/watch?v=dQw4w9WgXcQ","content":"","has_tts":false,"surfaced_count":0}"#)
        XCTAssertFalse(ReferenceDetailView.textMissing(video))
        // No speaker on a reference without text.
        XCTAssertFalse(ReferenceDetailView.showsBylineRow(empty, voiceMode: true))
        XCTAssertEqual(SaveLinkCopy.textMissingNote(tweet: false), "Loore could not read this page.")
        XCTAssertEqual(SaveLinkCopy.textMissingNote(tweet: true), "Loore could not read this tweet.")
    }
}
