import XCTest
import SwiftUI
@testable import Loore

// The "+" of References and the Log (Peter, 2026-12-11): "There should be a plus
// instead, which would pop up a modal with the input field and save button that
// is now at the top of the page. When Log is opened instead of references, there
// should be the same looking plus icon, which would do what the Write new entry in
// the kebab menu does now." For everyone; with craft mode off "a simplified view
// without the privacy, ai usage, agentic reply, and auto-generate … The choices
// should be prefilled as they are prefilled now".

private let savedJSON = """
{"created":true,"id":9,"source":"web_clip","title":"The essay","text_missing":false,
 "item":{"id":9,"source":"web_clip","title":"The essay","preview":"Text","has_tts":false,"surfaced_count":0}}
"""
private let alreadyJSON = """
{"created":false,"updated":false,"id":4,"source":"web_clip","text_missing":false,
 "item":{"id":4,"source":"web_clip","title":"Saved before, as it is now","preview":"Text","has_tts":false,"surfaced_count":0}}
"""
private let refusedJSON = #"{"error":"Loore could not open that address as a public web page. Check the link.","code":"not_public"}"#

private func item(_ id: Int, _ title: String) throws -> ExternalItem {
    try decode(ExternalItem.self, #"{"id":\#(id),"source":"web_clip","title":"\#(title)","preview":"p","has_tts":false,"surfaced_count":0}"#)
}

/// The References "+" sheet: open, save, close, and what the list does after.
@MainActor
final class SaveReferenceSheetTests: StubbedAppTestCase {
    func testThePlusOpensTheSheetWithALinkTypedEarlierStillInIt() {
        let model = SaveLinkModel()
        XCTAssertFalse(model.sheetOpen)
        model.openSheet()
        XCTAssertTrue(model.sheetOpen)
        model.link = "https://example.com/half-typed"
        model.sheetOpen = false   // swiped down, nothing saved
        XCTAssertNil(model.sheetDismissed(), "closing without a save shows nothing")
        model.openSheet()
        XCTAssertEqual(model.link, "https://example.com/half-typed")
    }

    func testASaveClosesTheSheetAndTheNewCardGoesOnTop() async throws {
        StubURLProtocol.install { _ in .json(201, savedJSON) }
        let model = SaveLinkModel()
        model.openSheet()
        model.link = " https://example.com/essay "
        let atOnce = await model.saveFromSheet(api: app.api)
        XCTAssertNil(atOnce, "it waits for the sheet to close")
        XCTAssertEqual(calls, ["POST /api/external/save-link"])
        XCTAssertEqual(body(of: "POST /api/external/save-link")?["url"] as? String, "https://example.com/essay")
        XCTAssertFalse(model.sheetOpen)
        XCTAssertEqual(model.link, "")

        // The sheet has closed: the toast and the list.
        let outcome = try XCTUnwrap(model.sheetDismissed())
        XCTAssertNil(model.sheetDismissed(), "shown once")
        XCTAssertEqual(outcome.toast?.text, "Saved")
        var items = [try item(3, "Older"), try item(2, "Oldest")]
        let followUp = outcome.apply(to: &items)
        XCTAssertEqual(followUp, .reveal(9))
        XCTAssertEqual(items.map(\.id), [9, 3, 2])
        XCTAssertEqual(items.first?.title, "The essay")
    }

    /// "Already in your references" is said on the References screen, after the
    /// sheet has gone (a toast under the sheet would not be seen), and the card
    /// is scrolled to, or opened when the loaded pages do not hold it.
    func testAlreadySavedClosesTheSheetAndItsWordsWaitForTheScreen() async throws {
        StubURLProtocol.install { _ in .json(200, alreadyJSON) }
        let model = SaveLinkModel()
        model.openSheet()
        model.link = "https://example.com/known"
        await model.saveFromSheet(api: app.api)
        XCTAssertFalse(model.sheetOpen)
        XCTAssertEqual(model.pendingOutcome?.toast?.text, "Already in your references")

        let outcome = try XCTUnwrap(model.sheetDismissed())
        var listed = [try item(9, "New"), try item(4, "Saved before")]
        let whenListed = outcome.apply(to: &listed)
        XCTAssertEqual(whenListed, .scrollTo(4))
        XCTAssertEqual(listed.map(\.id), [9, 4], "it keeps its place")
        XCTAssertEqual(listed[1].title, "Saved before, as it is now")
        var notLoaded = [try item(9, "New")]
        let whenNotLoaded = outcome.apply(to: &notLoaded)
        XCTAssertEqual(whenNotLoaded, .open(4))
        XCTAssertEqual(notLoaded.map(\.id), [9])
    }

    func testARefusalKeepsTheSheetOpenWithItsSentenceAndTheLink() async {
        StubURLProtocol.install { _ in .json(400, refusedJSON) }
        let model = SaveLinkModel()
        model.openSheet()
        model.link = "http://10.0.0.1/admin"
        await model.saveFromSheet(api: app.api)
        XCTAssertTrue(model.sheetOpen)
        XCTAssertEqual(model.refusal, "Loore could not open that address as a public web page. Check the link.")
        XCTAssertEqual(model.link, "http://10.0.0.1/admin")
        XCTAssertNil(model.pendingOutcome)
    }

    /// Swiped away (or ×) while Loore was answering: the sheet's close came
    /// first and found nothing, so the save's own answer is shown at once.
    func testASheetClosedBeforeTheAnswerStillShowsWhatTheSaveCameTo() async throws {
        StubURLProtocol.install { _ in .json(200, alreadyJSON) }
        let model = SaveLinkModel(link: "https://example.com/known")
        model.openSheet()
        let save = Task { await model.saveFromSheet(api: app.api) }
        model.sheetOpen = false
        XCTAssertNil(model.sheetDismissed(), "nothing yet")
        let atOnce = await save.value
        XCTAssertEqual(atOnce?.toast?.text, "Already in your references")
        XCTAssertNil(model.pendingOutcome, "not shown twice")
    }

    /// A refusal that comes after the sheet was closed reaches the person as a
    /// toast on References (the web's words); with the sheet open it stays
    /// under the field only.
    func testARefusalAfterTheSheetWasClosedIsHandedToTheScreen() async {
        StubURLProtocol.install { _ in .json(400, #"{"error":"You saved 60 links this hour.","code":"too_many_links"}"#) }
        let model = SaveLinkModel(link: "https://example.com/one-more")
        model.openSheet()
        let save = Task { await model.saveFromSheet(api: app.api) }
        model.sheetOpen = false
        XCTAssertNil(model.sheetDismissed())
        let atOnce = await save.value
        XCTAssertEqual(atOnce, .refused("You saved 60 links this hour."))
        XCTAssertEqual(SaveLinkCopy.notSaved("You saved 60 links this hour."),
                       "Could not save the link. You saved 60 links this hour.")
        XCTAssertEqual(model.refusal, "You saved 60 links this hour.", "and under the field when it opens again")
    }

    func testLooreUnreachableKeepsTheSheetOpen() async {
        StubURLProtocol.install { _ in StubResponse(status: 200, chunks: [], failWith: URLError(.notConnectedToInternet)) }
        let model = SaveLinkModel(link: "https://example.com")
        model.openSheet()
        await model.saveFromSheet(api: app.api)
        XCTAssertTrue(model.sheetOpen)
        XCTAssertEqual(model.refusal, "Loore could not be reached. Try again.")
    }

    func testNothingToSaveSendsNothingAndKeepsTheSheet() async {
        let model = SaveLinkModel(link: "   ")
        model.openSheet()
        await model.saveFromSheet(api: app.api)
        XCTAssertTrue(calls.isEmpty)
        XCTAssertTrue(model.sheetOpen)
    }

    func testTheOtherOutcomesOfTheList() throws {
        var items = [try item(3, "Older")]
        func step(_ outcome: SaveLinkOutcome) -> SaveLinkFollowUp { outcome.apply(to: &items) }
        XCTAssertEqual(step(.saved(nil)), .reload(reveal: nil), "no item in the answer")
        let unread = try item(7, "Unread")
        XCTAssertEqual(step(.savedWithoutText(unread, tweet: false)), .reveal(7))
        XCTAssertEqual(items.map(\.id), [7, 3])
        let filled = try item(3, "Now with text")
        XCTAssertEqual(step(.textFilledIn(id: 3, item: filled)), .scrollTo(3))
        XCTAssertEqual(items[1].title, "Now with text")
        XCTAssertEqual(step(.alreadySaved(id: nil, item: nil)), .none)
        XCTAssertEqual(step(.refused("No.")), .none)
        XCTAssertEqual(items.map(\.id), [7, 3])
    }

    func testTheEmptyScreenSaysHowToAddOne() {
        XCTAssertEqual(ReferencesView.emptyNoteText,
                       "Nothing saved yet. Save a link or a PDF, or add references from other sources.")
        XCTAssertEqual(SaveReferenceSheet.title, "Save a reference", "also the + button's VoiceOver label")
    }
}

/// The Log's "+": Write New Entry, the craft form or the simplified one.
@MainActor
final class WriteNewEntryPlusTests: StubbedAppTestCase {
    /// A person with craft mode off and Default AI usage None.
    static let noneUserJSON = """
    {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":false,
     "preferred_model":"gpt-6-luna","default_privacy_level":"private","default_ai_usage":"none",
     "share_v1_enabled":true,"voice_mode_enabled":true,"timezone":"UTC"}
    """

    private func model(craftMode: Bool) -> NodeFormModel {
        NodeFormModel(config: WriteNewEntrySheet.config(craftMode: craftMode), app: app, defaults: defaults)
    }

    func testCraftOnIsTheFormMoreOpened() {
        let config = WriteNewEntrySheet.config(craftMode: true)
        XCTAssertNil(config.parentId)
        XCTAssertTrue(config.allowAgenticPrompt)
        XCTAssertFalse(config.hidePowerFeatures)
        XCTAssertFalse(config.hideAudioUpload)
        XCTAssertNil(config.placeholder)
        XCTAssertTrue(model(craftMode: true).showsAgenticToggles, "Agentic Reply and Auto-generate shown")
    }

    func testCraftOffHidesTheFourControlsAndNothingElse() {
        let craft = WriteNewEntrySheet.config(craftMode: true)
        let simple = WriteNewEntrySheet.config(craftMode: false)
        XCTAssertTrue(simple.hidePowerFeatures, "Privacy and AI usage hidden")
        XCTAssertFalse(model(craftMode: false).showsAgenticToggles, "Agentic Reply and Auto-generate hidden")
        // Everything else is the craft form's.
        XCTAssertEqual(simple.parentId, craft.parentId)
        XCTAssertEqual(simple.allowAgenticPrompt, craft.allowAgenticPrompt)
        XCTAssertEqual(simple.hideAudioUpload, craft.hideAudioUpload)
        XCTAssertEqual(simple.placeholder, craft.placeholder)
        XCTAssertEqual(simple.compact, craft.compact)
    }

    func testTheLogsPlusFollowsTheAccountsCraftMode() throws {
        XCTAssertTrue(app.capabilities.craftMode)
        XCTAssertFalse(WriteNewEntrySheet.config(craftMode: app.capabilities.craftMode).hidePowerFeatures)
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, Self.noneUserJSON))
        XCTAssertFalse(app.capabilities.craftMode)
        XCTAssertTrue(WriteNewEntrySheet.config(craftMode: app.capabilities.craftMode).hidePowerFeatures)
    }

    /// The hidden controls hold what the craft form starts with, from the same
    /// code: the account's privacy and AI usage (Peter, 2026-12-14: never the
    /// last values used); Agentic Reply and Auto-generate as last set, else on.
    func testTheHiddenValuesAreTheOnesTheCraftFormIsPrefilledWith() throws {
        func same(_ note: String) {
            let craft = model(craftMode: true)
            let simple = model(craftMode: false)
            XCTAssertEqual(simple.privacy, craft.privacy, note)
            XCTAssertEqual(simple.aiUsage, craft.aiUsage, note)
            XCTAssertEqual(simple.useAgenticPrompt, craft.useAgenticPrompt, note)
            XCTAssertEqual(simple.useAutoGenerate, craft.useAutoGenerate, note)
            XCTAssertEqual(simple.autoGenerateOn, craft.autoGenerateOn, note)
        }
        // The account's defaults (private, chat), both toggles on.
        same("fresh device")
        XCTAssertEqual(model(craftMode: false).privacy, .private)
        XCTAssertEqual(model(craftMode: false).aiUsage, .chat)
        XCTAssertTrue(model(craftMode: false).useAgenticPrompt)
        XCTAssertTrue(model(craftMode: false).useAutoGenerate)

        // Values an earlier build stored are not read; the toggles are.
        defaults.set("public", forKey: "loore_last_privacy_level")
        defaults.set("train", forKey: "loore_last_ai_usage")
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(false, forKey: DefaultsKey.autoGenerate)
        same("stored by an earlier build")
        XCTAssertEqual(model(craftMode: true).privacy, .private)
        XCTAssertEqual(model(craftMode: true).aiUsage, .chat)
        XCTAssertFalse(model(craftMode: false).useAgenticPrompt)

        // A person whose Default AI usage is None.
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, Self.noneUserJSON))
        same("Default AI usage None")
        XCTAssertEqual(model(craftMode: false).aiUsage, .off)
    }

    /// Opening the simplified form stores nothing: the hidden values are read, not written.
    func testTheSimplifiedFormLeavesTheStoredChoicesAlone() {
        _ = model(craftMode: false)
        for key in DeviceChoices.retiredKeys + [DefaultsKey.agenticReply, DefaultsKey.autoGenerate] {
            XCTAssertNil(defaults.object(forKey: key), key)
        }
    }

    /// Peter, 2026-12-14: "in the craft mode the visible settings should also be
    /// populated from account defaults, not from last setting used". A choice
    /// made in the craft form is sent with that entry and starts nothing else.
    func testTheCraftFormStartsFromTheAccountsDefaultsNotTheLastChoice() async throws {
        installRoutes()
        let first = model(craftMode: true)
        first.choosePrivacy(.public)
        first.chooseAIUsage(.train)
        first.content = "hello"
        await first.submit()
        XCTAssertEqual(StubURLProtocol.requests.compactMap { request -> String? in
            guard let data = request.httpBody, let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            else { return nil }
            return object["privacy_level"] as? String
        }.last, "public", "the choice goes with its own entry")
        for key in DeviceChoices.retiredKeys { XCTAssertNil(defaults.object(forKey: key), key) }
        let next = model(craftMode: true)
        XCTAssertEqual(next.privacy, .private)
        XCTAssertEqual(next.aiUsage, .chat)
        // A later change of the account's defaults reaches the next entry.
        try signIn(privacy: "public", aiUsage: "train")
        XCTAssertEqual(model(craftMode: true).privacy, .public)
        XCTAssertEqual(model(craftMode: true).aiUsage, .train)
    }

    /// The review of the Android port (2026-12-14): a form kept open while the
    /// person changes Default privacy or AI usage in Account follows the new
    /// defaults when untouched; a value picked in it stays.
    func testAKeptUntouchedFormFollowsChangedAccountDefaults() async throws {
        try signIn(privacy: "public", aiUsage: "chat")
        installRoutes()
        let kept = model(craftMode: false)
        XCTAssertEqual(kept.privacy, .public)
        try signIn(privacy: "private", aiUsage: "chat")
        kept.content = "hello"
        await kept.submit()
        let started = try XCTUnwrap(StubURLProtocol.requests.last { $0.url?.path(percentEncoded: true) == "/api/textmode/start" })
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(started.httpBody)) as? [String: Any])
        XCTAssertEqual(body["privacy_level"] as? String, "private", "the changed default, not the one the form opened with")

        // AI usage too, as the view sees it change.
        let shown = model(craftMode: true)
        try signIn(privacy: "private", aiUsage: "none")
        shown.followAccountDefaults()
        XCTAssertEqual(shown.aiUsage, .off)
        // The account is None now: the Account page is the place, also in the
        // full form (PR 917), and the kept form offers no request.
        XCTAssertTrue(shown.accountAIOff)
        XCTAssertFalse(shown.aiOn)
        XCTAssertEqual(shown.audioDisabledReason, NodeFormModel.aiOffReasonAccount)
        // Back to Chat: the form offers requests again.
        try signIn(privacy: "private", aiUsage: "chat")
        shown.followAccountDefaults()
        XCTAssertFalse(shown.accountAIOff)
        XCTAssertTrue(shown.aiOn)

        // Picked in the selector (even the default's own value): it stays.
        try signIn(privacy: "public", aiUsage: "chat")
        let picked = model(craftMode: true)
        picked.choosePrivacy(.public)
        picked.chooseAIUsage(.chat)
        try signIn(privacy: "private", aiUsage: "none")
        picked.followAccountDefaults()
        XCTAssertEqual(picked.privacy, .public)
        XCTAssertEqual(picked.aiUsage, .chat)
        XCTAssertFalse(picked.aiOn, "the account's None stops every request (PR 917)")
    }

    /// A reply and an edit do not follow the account's defaults.
    func testRepliesAndEditsDoNotFollowChangedDefaults() throws {
        try signIn(privacy: "private", aiUsage: "chat")
        let reply = NodeFormModel(config: NodeFormConfig(parentId: 7, parentPrivacy: .private), app: app, defaults: defaults)
        let edit = NodeFormModel(config: NodeFormConfig(edit: .init(nodeId: 9, initialContent: "x", initialPrivacy: .private,
                                                                    initialAIUsage: .chat)),
                                 app: app, defaults: defaults)
        try signIn(privacy: "public", aiUsage: "train")
        reply.followAccountDefaults()
        edit.followAccountDefaults()
        XCTAssertEqual(reply.aiUsage, .chat)
        XCTAssertEqual(edit.privacy, .private)
        XCTAssertEqual(edit.aiUsage, .chat)
    }

    // MARK: What a send asks of the server

    private struct Sent: Equatable {
        var calls: [String]
        var bodies: [String]
    }

    /// One send of "hello" from the form; the requests other than drafts, with
    /// their bodies as sorted JSON. The entry's request has a key of its own each time
    /// (#1008), which is looked at here and left out of the body. No GET: a reply an
    /// earlier test waited for may still be asked for while this one runs.
    private func send(craftMode: Bool) async -> Sent {
        installRoutes()
        let form = model(craftMode: craftMode)
        var opened: NodeFormResult?
        form.onSuccess = { opened = $0 }
        form.content = "hello"
        await form.submit()
        XCTAssertNotNil(opened, "the entry opens")
        XCTAssertNil(form.error)
        let requests = StubURLProtocol.requests.filter {
            $0.httpMethod != "GET" && !($0.url?.path(percentEncoded: true) ?? "").hasPrefix("/api/drafts")
        }
        return Sent(
            calls: requests.map { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" },
            bodies: requests.enumerated().map { index, request in
                guard let data = request.httpBody,
                      var object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return "" }
                let key = object.removeValue(forKey: "send_key") as? String
                XCTAssertEqual(key?.count, index == 0 ? 36 : nil, "the entry's request has a key, no other")
                guard let sorted = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
                else { return "" }
                return String(decoding: sorted, as: UTF8.self)
            })
    }

    /// The routes a new entry goes to. The stub refuses the privacy levels each
    /// real route refuses (backend textmode.py and privacy.py `VALID_PRIVACY_LEVELS`).
    private func installRoutes() {
        StubURLProtocol.install { request in
            let body = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let privacy = body?["privacy_level"] as? String ?? "private"
            func refused() -> StubResponse { .json(400, #"{"error":"Invalid privacy_level: \#(privacy)"}"#) }
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/textmode/start":
                guard ["private", "anonymous", "public"].contains(privacy) else { return refused() }
                return .json(202, #"{"conversation_id":1,"user_node_id":30,"llm_node_id":31}"#)
            case "/api/nodes/":
                guard ["private", "circles", "public"].contains(privacy) else { return refused() }
                return .json(201, #"{"id":20,"privacy_level":"\#(privacy)"}"#)
            case "/api/nodes/20/llm":
                return .json(202, #"{"node_id":21,"status":"pending"}"#)
            default:
                return .json(404, "{}")
            }
        }
    }

    func testBothFormsSendTheSameAgenticEntry() async {
        let craft = await send(craftMode: true)
        let simple = await send(craftMode: false)
        XCTAssertEqual(simple, craft)
        XCTAssertEqual(simple.calls, ["POST /api/textmode/start"])
        XCTAssertEqual(simple.bodies.first,
                       #"{"ai_usage":"chat","auto_generate":true,"content":"hello","privacy_level":"private"}"#)
    }

    func testBothFormsSendTheSameEntryWithAReplyAskedAfterIt() async {
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        let craft = await send(craftMode: true)
        let simple = await send(craftMode: false)
        XCTAssertEqual(simple, craft)
        XCTAssertEqual(simple.calls, ["POST /api/nodes/", "POST /api/nodes/20/llm"])
    }

    func testADefaultPublicGoesOutPublicWithNoAutomaticReplyFromEither() async throws {
        try signIn(privacy: "public", aiUsage: "chat")
        let craft = await send(craftMode: true)
        let simple = await send(craftMode: false)
        XCTAssertEqual(simple, craft)
        XCTAssertEqual(simple.bodies.first,
                       #"{"ai_usage":"chat","auto_generate":false,"content":"hello","privacy_level":"public"}"#)
    }

    // MARK: The web review's findings, checked here (2026-12-11)

    private func signIn(privacy: String, aiUsage: String) throws {
        let json = """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":false,
         "default_privacy_level":"\(privacy)","default_ai_usage":"\(aiUsage)","timezone":"UTC"}
        """
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, json))
    }

    /// (1) A form that hides the controls stores no choice, on opening or on
    /// sending: a later change of the account's defaults reaches the next entry.
    func testTheSimplifiedFormStoresNoChoiceSoLaterAccountDefaultsReachTheNextEntry() async throws {
        try signIn(privacy: "public", aiUsage: "chat")
        let first = await send(craftMode: false)
        XCTAssertEqual(first.bodies.first,
                       #"{"ai_usage":"chat","auto_generate":false,"content":"hello","privacy_level":"public"}"#)
        for key in DeviceChoices.retiredKeys + [DefaultsKey.agenticReply, DefaultsKey.autoGenerate] {
            XCTAssertNil(defaults.object(forKey: key), key)
        }
        try signIn(privacy: "private", aiUsage: "none")
        let next = await send(craftMode: false)
        XCTAssertEqual(next.calls, ["POST /api/nodes/"])
        XCTAssertEqual(next.bodies.first,
                       #"{"ai_usage":"none","content":"hello","parent_id":null,"privacy_level":"private"}"#)
    }

    /// (2) AI usage None turns Record and Upload off; the reason names a place
    /// the person can reach.
    func testWithAIUsageNoneTheReasonNamesWhatThePersonCanReach() throws {
        try signIn(privacy: "private", aiUsage: "none")
        // The account is None: the Account page is the place, also where the
        // selector is there (choosing Chat in it would not help; Peter, 2026-12-14).
        XCTAssertEqual(model(craftMode: true).audioDisabledReason, NodeFormModel.aiOffReasonAccount)
        XCTAssertEqual(model(craftMode: false).audioDisabledReason,
                       "Set Default AI usage to Chat or Train in Account to record or upload audio — transcription needs AI access.")
        // Text mode with craft off takes the account's default too.
        let textMode = NodeFormConfig(parentId: nil, hidePowerFeatures: true, hideAudioUpload: true)
        let text = NodeFormModel(config: textMode, app: app, defaults: defaults)
        XCTAssertEqual(text.audioDisabledReason, NodeFormModel.aiOffReasonAccount)
        // An entry's own None (not the account's): Account's default would not change it.
        try signIn(privacy: "private", aiUsage: "chat")
        let edit = NodeFormConfig(edit: .init(nodeId: 9, initialContent: "x", initialPrivacy: .private,
                                              initialAIUsage: .off),
                                  hidePowerFeatures: true)
        XCTAssertEqual(NodeFormModel(config: edit, app: app, defaults: defaults).audioDisabledReason,
                       NodeFormModel.aiOffReasonCraft)
    }

    /// (3) An account default of Circles (only the API can set it) is refused
    /// by `/textmode/start`, where an agentic entry goes: a new entry starts
    /// Private instead, so the simplified form, which has no selector, is never
    /// stuck. Against a stub that refuses what the routes do.
    func testADefaultCirclesStartsANewEntryPrivate() async throws {
        // An account whose default is Public: Public.
        try signIn(privacy: "public", aiUsage: "chat")
        XCTAssertEqual(model(craftMode: false).privacy, .public)
        // A default the route refuses: Private, in both forms.
        try signIn(privacy: "circles", aiUsage: "chat")
        XCTAssertEqual(model(craftMode: false).privacy, .private)
        XCTAssertEqual(model(craftMode: true).privacy, .private)
        let fromDefault = await send(craftMode: false)
        XCTAssertEqual(fromDefault.calls, ["POST /api/textmode/start"])
        XCTAssertEqual(fromDefault.bodies.first,
                       #"{"ai_usage":"chat","auto_generate":true,"content":"hello","privacy_level":"private"}"#)
    }

    /// The stub refuses Circles at `/textmode/start` as the server does: the
    /// craft form without the fallback would have shown this refusal.
    func testTheStubRefusesCirclesWhereTheServerDoes() async {
        installRoutes()
        let form = model(craftMode: true)
        form.choosePrivacy(.circles)
        form.content = "hello"
        await form.submit()
        XCTAssertEqual(form.error, "Invalid privacy_level: circles")
    }

    /// Peter, 2026-12-11 ("yes pls"): with the selectors hidden, a new entry that
    /// will not be private says "This entry will be public." near Send.
    func testAHiddenPublicIsSaidInOneLine() throws {
        XCTAssertNil(model(craftMode: false).hiddenPrivacyNotice, "private: no line")
        try signIn(privacy: "public", aiUsage: "chat")
        XCTAssertEqual(model(craftMode: false).hiddenPrivacyNotice, "This entry will be public.")
        XCTAssertNil(model(craftMode: true).hiddenPrivacyNotice, "the selector shows it")
        // Text mode without craft mode is the same form for a new entry.
        let textMode = NodeFormConfig(parentId: nil, hidePowerFeatures: true, hideAudioUpload: true)
        XCTAssertEqual(NodeFormModel(config: textMode, app: app, defaults: defaults).hiddenPrivacyNotice,
                       "This entry will be public.")
        // A reply is no new entry (its own public-reply question stays).
        let reply = NodeFormModel(config: NodeFormConfig(parentId: 7, parentPrivacy: .public, hidePowerFeatures: true),
                                  app: app, defaults: defaults)
        XCTAssertNil(reply.hiddenPrivacyNotice)
        // Nothing about AI usage.
        try signIn(privacy: "public", aiUsage: "none")
        XCTAssertEqual(model(craftMode: false).hiddenPrivacyNotice, "This entry will be public.")
        // A default Circles goes out private (the fallback): no line.
        try signIn(privacy: "circles", aiUsage: "chat")
        XCTAssertNil(model(craftMode: false).hiddenPrivacyNotice)
    }

    /// Review of PR 912: an audio file attached in the simple form got no reply,
    /// since the upload sent neither decision. As the web's NodeForm (#342), the
    /// file goes with `agentic` and `auto_generate`, and the entry opens waiting
    /// for the reply the transcript starts.
    func testAnUploadedFileAsksForItsReply() async throws {
        try signIn(privacy: "private", aiUsage: "chat")
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("loore-upload-\(UUID().uuidString).m4a")
        try Data(repeating: 1, count: 2_048).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/nodes/": return .json(201, #"{"id":40,"privacy_level":"private"}"#)
            case "/api/nodes/40/transcription-status":
                return .json(200, #"{"status":"completed","progress":100,"node_id":40,"tip_id":40,"llm_node_id":41}"#)
            default: return .json(404, "{}")
            }
        }
        let form = model(craftMode: false)
        XCTAssertTrue(form.uploadReplyOptions == (true, true))
        var opened: NodeFormResult?
        form.onSuccess = { opened = $0 }
        form.uploadedFile = PickedAudioFile(url: file, name: "walk.m4a", size: 2_048)
        await form.submit()
        let upload = try XCTUnwrap(StubURLProtocol.requests.first { $0.url?.path(percentEncoded: true) == "/api/nodes/" })
        let body = String(decoding: upload.httpBody ?? Data(), as: UTF8.self)
        XCTAssertTrue(body.contains("name=\"agentic\"\r\n\r\ntrue\r\n"), "Agentic Reply, as the web sends it")
        XCTAssertTrue(body.contains("name=\"auto_generate\"\r\n\r\ntrue\r\n"), "Auto-generate, as the web sends it")
        XCTAssertEqual(opened?.awaitLLM, 41, "the entry opens waiting for the reply")

        // Auto-generate off: no reply asked.
        defaults.set(false, forKey: DefaultsKey.autoGenerate)
        let off = model(craftMode: false)
        XCTAssertTrue(off.uploadReplyOptions == (true, false))
        // A reply in a thread, or AI usage None: neither decision.
        defaults.removeObject(forKey: DefaultsKey.autoGenerate)
        let reply = NodeFormModel(config: NodeFormConfig(parentId: 7, hidePowerFeatures: true), app: app, defaults: defaults)
        XCTAssertTrue(reply.uploadReplyOptions == (false, false))
        try signIn(privacy: "private", aiUsage: "none")
        XCTAssertTrue(model(craftMode: false).uploadReplyOptions == (false, false))
    }

    /// The craft form's selector lists Circles but does not offer it (web PR 885).
    func testCirclesIsListedButNotSelectable() {
        XCTAssertTrue(PrivacySelectorView.privacyOptions.contains { $0.0 == .circles })
        XCTAssertEqual(PrivacySelectorView.unselectablePrivacy, [.circles])
        XCTAssertFalse(NodeFormModel.newEntryPrivacy.contains(.circles))
    }

    func testDefaultAIUsageNoneSavesAPlainEntryWithNoReplyFromEither() async throws {
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, Self.noneUserJSON))
        let craft = await send(craftMode: true)
        let simple = await send(craftMode: false)
        XCTAssertEqual(simple, craft)
        XCTAssertEqual(simple.calls, ["POST /api/nodes/"])
        XCTAssertEqual(simple.bodies.first,
                       #"{"ai_usage":"none","content":"hello","parent_id":null,"privacy_level":"private"}"#)
    }
}

/// The two screens and their sheets drawn in a window, light and dark, into
/// `TEST_RUNNER_LOORE_SNAPSHOT_DIR` (for a look; nothing is compared). Skipped
/// without it, so CI does not spend the time.
@MainActor
final class PlusButtonRenderingTests: StubbedAppTestCase {
    private var dir: URL!

    override func setUp() async throws {
        try await super.setUp()
        guard let path = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !path.isEmpty else {
            throw XCTSkip("set TEST_RUNNER_LOORE_SNAPSHOT_DIR to draw the + screens")
        }
        dir = URL(fileURLWithPath: path)
        try installStubs(referencesEmpty: false)
    }

    private func installStubs(referencesEmpty: Bool) throws {
        let log = try fixture("log.json")
        let none = #"{"items":[],"total":0,"has_more":false,"counts":{}}"#
        let references = referencesEmpty ? none : Self.referencesJSON
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            switch path {
            case "/api/log":
                return StubResponse(status: 200, chunks: [log])
            case "/api/external/items":
                let isSourceCount = request.url?.query?.contains("source=") ?? false
                return .json(200, isSourceCount ? none : references)
            case "/api/external/twitter/status":
                return .json(200, #"{"configured":true,"connected":true,"revoked":false,"handle":"seowriter"}"#)
            case "/api/external/save-link":
                return .json(400, refusedJSON)
            case "/api/import/analyze":
                let sent = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
                if sent.contains(#"filename="locked.pdf""#) {
                    return .json(400, #"{"error":"This PDF is protected with a password. Save a copy without one and upload that."}"#)
                }
                return .json(200, Self.pdfAnalyzeJSON)
            case "/api/import/confirm":
                // Held, so "Saving…" can be drawn.
                var held = StubResponse.json(201, #"{"created":1,"reference_id":90,"truncated":false}"#)
                held.chunkDelay = 10
                return held
            case "/api/external/tokens":
                return request.httpMethod == "POST"
                    ? .json(201, #"{"id":7,"name":"Chrome clipper","prefix":"abcd","token":"loore_abcd_0123456789"}"#)
                    : .json(200, #"{"tokens":[]}"#)
            default:
                return .json(404, #"{"error":"not found"}"#)
            }
        }
    }

    private static let referencesJSON = """
    {"items":[
     {"id":41,"source":"web_clip","title":"How rivers carve their valleys","preview":"Rivers cut down through rock at a pace set by their slope and the load of sediment they carry. Over millennia the valley widens.","url":"https://example.org/rivers","author_name":"A. Hydrologist","fetched_at":"2026-12-10T09:12:00Z","has_tts":false,"surfaced_count":0},
     {"id":40,"source":"twitter_bookmark","title":null,"preview":"Glaciers remember every winter: the layers of ice hold the air of the years they fell in.","url":"https://x.com/icecores/status/1","author_handle":"icecores","author_name":"Ice Cores","posted_at":"2026-12-08T18:40:00Z","has_tts":false,"surfaced_count":1},
     {"id":39,"source":"web_clip","title":"The quiet work of wetlands","preview":"Wetlands hold water back in wet years and release it in dry ones.","url":"https://example.net/wetlands","read_at":"2026-12-07T10:00:00Z","fetched_at":"2026-12-06T08:00:00Z","has_tts":false,"surfaced_count":0}
    ],"total":3,"has_more":false,"counts":{"web_clip":2,"twitter_bookmark":1}}
    """

    /// `page` with `sheet` presented through SwiftUI's `.sheet`, as the screens do.
    /// The text size is given to the sheet again: a sheet takes it from the
    /// system, not from the view that presents it.
    private struct SheetOver: View {
        let page: AnyView
        let sheet: AnyView
        let typeSize: DynamicTypeSize
        @State private var shown = false

        var body: some View {
            page
                .sheet(isPresented: $shown) { sheet.environment(\.dynamicTypeSize, typeSize) }
                .onAppear { shown = true }
        }
    }

    /// Draws `page` (and `sheet` presented over it) in a window the size of the
    /// simulator's screen (run on an iPhone SE for 375 pt), light and dark.
    private func draw(_ name: String, page: AnyView, sheet: AnyView? = nil,
                      typeSize: DynamicTypeSize = .large) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let shown = sheet.map { AnyView(SheetOver(page: page, sheet: $0, typeSize: typeSize)) } ?? page
        for scheme in [ColorScheme.light, .dark] {
            let window = UIWindow(windowScene: scene)
            window.frame = scene.screen.bounds
            window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
            let root = UIHostingController(rootView: shown.environment(app).environment(\.dynamicTypeSize, typeSize))
            window.rootViewController = root
            window.makeKeyAndVisible()
            RunLoop.main.run(until: Date().addingTimeInterval(sheet == nil ? 1.0 : 2.0))
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            root.presentedViewController?.dismiss(animated: false)
            RunLoop.main.run(until: Date().addingTimeInterval(0.3))
            window.isHidden = true
            XCTAssertEqual(image.size, window.bounds.size)
            try image.pngData()?.write(to: dir.appendingPathComponent("\(name)-\(scheme == .dark ? "dark" : "light").png"))
        }
    }

    func testTheLogAndItsWriteNewEntrySheets() throws {
        let log = AnyView(NavigationStack { LogView() })
        try draw("log", page: log)
        try draw("log-plus-craft", page: log, sheet: AnyView(WriteNewEntrySheet(craftMode: true)))
        try draw("log-plus-simplified", page: log, sheet: AnyView(WriteNewEntrySheet(craftMode: false)))
        try draw("log-ax3", page: log, typeSize: .accessibility3)
        try draw("log-plus-simplified-ax3", page: log, sheet: AnyView(WriteNewEntrySheet(craftMode: false)),
                 typeSize: .accessibility3)
        try draw("log-ax5", page: log, typeSize: .accessibility5)
        // An account whose Default privacy is Public: the simplified form says so.
        let publicUser = Self.userJSON.replacingOccurrences(of: #""default_privacy_level":"private""#,
                                                            with: #""default_privacy_level":"public""#)
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, publicUser))
        let simplified = AnyView(WriteNewEntrySheet(craftMode: false))
        try draw("log-plus-simplified-public", page: log, sheet: simplified)
        try draw("log-plus-simplified-public-ax3", page: log, sheet: simplified, typeSize: .accessibility3)
    }

    /// Not `async`: while an async test spins the run loop, the views' own tasks
    /// (the list's request) do not run.
    private static let pdfAnalyzeJSON = """
    {"files":[{"name":"rivers.pdf","filename_without_ext":"rivers","content":"Rivers cut down through rock.","size":29,
     "source_format":"pdf","pages":212,"chapters":14,
     "reference":{"title":"How Rivers Carve Their Valleys","author":"A. Hydrologist","truncated":true,"char_cap":99870}}],
     "total_files":1,"errors":[]}
    """

    /// The sheet's PDF part: nothing chosen, a PDF read, saving, an error.
    func testThePDFPartOfTheSheet() throws {
        let references = AnyView(NavigationStack { ReferencesView() })
        // The PDF part is inside "Add from other sources" (2026-12-16): opened at it.
        func sheet(_ pdf: PdfReferenceModel) -> AnyView {
            let model = SaveLinkModel()
            model.openSheet(at: .pdf)
            return AnyView(SaveReferenceSheet(model: model, xConnected: true, onSave: {}, pdf: pdf))
        }
        func run(_ work: @escaping @MainActor () async -> Void, for seconds: TimeInterval = 1.5) {
            Task { await work() }
            RunLoop.main.run(until: Date().addingTimeInterval(seconds))
        }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("pdf-render-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let paper = folder.appendingPathComponent("rivers.pdf")
        let locked = folder.appendingPathComponent("locked.pdf")
        try Data("%PDF-1.7\n".utf8).write(to: paper)
        try Data("%PDF-1.7\n".utf8).write(to: locked)

        try draw("references-pdf-none", page: references, sheet: sheet(PdfReferenceModel()))
        let chosen = PdfReferenceModel()
        run { await chosen.analyze(paper, api: self.app.api) }
        XCTAssertNotNil(chosen.analyzed)
        try draw("references-pdf-chosen", page: references, sheet: sheet(chosen))
        let saving = PdfReferenceModel()
        run { await saving.analyze(paper, api: self.app.api) }
        run({ _ = await saving.save(api: self.app.api) }, for: 0.3)
        XCTAssertEqual(saving.stage, .saving)
        try draw("references-pdf-saving", page: references, sheet: sheet(saving))
        let refused = PdfReferenceModel()
        run { await refused.analyze(locked, api: self.app.api) }
        XCTAssertNotNil(refused.error)
        try draw("references-pdf-error", page: references, sheet: sheet(refused))
    }

    func testReferencesAndTheSaveAReferenceSheet() throws {
        let references = AnyView(NavigationStack { ReferencesView() })
        try draw("references", page: references)
        let sheet = AnyView(SaveReferenceSheet(model: SaveLinkModel(), xConnected: true) {})
        try draw("references-plus", page: references, sheet: sheet)
        let refused = SaveLinkModel(link: "http://10.0.0.1/admin")
        refused.openSheet()
        Task { await refused.saveFromSheet(api: app.api) }
        RunLoop.main.run(until: Date().addingTimeInterval(1.0))
        XCTAssertNotNil(refused.refusal)
        try draw("references-plus-refused", page: references,
                 sheet: AnyView(SaveReferenceSheet(model: refused, xConnected: true) {}))
        try draw("references-ax3", page: references, typeSize: .accessibility3)
        try draw("references-plus-ax3", page: references, sheet: sheet, typeSize: .accessibility3)
        try draw("references-ax4", page: references, typeSize: .accessibility4)
        try draw("references-ax5", page: references, typeSize: .accessibility5)
        try draw("references-plus-ax5", page: references, sheet: sheet, typeSize: .accessibility5)
        try installStubs(referencesEmpty: true)
        try draw("references-empty", page: AnyView(NavigationStack { ReferencesView() }))
    }

    /// "Add from other sources" in the sheet (Peter, 2026-12-16): collapsed from
    /// the "+", expanded at its row and at the X card, a new token's dialog over
    /// the sheet; the "?" beside the title with its popover.
    func testTheSheetsOtherSourcesAndTheInfoPopover() throws {
        let references = AnyView(NavigationStack { ReferencesView() })
        let sources = ReferenceSourcesModel()
        func sheet(_ model: SaveLinkModel) -> AnyView {
            AnyView(SaveReferenceSheet(model: model, xConnected: true, onSave: {}, pdf: PdfReferenceModel(),
                                       sources: sources))
        }
        let collapsed = SaveLinkModel()
        collapsed.openSheet()
        try draw("references-plus-collapsed", page: references, sheet: sheet(collapsed))
        let expanded = SaveLinkModel()
        expanded.openSheet(at: .sources)
        try draw("references-plus-expanded", page: references, sheet: sheet(expanded))
        let atX = SaveLinkModel()
        atX.openSheet(at: .xBookmarks)
        try draw("references-plus-x-bookmarks", page: references, sheet: sheet(atX))
        let large = SaveLinkModel()
        large.openSheet(at: .sources)
        try draw("references-plus-expanded-ax3", page: references, sheet: sheet(large), typeSize: .accessibility3)

        sources.createToken(app)
        RunLoop.main.run(until: Date().addingTimeInterval(1.0))
        XCTAssertNotNil(sources.newToken)
        let withToken = SaveLinkModel()
        withToken.openSheet(at: .clipper)
        try draw("references-plus-new-token", page: references, sheet: sheet(withToken))
        sources.closeNewToken()

        try draw("references-info", page: AnyView(NavigationStack { InfoShown() }))
        try draw("references-info-ax3", page: AnyView(NavigationStack { InfoShown() }), typeSize: .accessibility3)
    }

    /// References' header with its "?" popover open.
    private struct InfoShown: View {
        @State private var shown = false

        var body: some View {
            VStack(alignment: .leading) {
                RecordsHeader(current: .references, onSwitch: { _ in }, onSearch: {}, onAdd: {},
                              addIdentifier: "references.add", titleInfo: ReferencesView.titleInfo(isPresented: $shown))
                Spacer()
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.top, 24)
            .loorePageBackground()
            .onAppear { shown = true }
        }
    }
}
