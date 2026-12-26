import XCTest
import ZIPFoundation
import SwiftUI
@testable import Loore

// M4: the jest suites for the feature pages that pin logic
// (AccountPage, ConfirmEmailPage, ProfileGenerationWatcher, ReadReply,
// FeedPicks), plus the todo save rule, import file handling and the models.

private func json(_ body: [String: Any]) -> String {
    String(data: try! JSONSerialization.data(withJSONObject: body), encoding: .utf8)!
}

/// A todo version as `/api/todo/` returns it, with its revision (#430).
private func todoJSON(_ content: String, _ revision: String, id: Int = 1) -> [String: Any] {
    ["id": id, "content": content, "version_number": id, "revision": revision]
}

/// The 409 a todo save gets when the list changed since it was read.
private func todoChanged(_ todo: [String: Any]) -> StubResponse {
    .json(409, json(["error": "Your todo list changed since this page loaded, so this change wasn't saved.",
                     "code": "todo_changed", "todo": todo]))
}

/// A thread-safe count, for stubs answered off the main thread.
private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var value = 0

    func next() -> Int {
        lock.lock()
        defer { lock.unlock() }
        value += 1
        return value
    }
}

/// AccountPage.test.js.
@MainActor
final class AccountModelTests: StubbedAppTestCase {
    private func signIn(_ fields: [String: Any]) throws {
        var user: [String: Any] = ["id": 5, "username": "seowriter", "approved": true, "terms_up_to_date": true]
        user.merge(fields) { _, new in new }
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, json(user)))
    }

    func testAnEmailRequestInFlightBlocksASecondOne() async throws {
        try signIn(["email": "a@example.com"])
        StubURLProtocol.install { _ in
            StubResponse(status: 200, headers: ["Content-Type": "application/json"],
                         chunks: [Data(#"{"email":"a@example.com","pending_email":"b@example.com","pending_email_expired":false}"#.utf8)],
                         chunkDelay: 0.2)
        }
        let model = AccountModel(app: app)
        async let first: Void = model.sendEmailLink("b@example.com")
        async let second: Void = model.sendEmailLink("b@example.com")
        _ = await (first, second)
        XCTAssertEqual(calls.filter { $0 == "POST /api/dashboard/email" }.count, 1, "a double tap mails one link")
        XCTAssertEqual(app.user?.pendingEmail, "b@example.com")
        XCTAssertEqual(model.emailInput, "")
    }

    func testPendingChangeOffersResendAndCancelWhichAdoptsTheServerEmail() async throws {
        try signIn(["email": "a@example.com", "pending_email": "b@example.com"])
        let model = AccountModel(app: app)
        XCTAssertEqual(model.resendTitle, "Resend")
        XCTAssertTrue(model.pendingNotice?.hasPrefix("Confirmation link sent to b@example.com.") == true)
        StubURLProtocol.install { _ in .json(200, #"{"email":"b@example.com","pending_email":null,"pending_email_expired":false}"#) }
        await model.cancelPendingEmail()
        XCTAssertEqual(calls, ["DELETE /api/dashboard/email/pending"])
        XCTAssertEqual(app.user?.email, "b@example.com", "confirmed elsewhere in the meantime")
        XCTAssertNil(model.pendingNotice)
    }

    func testExpiredLinkOffersANewOneForTheSameAddress() async throws {
        try signIn(["email": "a@example.com", "pending_email": "b@example.com", "pending_email_expired": true])
        let model = AccountModel(app: app)
        XCTAssertEqual(model.pendingNotice, "The confirmation link sent to b@example.com has expired.")
        XCTAssertEqual(model.resendTitle, "Send a new link")
        StubURLProtocol.install { _ in .json(200, #"{"email":"a@example.com","pending_email":"b@example.com","pending_email_expired":false}"#) }
        await model.sendEmailLink("b@example.com", resend: true)
        XCTAssertEqual(body(of: "POST /api/dashboard/email")?["email"] as? String, "b@example.com")
        XCTAssertEqual(model.emailMessage?.text, "New link sent. The earlier one no longer works.")
    }

    /// Control: a request over the account's or the client's limit is a 429
    /// with a calm message (backend/utils/send_limits.py), shown as any error is.
    func testARequestOverTheLimitShowsTheServersCalmMessage() async throws {
        try signIn(["email": "a@example.com"])
        let wait = "If you asked a moment ago, the email is on its way. Please check your inbox, or try again in a few minutes."
        let body = #"{"error":"\#(wait)"}"#
        StubURLProtocol.install { _ in .json(429, body) }
        let model = AccountModel(app: app)
        await model.sendEmailLink("b@example.com")
        XCTAssertEqual(model.emailMessage?.text, wait)
        XCTAssertNil(app.user?.pendingEmail)
    }

    func testRemoveEmailOnlyWithXLogin() async throws {
        try signIn(["email": "a@example.com"])
        XCTAssertFalse(AccountModel(app: app).showsRemoveEmail)
        try signIn(["email": "a@example.com", "twitter_login": true, "twitter_handle": "sw"])
        let model = AccountModel(app: app)
        XCTAssertTrue(model.showsRemoveEmail)
        StubURLProtocol.install { _ in .json(200, #"{"email":null,"pending_email":null,"pending_email_expired":false}"#) }
        await model.removeEmail()
        XCTAssertEqual(calls, ["DELETE /api/dashboard/email"])
        XCTAssertEqual(model.emailMessage?.text, "Email removed. You sign in with X.")
        XCTAssertNil(app.user?.email)
    }

    func testXRowStates() throws {
        try signIn(["email": "a@example.com"])
        var model = AccountModel(app: app)
        XCTAssertNil(model.xConnectedText, "Connect X is offered")
        XCTAssertFalse(model.showsDisconnectX)
        XCTAssertEqual(model.xHelper, "Lets you sign in with X as well. X will ask you to allow Loore.")
        try signIn(["email": "a@example.com", "twitter_login": true, "twitter_handle": "sw"])
        model = AccountModel(app: app)
        XCTAssertEqual(model.xConnectedText, "Connected as @sw")
        XCTAssertTrue(model.showsDisconnectX)
        try signIn(["twitter_login": true, "twitter_handle": "sw"])
        XCTAssertFalse(AccountModel(app: app).showsDisconnectX, "an X-only account cannot disconnect")
    }

    // #815: Disconnect X as on the web (AccountPage.test.js "Disconnect X …",
    // #494): an account whose X bookmarks sync to Loore is asked whether that
    // ends too, and the answer is sent as `end_bookmark_sync`.

    private static let accountData = "GET /api/account/data"
    private static let disconnect = "DELETE /api/dashboard/x"

    /// An email account that signs in with X; `xConnected` is the bookmarks
    /// connection as the app loaded it.
    private func signInWithX(xConnected: Bool) throws {
        try signIn(["email": "a@example.com", "twitter_login": true, "twitter_handle": "sw",
                    "data_deletion": ["status": NSNull(), "x_connected": xConnected],
                    "account_deletion": ["grace_days": 30, "x_sign_in": true, "x_sign_in_revocable": true]])
    }

    /// The bookmarks connection as the server has it now, and its answer to the disconnect.
    private func stubDisconnect(xConnected: Bool, answer: String, accountDataStatus: Int = 200) {
        StubURLProtocol.install { request in
            switch "\(request.httpMethod ?? "") \(request.url?.path(percentEncoded: true) ?? "")" {
            case Self.accountData:
                return .json(accountDataStatus, #"{"status":null,"x_connected":\#(xConnected)}"#)
            case Self.disconnect:
                return .json(200, answer)
            default:
                return .json(404, #"{"error":"unexpected"}"#)
            }
        }
    }

    private var disconnectRequest: URLRequest? {
        StubURLProtocol.requests.last { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" == Self.disconnect }
    }

    func testWithoutABookmarkConnectionDisconnectXAsksNothingAndSendsNoBody() async throws {
        try signInWithX(xConnected: false)
        stubDisconnect(xConnected: false, answer: #"{"twitter_login":false,"x_access_removed":true,"bookmark_sync":null}"#)
        let model = AccountModel(app: app)
        await model.startDisconnectX()
        XCTAssertFalse(model.disconnectXAsked)
        XCTAssertEqual(calls, [Self.accountData, Self.disconnect])
        XCTAssertNil(disconnectRequest?.httpBody, "the web sends no body without the yes")
        XCTAssertNil(disconnectRequest?.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertEqual(model.xMessage, AccountModel.Message(kind: .success,
                                                            text: "X disconnected. You sign in with email. Loore has removed its access on X."))
        XCTAssertEqual(app.user?.twitterLogin, false)
        XCTAssertNil(app.user?.twitterHandle)
        XCTAssertFalse(model.xSaving)
    }

    /// The connection is read again at the tap: one made on Import (or the web)
    /// after the app loaded the user is asked about, not kept without asking.
    func testABookmarkConnectionIsAskedAboutAndNothingIsSentUntilTheAnswer() async throws {
        try signInWithX(xConnected: false)
        stubDisconnect(xConnected: true, answer: "{}")
        let model = AccountModel(app: app)
        await model.startDisconnectX()
        XCTAssertTrue(model.disconnectXAsked)
        XCTAssertEqual(calls, [Self.accountData], "nothing is disconnected until the user answers")
        XCTAssertEqual(app.user?.dataDeletion?.xConnected, true)
        XCTAssertEqual(app.user?.twitterLogin, true)
        XCTAssertNil(model.xMessage)
        XCTAssertFalse(model.xSaving, "the dialog's choices are enabled")
    }

    func testWhenTheConnectionCannotBeReadTheUserLoadedWithTheAppDecides() async throws {
        try signInWithX(xConnected: true)
        stubDisconnect(xConnected: false, answer: "{}", accountDataStatus: 500)
        let model = AccountModel(app: app)
        await model.startDisconnectX()
        XCTAssertTrue(model.disconnectXAsked)
        XCTAssertEqual(calls, [Self.accountData])
    }

    func testStoppingTheBookmarkSyncTooSendsTheFlag() async throws {
        try signInWithX(xConnected: true)
        stubDisconnect(xConnected: true, answer: #"{"message":"X disconnected.","twitter_login":false,"twitter_handle":null,"x_access_removed":true,"bookmark_sync":"ended"}"#)
        let model = AccountModel(app: app)
        await model.startDisconnectX()
        XCTAssertTrue(model.disconnectXAsked)
        let importRefreshes = app.signals.xBookmarksChanged
        await model.disconnectX(endBookmarkSync: true)
        XCTAssertEqual(calls, [Self.accountData, Self.disconnect])
        XCTAssertEqual(disconnectRequest?.httpBody.flatMap { String(data: $0, encoding: .utf8) },
                       #"{"end_bookmark_sync":true}"#, "the web's body, and nothing else")
        XCTAssertEqual(disconnectRequest?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertFalse(model.disconnectXAsked)
        XCTAssertEqual(model.xMessage?.text,
                       "X disconnected. You sign in with email. Bookmark sync has stopped; bookmarks already in Loore stay. "
                        + "Loore has removed its access on X.")
        XCTAssertEqual(model.xMessage?.kind, .success)
        XCTAssertEqual(app.user?.dataDeletion?.xConnected, false, "the deletion dialogs' X note")
        XCTAssertEqual(app.user?.accountDeletion?.xSignIn, false)
        XCTAssertEqual(app.signals.xBookmarksChanged, importRefreshes + 1, "References' X Bookmarks card reads its status again")
    }

    func testKeepingTheBookmarkSyncSendsNoFlag() async throws {
        try signInWithX(xConnected: true)
        stubDisconnect(xConnected: true, answer: #"{"twitter_login":false,"x_access_removed":false,"bookmark_sync":"kept"}"#)
        let model = AccountModel(app: app)
        await model.startDisconnectX()
        await model.disconnectX(endBookmarkSync: false)
        XCTAssertEqual(calls, [Self.accountData, Self.disconnect])
        XCTAssertNil(disconnectRequest?.httpBody)
        XCTAssertFalse(model.disconnectXAsked)
        XCTAssertEqual(model.xMessage?.text,
                       "X disconnected. You sign in with email. Your X bookmarks keep syncing, so X still lists Loore "
                        + "as an app with access to your account.")
        XCTAssertEqual(app.user?.dataDeletion?.xConnected, true, "the connection stays")
        XCTAssertEqual(app.user?.twitterLogin, false)
    }

    /// The web's `disconnectXMessage` for every answer, including a server from before #494.
    func testTheMessageSaysWhatBecameOfTheSyncAndGivesTheStepsWhenXDidNotConfirm() throws {
        let steps = "on X, open Settings and privacy, then Security and account access, Apps and sessions, "
            + "Connected apps, choose Loore and revoke its permissions."
        XCTAssertEqual(AccountModel.disconnectXMessage(DisconnectXAnswer(xAccessRemoved: false)),
                       "X disconnected. You sign in with email. X may still list Loore as an app with access to "
                        + "your account. To remove it: " + steps)
        XCTAssertEqual(AccountModel.disconnectXMessage(DisconnectXAnswer(xAccessRemoved: false, bookmarkSync: .ended)),
                       "X disconnected. You sign in with email. Bookmark sync has stopped; bookmarks already in Loore "
                        + "stay. X may still list Loore as an app with access to your account. To remove it: " + steps)
        XCTAssertEqual(AccountModel.disconnectXMessage(DisconnectXAnswer(xAccessRemoved: true, bookmarkSync: .kept)),
                       "X disconnected. You sign in with email. Your X bookmarks keep syncing, so X still lists Loore "
                        + "as an app with access to your account.", "kept: no steps, the sync needs the access")
        let older = try decode(DisconnectXAnswer.self, #"{"message":"X disconnected.","twitter_login":false,"twitter_handle":null}"#)
        XCTAssertEqual(older, DisconnectXAnswer(xAccessRemoved: false, bookmarkSync: nil))
        XCTAssertNil(try decode(DisconnectXAnswer.self, #"{"bookmark_sync":"later"}"#).bookmarkSync, "an unknown value is none")
    }

    func testAFailedDisconnectClosesTheQuestionAndSaysWhy() async throws {
        try signInWithX(xConnected: true)
        StubURLProtocol.install { _ in .json(400, #"{"error":"X is your only way to sign in. Add an email first."}"#) }
        let model = AccountModel(app: app)
        model.disconnectXAsked = true
        await model.disconnectX(endBookmarkSync: true)
        XCTAssertFalse(model.disconnectXAsked)
        XCTAssertEqual(model.xMessage, AccountModel.Message(kind: .error, text: "X is your only way to sign in. Add an email first."))
        XCTAssertEqual(app.user?.twitterLogin, true)
        XCTAssertEqual(app.user?.dataDeletion?.xConnected, true)
    }

    // #662, A.202: "Fill your account from your tweets" (AccountPage.tweetSeed.test.js).

    func testTweetSeedRowShowsWhereTheQuestionApplies() throws {
        try signIn(["email": "a@example.com"])
        XCTAssertFalse(AccountModel(app: app).showsTweetSeed, "an email account Loore never pre-filled")
        try signIn(["twitter_login": true, "twitter_handle": "sw"])
        XCTAssertTrue(AccountModel(app: app).showsTweetSeed, "an X sign-in: the card asks it")
        try signIn(["email": "a@example.com", "prefilled_handle": "sw_tw"])
        XCTAssertTrue(AccountModel(app: app).showsTweetSeed, "an account Loore pre-filled")
        try signIn(["email": "a@example.com", "prefill_consent": "no"])
        XCTAssertTrue(AccountModel(app: app).showsTweetSeed, "an answer can always be changed")
    }

    func testTweetSeedTextIsTheWebsText() throws {
        try signIn(["twitter_login": true, "twitter_handle": "sw", "prefilled_handle": "sw_tw"])
        XCTAssertEqual(AccountModel.tweetSeedHelp(app.user!),
                       "With Yes, Loore fills your account with your public tweets as @sw_tw from the Community "
                       + "Archive, as private entries that no other user can read, and drafts your profile from them. "
                       + "With No, it brings in no more of them "
                       + "and leaves the ones it brought in out whenever it reads through your writing. What it "
                       + "already made stays: those tweets, which you can delete, and your profile and intentions, "
                       + "which Loore keeps using in replies and Glean until you edit them. Until you answer, Loore "
                       + "may still bring them in.")
        try signIn(["twitter_login": true, "twitter_handle": "sw", "prefill_consent": "yes"])
        let answered = AccountModel.tweetSeedHelp(app.user!)
        XCTAssertTrue(answered.hasPrefix("With Yes, Loore fills your account with your public tweets as @sw "))
        XCTAssertFalse(answered.contains("Until you answer"))
    }

    func testTweetSeedSavesBothWaysAndSaysWhenItDidNotSave() async throws {
        try signIn(["twitter_login": true, "prefill_consent": "yes"])
        let model = AccountModel(app: app)
        StubURLProtocol.install { _ in
            .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true,"prefill_consent":"no"}}"#)
        }
        await model.saveTweetSeed(.no)
        XCTAssertEqual(body(of: "PUT /api/dashboard/user")?["prefill_consent"] as? String, "no")
        XCTAssertEqual(app.user?.prefillConsent, .no)
        XCTAssertNil(model.tweetSeedError)
        StubURLProtocol.install { _ in .json(500, #"{"error":"down"}"#) }
        await model.saveTweetSeed(.yes)
        XCTAssertEqual(model.tweetSeedError, "Couldn't save your answer. Please try again.")
        XCTAssertEqual(app.user?.prefillConsent, .no, "the answer shown is the one saved")
        XCTAssertFalse(model.isSaving("prefill_consent"))
    }

    func testTheCardsNoOnAPrefilledAccountPromisesNoBlankPage() throws {
        try signIn(["twitter_login": true, "prefilled_handle": "sw_tw"])
        let noted = AccountModel.tweetSeedNoted(app.user!, answer: .no) ?? ""
        XCTAssertFalse(noted.contains("blank page"))
        XCTAssertTrue(noted.contains("Your profile and intentions stay, and Loore keeps using them until you edit them."))
        XCTAssertTrue(noted.hasSuffix("You can change this on your Account page."))
        try signIn(["twitter_login": true])
        XCTAssertEqual(AccountModel.tweetSeedNoted(app.user!, answer: .no),
                       "Noted. You can fill your account from your tweets later, on your Account page.")
        XCTAssertNil(AccountModel.tweetSeedNoted(app.user!, answer: .yes), "no promise after a Yes (A.202)")
    }

    // A.202: the question's words (PrefillConsentCard.test.js), asked only when
    // Loore found the tweets.

    func testThePrefillQuestionIsTheWebsText() throws {
        XCTAssertEqual(PrefillText.heading, "Your public tweets are in the Community Archive")
        XCTAssertEqual(PrefillText.yes, "Yes, fill my account")
        XCTAssertEqual(PrefillText.notNow, "Not now")
        XCTAssertEqual(PrefillText.body(PrefillOffer(state: "ask", kind: "bundle", profile: true, intentions: true)),
                       "Loore can start from them. Your tweets come into your account as private entries that no "
                       + "other user can read, together with a profile and a list of intentions Loore has drafted from them. "
                       + "Should Loore fill your account with them?")
        XCTAssertEqual(PrefillText.body(PrefillOffer(state: "ask", kind: "bundle", profile: true)),
                       "Loore can start from them. Your tweets come into your account as private entries that no "
                       + "other user can read, together with a profile Loore has drafted from them. Should Loore fill your "
                       + "account with them?")
        XCTAssertEqual(PrefillText.body(PrefillOffer(state: "ask", kind: "tweets")),
                       "Loore can start from them. Your tweets come into your account as private entries that no "
                       + "other user can read, and Loore drafts your profile from them. Should Loore fill your account with "
                       + "them?")
        // The tweets alone into an account with a profile (Peter, 2026-12-15).
        XCTAssertEqual(PrefillText.body(PrefillOffer(state: "ask", kind: "tweets", hasProfile: true)),
                       "Loore can start from them. Your tweets come into your account as private entries that no "
                       + "other user can read. Loore takes them into account when it next updates your profile. Should "
                       + "Loore fill your account with them?")
        XCTAssertEqual(PrefillText.accountLabel, "Fill your account from your tweets")
        XCTAssertEqual(PrefillText.refused("nothing_found"),
                       "Loore did not find your tweets in the Community Archive. To bring them in, upload your X "
                       + "archive on the Import page.")
        XCTAssertNil(PrefillText.refused(nil))
        XCTAssertEqual(PrefillText.emptyNotice,
                       "Your Loore is new and empty. You can bring what you have already written: an export of your "
                       + "ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF.")
    }

    func testTheUserCarriesTheOfferTheRefusalAndTheNotice() throws {
        try signIn(["twitter_login": true, "prefill_offer": ["state": "ask", "kind": "bundle", "profile": true,
                                                             "intentions": false],
                    "prefill_refused": "own_writing", "empty_account_notice": true])
        XCTAssertEqual(app.user?.prefillOffer, PrefillOffer(state: "ask", kind: "bundle", profile: true))
        XCTAssertTrue(app.user?.prefillOffer?.asks == true)
        XCTAssertEqual(app.user?.prefillRefused, "own_writing")
        XCTAssertTrue(app.user?.emptyAccountNotice == true)
        try signIn(["twitter_login": true, "prefill_offer": ["state": "checking"]])
        XCTAssertTrue(app.user?.prefillOffer?.checking == true)
        XCTAssertFalse(app.user?.emptyAccountNotice == true)
        try signIn(["twitter_login": true])
        XCTAssertNil(app.user?.prefillOffer)
    }

    func testXLoginOutcomeMessages() async throws {
        try signIn(["email": "a@example.com"])
        let model = AccountModel(app: app)
        StubURLProtocol.install { _ in .json(200, #"{"user":\#(Self.userJSON)}"#) }
        await model.xLoginReturned("taken")
        XCTAssertTrue(model.xMessage?.text.contains("already signs in to another Loore account") == true)
        XCTAssertEqual(model.xMessage?.kind, .error)
        await model.xLoginReturned("something-new")
        XCTAssertNil(model.xMessage, "an unknown outcome shows nothing")
    }

    /// #714: Connect X can land on the web's question about a prepared
    /// account; the app says where to answer it.
    /// (No user reload here: its timezone and updates calls would land in
    /// the next test's call log.)
    func testConnectXLandingOnAPreparedAccount() {
        let base = "https://loore.test"
        XCTAssertEqual(AccountModel.xConnectOutcome(URL(string: "\(base)/prepared-account")!), "prepared")
        XCTAssertEqual(AccountModel.xConnectOutcome(URL(string: "\(base)/account?x_login=linked#x")!), "linked")
        XCTAssertNil(AccountModel.xConnectOutcome(URL(string: "\(base)/dashboard")!))
        let message = AccountModel.xLoginMessages["prepared"]
        XCTAssertEqual(message?.text,
                       "Loore prepared an account for that X account. To open it, use Connect X in Settings on the Loore website.")
        XCTAssertEqual(message?.kind, .info)
        XCTAssertEqual(AccountModel.xLoginMessages["taken_placeholder"]?.text,
                       "An account was set up for that X account, but it can't be opened now. Write to info@loore.org.")
        XCTAssertEqual(AccountModel.xLoginMessages["wait"]?.text,
                       "Connect X was started many times from this network. Please wait a few minutes, then try again.")
    }

    /// A server from before #494 says nothing about X's access: the steps are given (web parity).
    func testDisconnectXCallsTheServerAndForgetsTheHandle() async throws {
        try signIn(["email": "a@example.com", "twitter_login": true, "twitter_handle": "sw"])
        let model = AccountModel(app: app)
        StubURLProtocol.install { _ in .json(200, #"{"twitter_login":false,"twitter_handle":null}"#) }
        await model.startDisconnectX()
        XCTAssertEqual(calls, ["GET /api/account/data", "DELETE /api/dashboard/x"])
        XCTAssertEqual(app.user?.twitterLogin, false)
        XCTAssertEqual(model.xMessage?.text,
                       "X disconnected. You sign in with email. X may still list Loore as an app with access to your "
                        + "account. To remove it: " + AccountDeletion.xRemoveAccessSteps)
    }

    func testUsernameValidation() {
        XCTAssertEqual(AccountModel.usernameError("  "), "Username cannot be empty.")
        XCTAssertEqual(AccountModel.usernameError(String(repeating: "a", count: 65)), "Username must be 64 characters or fewer.")
        XCTAssertEqual(AccountModel.usernameError("bad name!"), "Only letters, numbers, and underscores allowed.")
        XCTAssertNil(AccountModel.usernameError("good_name_42"))
    }
}

/// StartingPointProgress.test.js (#698): after a Yes the app follows the load of
/// the material Loore prepared for the person's X account, and when it is ready
/// reloads who the person is (now let in) and opens their profile.
@MainActor
final class StartingPointTests: StubbedAppTestCase {
    private func signIn(_ fields: [String: Any]) throws {
        var user: [String: Any] = ["id": 5, "username": "seowriter", "approved": false,
                                   "terms_up_to_date": true, "twitter_login": true]
        user.merge(fields) { _, new in new }
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, json(user)))
    }

    func testTheUserCarriesTheStartingPoint() throws {
        try signIn(["starting_point": ["status": "preparing", "done": 3, "total": 7]])
        XCTAssertEqual(app.user?.startingPoint, StartingPoint(status: "preparing", done: 3, total: 7))
        XCTAssertTrue(app.user?.startingPoint?.isUnderWay == true)
        try signIn(["starting_point": NSNull()])
        XCTAssertNil(app.user?.startingPoint)
        try signIn(["starting_point": ["status": "ready"]])
        XCTAssertFalse(app.user?.startingPoint?.isUnderWay == true)
    }

    func testWhenReadyThePersonIsLetInAndTheProfileOpens() async throws {
        try signIn(["starting_point": ["status": "preparing"]])
        StubURLProtocol.install { request in
            switch request.url?.path ?? "" {
            case "/api/dashboard/starting-point":
                return .json(200, #"{"starting_point":{"status":"ready","done":7,"total":7},"approved":true}"#)
            default:
                return .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true}}"#)
            }
        }
        app.router.selectedTab = .reflect
        app.router.workspace = .todo
        let model = StartingPointModel(app: app, initial: "preparing")
        let more = await model.checkOnce()
        XCTAssertFalse(more)
        XCTAssertEqual(model.status, "ready")
        XCTAssertTrue(app.isApproved, "who-am-I reloaded: the app leaves the waitlist")
        XCTAssertTrue(calls.contains("GET /api/dashboard/"))
        XCTAssertEqual(app.router.selectedTab, .artifacts)
        XCTAssertEqual(app.router.workspace, .profile, "their profile opens")
    }

    /// #731: let in while the final merge goes on, the person's profile
    /// watcher follows the merge (and its version gets the usual toast).
    func testLetInWhileTheMergeGoesOnTheWatcherFollowsIt() async throws {
        try signIn(["starting_point": ["status": "preparing"]])
        StubURLProtocol.install { request in
            switch request.url?.path ?? "" {
            case "/api/dashboard/starting-point":
                return .json(200, #"{"starting_point":{"status":"ready","done":7,"total":7},"approved":true}"#)
            case "/api/export/profile-progress":
                return .json(200, #"{"running":true,"source":"merge","status":"progress","merge_id":7,"message":"Integrating profile versions"}"#)
            default:
                return .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true,"profile_merge_pending":true}}"#)
            }
        }
        let model = StartingPointModel(app: app, initial: "preparing")
        _ = await model.checkOnce()
        XCTAssertTrue(app.profileWatcher.active)
        app.profileWatcher.clearUserFlags()
        XCTAssertEqual(app.user?.profileMergePending, false, "the watcher drops the flag when it ends")
        app.profileWatcher.stop()
    }

    func testWhileLoadingItKeepsAskingAndANothingStops() async throws {
        try signIn(["starting_point": ["status": "checking"]])
        StubURLProtocol.install { _ in .json(200, #"{"starting_point":{"status":"preparing"},"approved":false}"#) }
        let model = StartingPointModel(app: app, initial: "checking")
        var more = await model.checkOnce()
        XCTAssertTrue(more)
        XCTAssertEqual(model.status, "preparing")
        StubURLProtocol.install { _ in .json(200, #"{"starting_point":null,"approved":false}"#) }
        more = await model.checkOnce()
        XCTAssertFalse(more, "no material: nothing more to wait for")
        XCTAssertEqual(model.status, "none")
        StubURLProtocol.install { _ in .json(500, #"{"error":"down"}"#) }
        let retried = StartingPointModel(app: app, initial: "preparing")
        let again = await retried.checkOnce()
        XCTAssertTrue(again, "a missed check is retried")
        XCTAssertEqual(retried.status, "preparing")
        StubURLProtocol.install { _ in .json(200, #"{"starting_point":{"status":"failed"},"approved":false}"#) }
        let failed = StartingPointModel(app: app, initial: "preparing")
        let more2 = await failed.checkOnce()
        XCTAssertFalse(more2)
        XCTAssertEqual(StartingPointModel.title(failed.status), "Your starting point isn't ready yet.")
        XCTAssertFalse(app.isApproved)
    }

    /// A.202: the tweets alone (no bundle): no profile to open yet; the card says
    /// when it comes.
    func testTheTweetsAloneOpenNoProfile() async throws {
        try signIn(["starting_point": ["status": "preparing", "kind": "tweets"]])
        StubURLProtocol.install { _ in
            .json(200, #"{"starting_point":{"status":"ready","kind":"tweets","profile_later":true},"approved":true}"#)
        }
        app.router.workspace = .todo
        let model = StartingPointModel(app: app, initial: "preparing", kind: "tweets")
        let more = await model.checkOnce()
        XCTAssertFalse(more)
        XCTAssertEqual(model.status, "ready")
        XCTAssertTrue(model.profileLater)
        XCTAssertEqual(app.router.workspace, .todo, "no profile opens")
        XCTAssertEqual(StartingPointModel.text("ready", kind: "tweets", profileLater: true),
                       "Your public tweets are in your Loore. Your profile is being drafted from your tweets. "
                       + "It will be ready later today.")
    }

    /// A.202: in the no-invitation flow the wait ends at ready, at the server's
    /// limit, or at nothing; the user is read again and nothing opens.
    func testInTheFlowTheWaitEndsAndTheUserIsReadAgain() async throws {
        try signIn(["starting_point": ["status": "preparing", "kind": "bundle"]])
        StubURLProtocol.install { request in
            switch request.url?.path ?? "" {
            case "/api/dashboard/starting-point":
                return .json(200, #"{"starting_point":{"status":"preparing","kind":"bundle","waited_out":true},"approved":true}"#)
            default:
                return .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true,"starting_point":{"status":"preparing","kind":"bundle","waited_out":true}}}"#)
            }
        }
        app.router.workspace = .todo
        let model = StartingPointModel(app: app, initial: "preparing", kind: "bundle", endsWait: true)
        let more = await model.checkOnce()
        XCTAssertFalse(more)
        XCTAssertTrue(model.waitEnded)
        XCTAssertTrue(calls.contains("GET /api/dashboard/"))
        XCTAssertEqual(app.router.workspace, .todo, "no profile opens")
        XCTAssertEqual(PrefillText.afterWait(app.user),
                       "Your starting point is still being prepared. It will appear when it is ready.")
        XCTAssertEqual(StartingPointModel.text("preparing", kind: "bundle", inFlow: true),
                       "Your public tweets and the profile drafted from them are on their way into your Loore. "
                       + "This can take a few minutes.")
    }

    func testANothingFoundSaysSo() async throws {
        try signIn(["starting_point": ["status": "checking"]])
        StubURLProtocol.install { _ in .json(200, #"{"starting_point":null,"approved":true,"prefill_refused":"nothing_found"}"#) }
        let model = StartingPointModel(app: app, initial: "checking")
        let more = await model.checkOnce()
        XCTAssertFalse(more)
        XCTAssertEqual(model.refused, "nothing_found")
    }

    /// A.202 review: a check that has not answered within the limit lets the
    /// person on; a Yes that found nothing says so on Home.
    func testAfterTheWaitTheLineThatFits() throws {
        try signIn(["prefill_consent": "yes",
                    "starting_point": ["status": "checking", "waited_out": true]])
        XCTAssertEqual(PrefillText.afterWait(app.user),
                       "Your starting point is still being prepared. It will appear when it is ready.")
        XCTAssertFalse(app.user?.startingPoint?.keepsWaiting == true)
        try signIn(["prefill_consent": "yes", "prefill_refused": "nothing_found"])
        XCTAssertEqual(PrefillText.afterWait(app.user),
                       "Loore did not find your tweets in the Community Archive. To bring them in, upload your "
                       + "X archive on the Import page.")
        try signIn(["prefill_consent": "no", "prefill_refused": "nothing_found"])
        XCTAssertNil(PrefillText.afterWait(app.user))
    }

    /// A.202 review: the notice is shown once on this phone too.
    func testTheEmptyNoticeIsMarkedSeenPerAccount() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "EmptyNoticeTests"))
        defaults.removePersistentDomain(forName: "EmptyNoticeTests")
        XCTAssertFalse(EmptyAccountNotice.seenHere(7, defaults: defaults))
        EmptyAccountNotice.markSeen(7, defaults: defaults)
        XCTAssertTrue(EmptyAccountNotice.seenHere(7, defaults: defaults))
        XCTAssertFalse(EmptyAccountNotice.seenHere(8, defaults: defaults))
        defaults.removePersistentDomain(forName: "EmptyNoticeTests")
    }

    /// Review of PR 920: a truly empty account meets the notice once; the user
    /// is read again before it shows.
    func testATrulyEmptyAccountMeetsTheNoticeOnce() async throws {
        try signIn(["approved": true, "empty_account_notice": true])
        StubURLProtocol.install { _ in
            .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"empty_account_notice":true}}"#)
        }
        let shown = await EmptyAccountNotice.shows(app, defaults: defaults)
        XCTAssertTrue(shown)
        XCTAssertEqual(calls.filter { $0 == "GET /api/dashboard/" }.count, 1, "read again before it shows")
        // Decided while the Terms (or another modal) are showing: not marked, server not told.
        XCTAssertFalse(EmptyAccountNotice.seenHere(5, defaults: defaults))
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(calls.contains("POST /api/dashboard/empty-notice"))
        // Presented: marked and told, once.
        EmptyAccountNotice.present(app, defaults: defaults)
        EmptyAccountNotice.present(app, defaults: defaults)
        XCTAssertTrue(EmptyAccountNotice.seenHere(5, defaults: defaults))
        for _ in 0..<50 where !calls.contains("POST /api/dashboard/empty-notice") {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(calls.filter { $0 == "POST /api/dashboard/empty-notice" }.count, 1)
        let again = await EmptyAccountNotice.shows(app, defaults: defaults)
        XCTAssertFalse(again, "once")
        XCTAssertEqual(calls.filter { $0 == "GET /api/dashboard/" }.count, 1, "seen: not read again")
        try signIn(["approved": true])
        let none = await EmptyAccountNotice.shows(app, defaults: defaults)
        XCTAssertFalse(none, "the server does not say so")
    }

    /// Review of PR 920: the person answers the first question, writes a reply
    /// and goes to Home. The user the app held still said the account was
    /// empty; Home reads it again and shows nothing.
    func testAfterTheFirstAnswerAndAReplyHomeSaysNothing() async throws {
        try signIn(["approved": true, "terms_up_to_date": true, "empty_account_notice": true, "has_own_entries": false,
                    "free_period": ["state": "running", "days": 14, "source": "signup",
                                    "question": ["text": "Q?", "pending": true]]])
        StubURLProtocol.install { request in
            let wrote = StubURLProtocol.requests.contains {
                $0.httpMethod == "POST" && $0.url?.path(percentEncoded: true) == "/api/nodes/"
            }
            switch (request.httpMethod ?? "", request.url?.path(percentEncoded: true) ?? "") {
            case ("POST", "/api/free-period/reflection"):
                return .json(201, #"{"created":true,"question_node_id":12,"free_period":{"state":"running","days":14,"source":"signup","question":{"text":"Q?","node_id":12,"pending":false}}}"#)
            case ("POST", "/api/nodes/"):
                return .json(201, #"{"id":13,"privacy_level":"private"}"#)
            case ("GET", "/api/dashboard/"):
                return .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"empty_account_notice":\#(!wrote)}}"#)
            default:
                return .json(404, #"{"error":"No draft"}"#)
            }
        }
        try await app.openFirstQuestion(byVoice: false)
        XCTAssertTrue(app.user?.emptyAccountNotice == true, "the app still holds the old answer")
        XCTAssertTrue(app.user?.firstQuestionWaits == true)
        let reply = NodeFormModel(config: NodeFormConfig(parentId: 12), app: app, defaults: defaults)
        await reply.start()
        reply.content = "My first answer."
        await reply.submit()
        XCTAssertTrue(calls.contains("POST /api/nodes/"))
        XCTAssertFalse(app.user?.firstQuestionWaits ?? true, "answered: Home's cards open as always")
        XCTAssertEqual(app.user?.homeQuestion, "What's on your mind?")
        let shown = await EmptyAccountNotice.shows(app, defaults: defaults)
        XCTAssertFalse(shown, "Home: no notice")
        XCTAssertFalse(EmptyAccountNotice.seenHere(5, defaults: defaults))
        XCTAssertFalse(app.user?.emptyAccountNotice == true)
    }

    /// A.202: the empty-account notice tells the server once.
    func testTheEmptyNoticeTellsTheServer() async throws {
        StubURLProtocol.install { _ in .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true}}"#) }
        EmptyAccountNotice.tellServer(app)
        for _ in 0..<50 where !calls.contains("POST /api/dashboard/empty-notice") {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertTrue(calls.contains("POST /api/dashboard/empty-notice"))
    }

    /// Peter, 17 December 2026: "the card's text is good, but it should be a
    /// modal". The dialog keeps the card's words (its title and its text),
    /// offers Import and Not now, and waits while another modal of the app is
    /// on screen: the Terms, the Updates sheet, a web page's sheet.
    func testTheEmptyNoticeDialogKeepsTheWordsAndWaitsForOtherModals() throws {
        XCTAssertEqual(PrefillText.emptyNoticeTitle, "Your Loore is new and empty.")
        XCTAssertEqual(PrefillText.emptyNoticeBody,
                       "You can bring what you have already written: an export of your ChatGPT or Claude "
                       + "conversations, your X archive, or notes as Markdown, Word or PDF.")
        XCTAssertEqual(PrefillText.emptyNotice, PrefillText.emptyNoticeTitle + " " + PrefillText.emptyNoticeBody)
        XCTAssertEqual(PrefillText.emptyNoticeLink, "Import")
        XCTAssertEqual(PrefillText.emptyNoticeNotNow, "Not now")

        try signIn(["approved": true, "terms_up_to_date": true, "empty_account_notice": true])
        app.pendingUpdates = nil
        app.router.presentedWeb = nil
        XCTAssertFalse(EmptyAccountNotice.waits(app), "nothing else on screen")
        try signIn(["approved": true, "terms_up_to_date": false, "empty_account_notice": true])
        XCTAssertTrue(EmptyAccountNotice.waits(app), "the Terms first")
        try signIn(["approved": true, "terms_up_to_date": true, "empty_account_notice": true])
        app.pendingUpdates = UpdatesPayload()
        XCTAssertTrue(EmptyAccountNotice.waits(app), "the Updates sheet first")
        app.pendingUpdates = nil
        app.router.presentedWeb = WebPresentation(url: URL(string: "https://loore.test/terms")!, kind: .safari)
        XCTAssertTrue(EmptyAccountNotice.waits(app), "a web page's sheet first")
        app.router.presentedWeb = nil
        XCTAssertFalse(EmptyAccountNotice.waits(app))
    }

    /// Peter, 2026-12-15: a prepared account whose owner got no letter is told
    /// once on Home; the words are the web's (PreparedAccountNotice.test.js).
    func testThePreparedNoticeHasTheWebsWords() {
        let rest = "so that you begin with your own words. No other user can read them. If you do not want them, "
            + "\"Delete all my content\" on the Account page removes them."
        XCTAssertEqual(PrefillText.preparedNotice(PreparedNotice(profile: true, intentions: true)),
                       "Loore started your account from your public tweets and drafted a profile and a list of "
                       + "intentions from them, " + rest)
        XCTAssertEqual(PrefillText.preparedNotice(PreparedNotice(profile: true)),
                       "Loore started your account from your public tweets and drafted a profile from them, " + rest)
        XCTAssertEqual(PrefillText.preparedNotice(PreparedNotice()),
                       "Loore started your account from your public tweets, " + rest)
        XCTAssertEqual(PrefillText.preparedLink, "Account")
        XCTAssertEqual(PrefillText.preparedDismiss, "Got it")
    }

    /// The user carries the notice; Home shows it once on this phone, and the
    /// server is told.
    func testThePreparedNoticeShowsOnceAndTellsTheServer() async throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "PreparedNoticeTests"))
        defaults.removePersistentDomain(forName: "PreparedNoticeTests")
        try signIn(["approved": true, "prepared_account_notice": ["profile": true, "intentions": false]])
        XCTAssertEqual(app.user?.preparedAccountNotice, PreparedNotice(profile: true, intentions: false))
        XCTAssertEqual(PreparedAccountNotice.shows(app, defaults: defaults), PreparedNotice(profile: true))
        XCTAssertTrue(PreparedAccountNotice.seenHere(5, defaults: defaults))
        XCTAssertFalse(PreparedAccountNotice.seenHere(8, defaults: defaults))
        XCTAssertNil(PreparedAccountNotice.shows(app, defaults: defaults), "once")
        try signIn(["approved": true])
        XCTAssertNil(app.user?.preparedAccountNotice)
        defaults.removePersistentDomain(forName: "PreparedNoticeTests")
        XCTAssertNil(PreparedAccountNotice.shows(app, defaults: defaults), "the server does not say so")
        StubURLProtocol.install { _ in .json(200, #"{"user":{"id":5,"username":"seowriter","approved":true}}"#) }
        PreparedAccountNotice.tellServer(app)
        for _ in 0..<50 where !calls.contains("POST /api/dashboard/prepared-notice") {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertTrue(calls.contains("POST /api/dashboard/prepared-notice"))
        defaults.removePersistentDomain(forName: "PreparedNoticeTests")
    }

    func testTheTextIsTheWebsText() {
        XCTAssertEqual(StartingPointModel.title("preparing"), "Preparing your starting point…")
        XCTAssertEqual(StartingPointModel.text("preparing"),
                       "Your public tweets and the profile drafted from them are on their way into your Loore. "
                       + "This can take a few minutes; your profile opens here when it's ready.")
        XCTAssertEqual(StartingPointModel.text("failed"),
                       "Something went wrong while bringing it in. We've been alerted and will set it up for you.")
    }
}

/// ConfirmEmailPage.test.js (the app is always signed in here).
@MainActor
final class ConfirmEmailModelTests: StubbedAppTestCase {
    func testPostsTheTokenOnceAndUpdatesTheUser() async throws {
        StubURLProtocol.install { _ in .json(200, #"{"message":"Email confirmed.","email":"new@example.com","pending_email":null,"pending_email_expired":false}"#) }
        let model = ConfirmEmailModel(app: app, token: "tok123")
        model.startOnce()
        let first = model.confirmTask
        model.startOnce()
        XCTAssertEqual(model.confirmTask, first, "the second call starts nothing")
        await model.confirmTask?.value
        XCTAssertEqual(calls, ["POST /api/dashboard/email/confirm"])
        XCTAssertEqual(body(of: "POST /api/dashboard/email/confirm")?["token"] as? String, "tok123")
        XCTAssertEqual(model.state, .confirmed(email: "new@example.com"))
        XCTAssertEqual(model.heading, "Email confirmed")
        XCTAssertEqual(app.user?.email, "new@example.com")
        XCTAssertEqual(model.backLabel, "Back to your account")
    }

    func testAWaitlistedAccountContinues() throws {
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, #"{"id":5,"username":"seowriter","approved":false}"#))
        XCTAssertEqual(ConfirmEmailModel(app: app, token: "t").backLabel, "Continue")
    }

    func testOtherAccountSaysWhoseSessionThisIs() async throws {
        StubURLProtocol.install { _ in .json(403, #"{"error":"This confirmation link was requested from a different Loore account. Sign in to that account to use it.","reason":"other_account"}"#) }
        let model = ConfirmEmailModel(app: app, token: "tok")
        model.startOnce()
        await model.confirmTask?.value
        XCTAssertEqual(model.heading, "Not confirmed")
        XCTAssertTrue(model.body.hasSuffix(" You are signed in as @seowriter."))
        XCTAssertEqual(model.action, .signOut)
    }

    func testNoAnswerOffersTryAgainWhichPostsAgain() async throws {
        StubURLProtocol.install { _ in StubResponse(status: 200, failWith: URLError(.notConnectedToInternet)) }
        let model = ConfirmEmailModel(app: app, token: "tok")
        model.startOnce()
        // Awaited, not timed. Under Xcode, CFNetwork's "Task finished with
        // error" log line goes to stderr from the session's queue before the
        // completion is delivered; on CI that stderr stalled and the answer
        // came 13 s late.
        await model.confirmTask?.value
        XCTAssertEqual(model.action, .retry)
        model.confirm()
        await model.confirmTask?.value
        XCTAssertEqual(calls.count, 2)
        XCTAssertEqual(model.action, .retry)
    }

    func testWithoutATokenNothingIsPosted() async throws {
        let model = ConfirmEmailModel(app: app, token: nil)
        model.startOnce()
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(model.heading, "This link is incomplete")
        XCTAssertEqual(model.action, .back)
    }

    func testPastedLinkParsing() {
        XCTAssertEqual(ConfirmEmailLink.token(from: " https://loore.org/confirm-email?token=abc123def456ghi789 "), "abc123def456ghi789")
        XCTAssertEqual(ConfirmEmailLink.token(from: "/confirm-email?token=xyz"), "xyz")
        XCTAssertEqual(ConfirmEmailLink.token(from: "abcdefghijklmnop-_"), "abcdefghijklmnop-_")
        XCTAssertNil(ConfirmEmailLink.token(from: "https://loore.org/confirm-email"))
        XCTAssertNil(ConfirmEmailLink.token(from: "hello there"))
    }
}

/// ProfileGenerationWatcher.test.js and the outcome rules (map E §10).
@MainActor
final class ProfileGenerationWatcherTests: XCTestCase {
    private func watcher() -> (ProfileGenerationWatcher, () -> [String], () -> Int) {
        let w = ProfileGenerationWatcher()
        var toasts: [String] = []
        var cleared = 0
        w.showToast = { text, _ in toasts.append(text) }
        w.clearUserFlags = { cleared += 1 }
        w.fetch = { _, _ in try await Task.sleep(nanoseconds: 60_000_000_000); throw CancellationError() }
        w.start()
        return (w, { toasts }, { cleared })
    }

    private static let mergeRunning = ProfileProgress(
        running: true, source: "merge", status: "progress", progress: 95, message: "Integrating profile versions",
        mergeId: 7, latestProfile: .init(id: 1))

    /// #731: the payload's `profile_merge_pending` starts the watcher, as the
    /// build flags do; when the late merge saves its version, the usual toast.
    func testALateMergeIsFollowedAndItsVersionSaysUpdated() throws {
        let w = ProfileGenerationWatcher()
        var toasts: [String] = []
        w.showToast = { text, _ in toasts.append(text) }
        w.fetch = { _, _ in try await Task.sleep(nanoseconds: 60_000_000_000); throw CancellationError() }
        let user = try decode(CurrentUser.self, #"{"id":5,"approved":true,"profile_merge_pending":true}"#)
        XCTAssertTrue(user.profileMergePending)
        w.userLoaded(user)
        XCTAssertTrue(w.active)
        w.handle(Self.mergeRunning)
        XCTAssertEqual(w.mergeId, 7, "the poll after it ends asks with its id")
        XCTAssertEqual(ProfilePage.progressLabel(w.progress), "Integrating profile versions", "one call: no percentage")
        XCTAssertEqual(w.handle(ProfileProgress(running: false, status: "completed", latestProfile: .init(id: 2))),
                       .completed)
        XCTAssertEqual(toasts, ["Your profile has been updated ✓"])
        XCTAssertNil(w.mergeId)
        w.stop()
    }

    func testALateMergeEndingWithoutAVersionSaysNothing() {
        let (w, toasts, cleared) = watcher()
        w.handle(Self.mergeRunning)
        // Even when another version landed (the person's own edit won over the
        // merge): the endpoint's `unchanged` decides.
        XCTAssertNil(w.handle(ProfileProgress(running: false, status: "unchanged", latestProfile: .init(id: 2))))
        XCTAssertTrue(toasts().isEmpty)
        XCTAssertEqual(w.doneCount, 1)
        XCTAssertEqual(cleared(), 1)
        XCTAssertFalse(w.active)
        w.stop()
    }

    /// A batch build saves its version while a late merge still runs, and the merge
    /// then ends without one: the build's toast still comes, as when no merge runs.
    func testABatchBuildSeenBeforeAnUnchangedMergeKeepsItsToast() {
        let (w, toasts, _) = watcher()
        w.handle(ProfileProgress(running: true, source: "batch", status: "progress", latestProfile: .init(id: 1)))
        w.handle(ProfileProgress(running: true, source: "merge", status: "progress", message: "Integrating profile versions",
                                 mergeId: 7, latestProfile: .init(id: 2)))
        XCTAssertEqual(w.handle(ProfileProgress(running: false, status: "unchanged", latestProfile: .init(id: 2))),
                       .completed)
        XCTAssertEqual(toasts(), ["Your profile has been updated ✓"])
        w.stop()
    }

    /// As after a usual build: an app opened once the merge has ended gets no
    /// running flag, so nothing is followed and no toast comes.
    func testNoRunningFlagStartsNothing() throws {
        let w = ProfileGenerationWatcher()
        let user = try decode(CurrentUser.self, #"{"id":5,"approved":true}"#)
        XCTAssertFalse(user.profileMergePending)
        w.userLoaded(user)
        XCTAssertFalse(w.active)
    }

    func testThePollAsksWithTheTaskAndTheMerge() throws {
        XCTAssertEqual(ProfileGenerationWatcher.query(taskId: nil, mergeId: nil), [])
        XCTAssertEqual(ProfileGenerationWatcher.query(taskId: nil, mergeId: 7),
                       [URLQueryItem(name: "merge_id", value: "7")])
        XCTAssertEqual(ProfileGenerationWatcher.query(taskId: "t1", mergeId: 7),
                       [URLQueryItem(name: "task_id", value: "t1"), URLQueryItem(name: "merge_id", value: "7")])
        let answer = try decode(ProfileProgress.self, #"{"running":true,"source":"merge","status":"progress","merge_id":7}"#)
        XCTAssertEqual(answer.mergeId, 7)
    }

    func testGivingUpOnErrorsWithStaleRunningDataIsQuiet() {
        let (w, toasts, cleared) = watcher()
        w.handle(ProfileProgress(running: true, source: "batch", status: "progress", message: "Generating profile"))
        w.gaveUp()
        XCTAssertEqual(w.doneCount, 1)
        XCTAssertTrue(toasts().isEmpty, "no toast when polling gave up")
        XCTAssertEqual(cleared(), 1)
        XCTAssertFalse(w.active)
        w.stop()
    }

    func testAFailedAnswerIsHandledOnce() {
        let (w, toasts, _) = watcher()
        XCTAssertEqual(w.handle(ProfileProgress(running: false, status: "failed", error: "boom")), .failed)
        XCTAssertNil(w.handle(ProfileProgress(running: false, status: "failed", error: "boom")), "inactive afterwards")
        XCTAssertEqual(toasts(), ["Profile generation failed"])
        XCTAssertEqual(w.doneCount, 1)
        w.stop()
    }

    func testIdleWithANewVersionCompletes() {
        let (w, toasts, _) = watcher()
        w.handle(ProfileProgress(running: true, source: "sync", status: "progress", progress: 40, message: "Writing",
                                 taskId: "t1", latestProfile: .init(id: 1)))
        XCTAssertEqual(w.progress?.message, "Writing")
        XCTAssertEqual(w.handle(ProfileProgress(running: false, status: "idle", latestProfile: .init(id: 2))), .completed)
        XCTAssertEqual(toasts(), ["Your profile has been updated ✓"])
        w.stop()
    }

    func testIdleAfterRunningWithoutANewVersionStalled() {
        let (w, toasts, _) = watcher()
        w.handle(ProfileProgress(running: true, source: "batch", status: "progress", latestProfile: .init(id: 1)))
        XCTAssertEqual(w.handle(ProfileProgress(running: false, status: "idle", latestProfile: .init(id: 1))), .stalled)
        XCTAssertEqual(toasts(), ["Profile generation stopped before finishing — it will be retried in the background"])
        w.stop()
    }

    func testIdleWithoutEverRunningIsAStaleFlag() {
        let (w, toasts, _) = watcher()
        XCTAssertNil(w.handle(ProfileProgress(running: false, status: "idle")))
        XCTAssertTrue(toasts().isEmpty)
        XCTAssertEqual(w.doneCount, 1)
        w.stop()
    }
}

/// ReadReply.test.js and FeedPicks.test.js.
@MainActor
final class ReadReplyTests: StubbedAppTestCase {
    private func window(excluded: Int) throws -> ReadWindow {
        try decode(ReadWindow.self, """
        {"window_start":"2026-09-20T08:00:00Z","window_end":"2026-09-21T08:00:00Z","tweets":1234,"accounts":56,"excluded":\(excluded)}
        """)
    }

    func testWindowLineStatesTheRangeTheCountsAndWhatWasLeftOut() throws {
        let w = try window(excluded: 7)
        let from = LooreDateFormat.dateTime(w.windowStart)
        let to = LooreDateFormat.dateTime(w.windowEnd)
        XCTAssertEqual(ReadWindowLine.text(w),
                       "Tweets from \(from) to \(to) (your time): 1,234 by 56 accounts. 7 you had already read were left out.")
        XCTAssertFalse(ReadWindowLine.text(try window(excluded: 0))!.contains("left out"))
        XCTAssertNil(ReadWindowLine.text(try decode(ReadWindow.self, #"{"tweets":3}"#)), "no line without a window")
    }

    func testWindowLineSaysWhenTheArchiveWasStale() throws {
        // #688: the server sets export_stale when the newest tweet was over 36 hours old.
        let utc = TimeZone(identifier: "UTC")!
        let stale = try decode(ReadWindow.self, """
        {"window_start":"2026-11-02T12:00:00Z","window_end":"2026-11-03T12:00:00Z","tweets":900,"accounts":120,"excluded":0,"export_stale":true}
        """)
        XCTAssertEqual(stale.exportStale, true)
        XCTAssertTrue(ReadWindowLine.text(stale, timeZone: utc)!.hasSuffix(
            " The newest tweets available are from November 3; the archive's daily export has not updated since."))
        let fresh = try decode(ReadWindow.self, """
        {"window_start":"2026-11-02T12:00:00Z","window_end":"2026-11-03T12:00:00Z","tweets":900,"accounts":120,"excluded":0,"export_stale":false}
        """)
        XCTAssertFalse(ReadWindowLine.text(fresh, timeZone: utc)!.contains("newest tweets available"))
        XCTAssertNil(ReadWindowLine.staleExportNote(try window(excluded: 0)), "older servers send no flag")
    }

    func testAReadOfPartOfAStaleDayNamesTheArchivesNewestTweet() throws {
        // #717: the bounds are the part's own; newest_at is the day's end.
        let utc = TimeZone(identifier: "UTC")!
        let part = try decode(ReadWindow.self, """
        {"window_start":"2026-11-01T20:00:00Z","window_end":"2026-11-02T06:00:00Z","newest_at":"2026-11-03T12:00:00Z",\
        "tweets":6000,"accounts":900,"excluded":0,"export_stale":true}
        """)
        XCTAssertTrue(ReadWindowLine.text(part, timeZone: utc)!.hasSuffix(
            ": 6,000 by 900 accounts. The newest tweets available are from November 3; the archive's daily export has not updated since."))
    }

    func testCancelledLineSaysWhyToTheOwnerOnly() throws {
        // The server sends llm_task_error to the reply's owner only.
        let owners = try decode(NodeDetail.self, """
        {"id":50,"content":"This read was cancelled.","node_type":"llm","llm_task_status":"cancelled",\
        "llm_task_error":"The monthly spend cap was reached, so nothing was billed."}
        """)
        XCTAssertEqual(owners.llmTaskStatus, .cancelled)
        XCTAssertEqual(ReadCancelledLine.text(owners.llmTaskError),
                       "The monthly spend cap was reached, so nothing was billed.")
        let theirs = try decode(NodeDetail.self, """
        {"id":50,"content":"This read was cancelled.","node_type":"llm","llm_task_status":"cancelled"}
        """)
        XCTAssertNil(theirs.llmTaskError)
        XCTAssertNil(ReadCancelledLine.text(theirs.llmTaskError), "no line for anyone else")
        XCTAssertNil(ReadCancelledLine.text("  "))
    }

    func testTailStates() {
        XCTAssertEqual(ReadReplyTail.stateText(unread: 3, total: 3, loaded: true), "3 unread")
        XCTAssertEqual(ReadReplyTail.stateText(unread: 1, total: 3, loaded: true), "1 of 3 unread")
        XCTAssertEqual(ReadReplyTail.stateText(unread: 0, total: 3, loaded: true), "All read.")
        XCTAssertNil(ReadReplyTail.stateText(unread: 2, total: 3, loaded: false), "silent before the quotes load")
        XCTAssertNil(ReadReplyTail.stateText(unread: 0, total: 0, loaded: true))
    }

    func testMarkAllAnswerDecodes() throws {
        let answer = try decode(FeedPicksReadAnswer.self, #"{"node_id":9,"read_at":{"11":"2026-09-30T10:00:00Z","12":"2026-09-30T10:00:01Z"}}"#)
        XCTAssertEqual(answer.readAt.keys.sorted(), [11, 12])
    }

    private func picksModel(read: Bool, shared: Bool = false) -> FeedPicksModel {
        let model = FeedPicksModel(nodeId: 9, app: app)
        let item = ExternalItem(id: 11, source: "read_pick", authorHandle: "a", url: "https://x.com/a/status/1",
                                readAt: read ? Date(timeIntervalSince1970: 1) : nil, feedback: shared ? "good" : nil,
                                feedbackShared: shared)
        model.setForTesting([FeedPicksAnswer.Pick(rank: 1, relevance: 80, recommended: true, pickedBy: nil, why: "w", item: item)])
        return model
    }

    func testOpenOnXLogsTheOpenAndMarksThePickRead() async throws {
        let model = picksModel(read: false)
        StubURLProtocol.install { _ in .json(200, #"{"id":11,"read_at":"2026-09-30T10:00:00Z"}"#) }
        await model.openedOnX(0)
        XCTAssertEqual(calls, ["POST /api/external/items/11/read"])
        let sent = body(of: "POST /api/external/items/11/read")
        XCTAssertEqual(sent?["node_id"] as? Int, 9)
        XCTAssertEqual(sent?["via"] as? String, "open")
        XCTAssertNotNil(model.picks?.first?.item.readAt)
        XCTAssertEqual(model.unread, 0)
    }

    func testOpeningAnAlreadyReadPickStillLogsTheOpen() async throws {
        let model = picksModel(read: true)
        StubURLProtocol.install { _ in .json(200, #"{"id":11,"read_at":"1970-01-01T00:00:01Z"}"#) }
        await model.openedOnX(0)
        XCTAssertEqual(calls, ["POST /api/external/items/11/read"])
        XCTAssertNotNil(model.picks?.first?.item.readAt)
    }

    func testAVerdictMarksThePickReadAndIsNoLongerShared() {
        let model = picksModel(read: false, shared: true)
        model.feedbackChanged(0, verdict: "bad", readAt: Date())
        XCTAssertEqual(model.picks?.first?.item.feedback, "bad")
        XCTAssertEqual(model.picks?.first?.item.feedbackShared, false)
        XCTAssertNotNil(model.picks?.first?.item.readAt)
    }
}

/// The todo save rules: a tick and the row "+" are saved on the version the
/// page shows (#795); quick-add re-fetches right before its PATCH (design doc §10).
@MainActor
final class TodoModelTests: StubbedAppTestCase {
    private let shown = "## Today\n\n- [ ] water the plants\n"
    private let fresher = "## Today\n\n- [ ] water the plants\n- [ ] added by the AI\n"

    private func model(serverContent: String, patchStatus: Int = 200) async -> TodoModel {
        let m = TodoModel(app: app)
        StubURLProtocol.install { [shown] request in
            if request.httpMethod == "GET" {
                return .json(200, json(["todo": ["id": 1, "content": shown, "version_number": 1]]))
            }
            return .json(404, #"{"error":"no stub"}"#)
        }
        await m.fetch()
        StubURLProtocol.install { request in
            if request.httpMethod == "GET" {
                return .json(200, json(["todo": ["id": 1, "content": serverContent, "version_number": 1]]))
            }
            if patchStatus != 200 { return .json(patchStatus, #"{"error":"No todo exists to update"}"#) }
            let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
            return .json(200, json(["todo": ["id": 1, "content": sent?["content"] ?? "", "version_number": 1]]))
        }
        return m
    }

    /// #795: no re-fetch; the tick is made on the list the page shows.
    func testATickIsSavedOnTheShownListWithoutARefetch() async {
        let m = await model(serverContent: fresher)
        let item = TodoSections.parse(m.todo?.content).first!.items.first!
        await m.toggle(item)
        // Requests since the page loaded (installing a stub starts the list).
        XCTAssertEqual(calls, ["PATCH /api/todo/"])
        XCTAssertEqual(body(of: "PATCH /api/todo/")?["content"] as? String,
                       "## Today\n\n- [x] water the plants\n")
    }

    func testQuickAddRefetchesAndGoesOnTheFreshContent() async {
        let m = await model(serverContent: fresher)
        let ok = await m.quickAdd("buy bread")
        XCTAssertTrue(ok)
        XCTAssertEqual(calls.suffix(2), ["GET /api/todo/", "PATCH /api/todo/"])
        XCTAssertEqual(body(of: "PATCH /api/todo/")?["content"] as? String,
                       "## Today\n\n- [ ] water the plants\n- [ ] added by the AI\n- [ ] buy bread\n",
                       "the AI's item survives")
    }

    func testQuickAddGoesToTheEndOfToday() async {
        let m = await model(serverContent: shown)
        let ok = await m.quickAdd("buy bread")
        XCTAssertTrue(ok)
        XCTAssertEqual(body(of: "PATCH /api/todo/")?["content"] as? String,
                       "## Today\n\n- [ ] water the plants\n- [ ] buy bread\n")
    }

    func testAFailedSaveRevertsAndSaysWhy() async {
        let m = await model(serverContent: shown, patchStatus: 404)
        let item = TodoSections.parse(m.todo?.content).first!.items.first!
        await m.toggle(item)
        XCTAssertEqual(m.todo?.content, shown)
        XCTAssertEqual(app.toasts.toasts.last?.message, "Couldn't save change — reverted (No todo exists to update)")
    }

    // MARK: Revisions (#476, #477)

    private func sentBodies(_ method: String) -> [[String: Any]] {
        StubURLProtocol.requests.filter { $0.httpMethod == method }.compactMap { request in
            request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        }
    }

    /// #795: a merge saved a new version after the page loaded. The tick's
    /// PATCH (with the shown version's revision) is refused; the tick is undone,
    /// nothing more is sent, and a toast says there is a newer version.
    func testATickRefusedForAStaleListIsUndone() async {
        let m = TodoModel(app: app)
        StubURLProtocol.install { [shown] _ in .json(200, json(["todo": todoJSON(shown, "r1")])) }
        await m.fetch()
        StubURLProtocol.install { [fresher] request in
            if request.httpMethod == "GET" { return .json(200, json(["todo": todoJSON(fresher, "r2", id: 2)])) }
            return todoChanged(todoJSON(fresher, "r2", id: 2))
        }
        let item = TodoSections.parse(m.todo?.content).first!.items.first!
        await m.toggle(item)
        let bodies = sentBodies("PATCH")
        XCTAssertEqual(bodies.count, 1)
        XCTAssertEqual(bodies.first?["base_revision"] as? String, "r1")
        XCTAssertEqual(m.todo?.content, shown, "undone; the page keeps its list")
        XCTAssertEqual(app.toasts.toasts.last?.message, TodoModel.newerTodoMessage)
        XCTAssertEqual(calls, ["PATCH /api/todo/"], "no re-fetch")
    }

    /// Two quick ticks on a list that changed elsewhere: the first is refused,
    /// the second (made on the same version) is undone with it, one toast.
    func testTicksWaitingBehindARefusedOneAreUndoneWithIt() async {
        let m = TodoModel(app: app)
        let two = "## Today\n\n- [ ] water the plants\n- [ ] feed the cat\n"
        StubURLProtocol.install { _ in .json(200, json(["todo": todoJSON(two, "r1")])) }
        await m.fetch()
        StubURLProtocol.install { [fresher] _ in todoChanged(todoJSON(fresher, "r2", id: 2)) }
        let items = TodoSections.parse(m.todo?.content).first!.items
        async let first: Void = m.toggle(items[0])
        async let second: Void = m.toggle(items[1])
        _ = await (first, second)
        XCTAssertEqual(sentBodies("PATCH").count, 1)
        XCTAssertEqual(m.todo?.content, two)
        XCTAssertEqual(app.toasts.toasts.count, 1)
    }

    /// Quick-add keeps #430: refused for a stale list, it is added to the
    /// newest list the 409 carries and saved again.
    func testAQuickAddRefusedForAStaleListGoesOnTheNewestList() async {
        let m = TodoModel(app: app)
        StubURLProtocol.install { [shown] _ in .json(200, json(["todo": todoJSON(shown, "r1")])) }
        await m.fetch()
        let patches = Counter()
        StubURLProtocol.install { [shown, fresher] request in
            if request.httpMethod == "GET" { return .json(200, json(["todo": todoJSON(shown, "r1")])) }
            if patches.next() == 1 { return todoChanged(todoJSON(fresher, "r2", id: 2)) }
            let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
            return .json(200, json(["todo": todoJSON(sent?["content"] as? String ?? "", "r3", id: 2)]))
        }
        let ok = await m.quickAdd("buy bread")
        XCTAssertTrue(ok)
        let bodies = sentBodies("PATCH")
        XCTAssertEqual(bodies.count, 2)
        XCTAssertEqual(bodies.last?["base_revision"] as? String, "r2")
        let expected = "## Today\n\n- [ ] water the plants\n- [ ] added by the AI\n- [ ] buy bread\n"
        XCTAssertEqual(bodies.last?["content"] as? String, expected, "the merge's item survives")
        XCTAssertEqual(m.todo?.content, expected)
        XCTAssertTrue(app.toasts.toasts.isEmpty)
    }

    /// The editor's Save sends the revision it was opened on; a refusal comes
    /// back with the newest version, which is then shown.
    func testASaveFromAStaleEditorReportsTheNewestList() async {
        let m = TodoModel(app: app)
        StubURLProtocol.install { [shown] _ in .json(200, json(["todo": todoJSON(shown, "r1")])) }
        let opened = await m.fetch()
        StubURLProtocol.install { [fresher] _ in todoChanged(todoJSON(fresher, "r2", id: 2)) }
        let result = await m.save("## Today\n\n- [ ] water the plants tonight\n", over: opened)
        XCTAssertEqual(sentBodies("PUT").last?["base_revision"] as? String, "r1")
        XCTAssertEqual(result, .changed(TodoDoc(id: 2, content: fresher, versionNumber: 2, revision: "r2")))
        XCTAssertEqual(m.todo?.content, fresher)
        XCTAssertTrue(app.toasts.toasts.isEmpty)
    }

    /// A second "Show the newest list" keeps the first text too; each goes only
    /// when discarded (review of #492).
    func testKeptTextsStayUntilEachIsDiscarded() {
        let m = TodoModel(app: app)
        m.keep("text A")
        m.keep("text B")
        m.keep("text A")
        XCTAssertEqual(m.keptTexts, ["text A", "text B"])
        m.discardKept(at: 0)
        XCTAssertEqual(m.keptTexts, ["text B"])
    }

    // MARK: Quick edits in a row (review B2)

    /// A stub backend that keeps the PATCHed content; a PATCH whose content
    /// matches `failWhen` is answered with 500.
    private final class TodoServer: @unchecked Sendable {
        private let lock = NSLock()
        private var _content: String
        private let failWhen: (String) -> Bool

        init(_ content: String, failWhen: @escaping (String) -> Bool = { _ in false }) {
            _content = content
            self.failWhen = failWhen
        }

        var content: String {
            lock.lock()
            defer { lock.unlock() }
            return _content
        }

        func answer(_ request: URLRequest) -> StubResponse {
            lock.lock()
            defer { lock.unlock() }
            if request.httpMethod == "PATCH" {
                let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
                let content = sent?["content"] as? String ?? _content
                if failWhen(content) { return .json(500, #"{"error":"Server error"}"#) }
                _content = content
            }
            return .json(200, json(["todo": ["id": 1, "content": _content, "version_number": 1]]))
        }
    }

    private let two = "## Today\n\n- [ ] water the plants\n- [ ] feed the cat\n"

    private func model(on server: TodoServer) async -> TodoModel {
        let m = TodoModel(app: app)
        StubURLProtocol.install { server.answer($0) }
        await m.fetch()
        return m
    }

    func testTwoQuickTicksAreBothSaved() async {
        let server = TodoServer(two)
        let m = await model(on: server)
        let items = TodoSections.parse(m.todo?.content).first!.items
        async let first: Void = m.toggle(items[0])
        async let second: Void = m.toggle(items[1])
        _ = await (first, second)
        let both = "## Today\n\n- [x] water the plants\n- [x] feed the cat\n"
        XCTAssertEqual(server.content, both, "the second tick's PATCH builds on the first one's")
        XCTAssertEqual(m.todo?.content, both)
        XCTAssertEqual(calls, ["GET /api/todo/", "PATCH /api/todo/", "PATCH /api/todo/"])
    }

    func testAQuickAddThenATickKeepsTheNewTask() async {
        let server = TodoServer(two)
        let m = await model(on: server)
        let items = TodoSections.parse(m.todo?.content).first!.items
        async let added = m.quickAdd("buy milk")
        async let ticked: Void = m.toggle(items[1])
        let ok = await added
        _ = await ticked
        XCTAssertTrue(ok)
        let expected = "## Today\n\n- [ ] water the plants\n- [x] feed the cat\n- [ ] buy milk\n"
        XCTAssertEqual(server.content, expected)
        XCTAssertEqual(m.todo?.content, expected)
    }

    func testAFailedEditDoesNotUndoTheNextOne() async {
        // Whichever tap runs first, the PATCH that ticks the plants fails.
        let server = TodoServer(two, failWhen: { $0.contains("- [x] water the plants") })
        let m = await model(on: server)
        let items = TodoSections.parse(m.todo?.content).first!.items
        async let first: Void = m.toggle(items[0])
        async let second: Void = m.toggle(items[1])
        _ = await (first, second)
        let secondOnly = "## Today\n\n- [ ] water the plants\n- [x] feed the cat\n"
        XCTAssertEqual(server.content, secondOnly)
        XCTAssertEqual(m.todo?.content, secondOnly, "only the failed tick is reverted")
        XCTAssertEqual(app.toasts.toasts.last?.message, "Couldn't save change — reverted (Server error)")
    }
}

/// Import: archive reading, bodies, results (map E §7.1).
@MainActor
final class ImportTests: StubbedAppTestCase {
    private var dir: URL!

    override func setUp() async throws {
        try await super.setUp()
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("import-tests-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: dir)
        try await super.tearDown()
    }

    private func zip(_ name: String, _ entries: [String: String]) throws -> URL {
        let url = dir.appendingPathComponent(name)
        let archive = try Archive(url: url, accessMode: .create)
        for (path, text) in entries.sorted(by: { $0.key < $1.key }) {
            let data = Data(text.utf8)
            try archive.addEntry(with: path, type: .file, uncompressedSize: Int64(data.count),
                                 compressionMethod: .deflate) { position, size in
                data.subdata(in: Int(position)..<Int(position) + size)
            }
        }
        return url
    }

    /// Review M3: SwiftUI sets the picker's `isPresented` to false before it calls
    /// `onCompletion`; the importer kind must survive that.
    func testThePickedFileKeepsItsImporterAfterThePickerCloses() {
        let model = ImportModel(app: app)
        model.openPicker(.chatgpt)
        XCTAssertTrue(model.showingPicker)
        model.showingPicker = false // SwiftUI, before onCompletion
        let file = URL(fileURLWithPath: "/tmp/export.zip")
        let pick = model.pickerFinished(.success(file))
        XCTAssertEqual(pick?.url, file)
        XCTAssertEqual(pick?.kind, .chatgpt)
        XCTAssertNil(model.pickerFinished(.success(file)), "used once")
        model.openPicker(.twitter)
        XCTAssertNil(model.pickerFinished(.failure(CocoaError(.fileReadNoPermission))))
    }

    // MARK: A Twitter import that stops reporting (review M8)

    private func twitterModel(status: String) -> ImportModel {
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/twitter/confirm" { return .json(200, #"{"task_id":"t1","total":5}"#) }
            return .json(200, status)
        }
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .twitter, raw: ["import_token": "tok"])
        model.pollInterval = 0.05
        return model
    }

    func testAStalledTwitterImportStopsWithTheCheckYourLogMessage() async {
        let model = twitterModel(status: #"{"status":"running","done":1,"total":5}"#)
        model.stallLimit = 0.3
        await model.confirm()
        XCTAssertEqual(model.error, ImportModel.lostTrackMessage)
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.pollingTask)
    }

    func testTheDialogClosesWhileATwitterImportIsPolled() async {
        let model = twitterModel(status: #"{"status":"queued"}"#)
        let running = Task { await model.confirm() }
        for _ in 0..<40 where !model.pollingTask { try? await Task.sleep(nanoseconds: 25_000_000) }
        XCTAssertTrue(model.pollingTask)
        XCTAssertTrue(model.busy)
        model.closeWhilePolling()
        await running.value
        XCTAssertNil(model.analysis)
        XCTAssertFalse(model.busy)
        XCTAssertNil(model.error)
        XCTAssertEqual(app.toasts.toasts.last?.message, ImportModel.continuesMessage)
        let polls = calls.filter { $0.hasPrefix("GET /api/import/status/") }.count
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(calls.filter { $0.hasPrefix("GET /api/import/status/") }.count, polls, "polling stopped")
    }

    func testTheNamedConversationsFileWins() throws {
        let url = try zip("a.zip", ["export/conversations.json": "[{\"a\":1}]", "export/big.json": "[" + String(repeating: "1,", count: 500) + "1]"])
        let out = try ImportFiles.extractConversations(from: url, into: dir)
        XCTAssertEqual(out.count, 1)
        XCTAssertEqual(try String(contentsOf: out[0], encoding: .utf8), "[{\"a\":1}]")
    }

    func testShardedExportYieldsTheShardsInOrder() throws {
        let url = try zip("s.zip", ["sectioned_conversations.json": "[]", "shared_conversations.json": "[{\"s\":1}]",
                                    "__MACOSX/._conversations.json": "junk",
                                    "conversations-001.json": "[{\"b\":2}]", "conversations-000.json": "[{\"a\":1}]"])
        let out = try ImportFiles.extractConversations(from: url, into: dir)
        XCTAssertEqual(out.map(\.lastPathComponent), ["conversations-000.json", "conversations-001.json"])
        XCTAssertEqual(try out.map { try String(contentsOf: $0, encoding: .utf8) }, ["[{\"a\":1}]", "[{\"b\":2}]"])
    }

    func testOtherwiseTheLargestJSONArray() throws {
        let url = try zip("b.zip", ["x/settings.json": "{\"big\":\"" + String(repeating: "z", count: 900) + "\"}",
                                    "x/chats.json": "[ {\"t\":1} ]\n", "x/small.json": "[]"])
        let out = try ImportFiles.extractConversations(from: url, into: dir)
        XCTAssertEqual(out.count, 1)
        XCTAssertEqual(try String(contentsOf: out[0], encoding: .utf8), "[ {\"t\":1} ]\n")
    }

    func testZipErrorsUseTheWebsWords() throws {
        let notZip = dir.appendingPathComponent("n.zip")
        try Data("not a zip".utf8).write(to: notZip)
        XCTAssertThrowsError(try ImportFiles.extractConversations(from: notZip, into: dir)) {
            XCTAssertEqual($0 as? ImportFiles.Failure, .unreadableZip)
        }
        let noJSON = try zip("c.zip", ["notes/a.md": "# hi"])
        XCTAssertThrowsError(try ImportFiles.extractConversations(from: noJSON, into: dir)) {
            XCTAssertEqual($0 as? ImportFiles.Failure, .noConversations)
        }
        XCTAssertEqual(ImportFiles.message(.unreadableZip, kind: .claude),
                       "Could not read the zip file. Please make sure it's a valid data export.")
        XCTAssertEqual(ImportFiles.message(.noConversations, kind: .chatgpt),
                       "Could not find conversations.json in the zip archive. Please upload the original data export.")
    }

    func testMultipartBodyStreamsTheFile() throws {
        let source = dir.appendingPathComponent("s.json")
        try Data("[1,2]".utf8).write(to: source)
        let body = try ImportFiles.multipartBody(field: "conversations_file", filename: "conversations.json",
                                                 mimeType: "application/json", source: source, into: dir)
        let text = try String(contentsOf: body.url, encoding: .utf8)
        let boundary = body.contentType.components(separatedBy: "boundary=").last!
        XCTAssertTrue(text.hasPrefix("--\(boundary)\r\nContent-Disposition: form-data; name=\"conversations_file\"; filename=\"conversations.json\"\r\nContent-Type: application/json\r\n\r\n[1,2]\r\n--\(boundary)--\r\n"))
    }

    func testExtrasAreIncludedOnlyWhenAsked() throws {
        let url = try zip("e.zip", ["conversations-000.json": "[{\"a\":1}]", "sectioned_conversations.json": "[]",
                                    "group_chats.json": "{\"chats\":[]}", "shared_conversations.json": "[{\"s\":1}]"])
        let plain = try ImportFiles.extractConversations(from: url, into: dir)
        XCTAssertEqual(plain.map(\.lastPathComponent), ["conversations-000.json"])
        let withExtras = try ImportFiles.extractConversations(from: url, into: dir, includeExtras: true)
        XCTAssertEqual(withExtras.map(\.lastPathComponent),
                       ["conversations-000.json", "group_chats.json", "sectioned_conversations.json"])
    }

    func testAnalysisNoticesAreRead() {
        let analysis = ImportAnalysis(kind: .chatgpt, raw: ["notices": ["Group chats aren't imported yet (2 in your export)."]])
        XCTAssertEqual(analysis.notices, ["Group chats aren't imported yet (2 in your export)."])
        XCTAssertEqual(ImportAnalysis(kind: .chatgpt, raw: [:]).notices, [])
    }

    func testMultipartBodyWritesOnePartPerShard() throws {
        let a = dir.appendingPathComponent("a.json"), b = dir.appendingPathComponent("b.json")
        try Data("[1]".utf8).write(to: a)
        try Data("[2]".utf8).write(to: b)
        let body = try ImportFiles.multipartBody(field: "conversations_file", mimeType: "application/json",
                                                 parts: [("conversations-000.json", a), ("conversations-001.json", b)], into: dir)
        let text = try String(contentsOf: body.url, encoding: .utf8)
        let boundary = body.contentType.components(separatedBy: "boundary=").last!
        let head = "Content-Disposition: form-data; name=\"conversations_file\"; filename="
        XCTAssertEqual(text, "--\(boundary)\r\n\(head)\"conversations-000.json\"\r\nContent-Type: application/json\r\n\r\n[1]\r\n"
                       + "--\(boundary)\r\n\(head)\"conversations-001.json\"\r\nContent-Type: application/json\r\n\r\n[2]\r\n--\(boundary)--\r\n")
    }

    /// #593 (Peter, 2026-11-10): the dialog starts at the account's AI usage
    /// setting, again each time a dialog opens, and sends it untouched.
    func testTheDialogOpensAtTheAccountsAIUsage() async throws {
        let model = ImportModel(app: app)
        XCTAssertEqual(model.aiUsage, .chat, "the test account is set to Chat")
        model.aiUsage = .train // picked in an earlier dialog
        StubURLProtocol.install { _ in
            .json(200, #"{"files":[{"name":"a.md"}],"total_files":1,"total_tokens":2,"total_size":6,"errors":[]}"#)
        }
        // A zip of notes: one document is imported without the dialog.
        let file = dir.appendingPathComponent("a.zip")
        try Data("# a".utf8).write(to: file)
        await model.picked(file, kind: .markdown)
        XCTAssertNotNil(model.analysis)
        XCTAssertEqual(model.aiUsage, .chat)
        XCTAssertEqual(model.confirmBody(model.analysis!, onDeleted: nil)["ai_usage"] as? String, "chat")
        XCTAssertEqual(model.confirmBody(model.analysis!, onDeleted: nil)["privacy_level"] as? String, "private")

        app.useForTesting(api: app.api, user: try decode(CurrentUser.self,
            #"{"id":5,"username":"seowriter","approved":true,"default_ai_usage":"none"}"#))
        XCTAssertEqual(ImportModel(app: app).aiUsage, .off)
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self,
            #"{"id":5,"username":"seowriter","approved":true,"default_ai_usage":"train"}"#))
        XCTAssertEqual(ImportModel(app: app).aiUsage, .train)
    }

    func testConfirmBodiesPerImporter() {
        let model = ImportModel(app: app)
        let markdown = ImportAnalysis(kind: .markdown, raw: ["files": [["name": "a.md"]], "total_files": 1])
        var body = model.confirmBody(markdown, onDeleted: nil)
        XCTAssertEqual(body["privacy_level"] as? String, "private", "import defaults: private")
        XCTAssertEqual(body["ai_usage"] as? String, "chat", "import defaults: the account's AI usage (#593)")
        XCTAssertEqual(body["import_type"] as? String, "separate_nodes")
        XCTAssertEqual(body["date_ordering"] as? String, "modified")
        XCTAssertNil(body["on_deleted"])
        let twitter = ImportAnalysis(kind: .twitter, raw: ["import_token": "tok"])
        model.includeReplies = true
        body = model.confirmBody(twitter, onDeleted: "skip")
        XCTAssertEqual(body["import_token"] as? String, "tok")
        XCTAssertEqual(body["include_replies"] as? Bool, true)
        XCTAssertEqual(body["on_deleted"] as? String, "skip")
        // Claude/ChatGPT: the analyzed conversations stay on the server.
        let claude = ImportAnalysis(kind: .claude, raw: ["import_token": "ctok", "total_conversations": 1])
        body = model.confirmBody(claude, onDeleted: nil)
        XCTAssertEqual(body["import_token"] as? String, "ctok")
        XCTAssertNil(body["conversations"])
        XCTAssertNil(body["import_type"])
    }

    // MARK: ChatGPT/Claude imports run in the background (2026-10-20)

    func testAChatGPTImportIsPolledUntilItsResult() async {
        var polls = 0
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/chatgpt/confirm" {
                return .json(202, #"{"task_id":"c1","status":"queued","total":6}"#)
            }
            polls += 1
            return polls == 1
                ? .json(200, #"{"status":"running","done":3,"total":6}"#)
                : .json(200, #"{"status":"completed","done":6,"total":6,"result":{"created":6,"skipped":0,"restored":0,"updated":0}}"#)
        }
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .chatgpt, raw: ["import_token": "tok", "total_messages": 6])
        model.pollInterval = 0.05
        await model.confirm()
        XCTAssertEqual(body(of: "POST /api/import/chatgpt/confirm")?["import_token"] as? String, "tok")
        XCTAssertNil(body(of: "POST /api/import/chatgpt/confirm")?["conversations"])
        XCTAssertTrue(calls.contains("GET /api/import/status/c1"))
        XCTAssertEqual(model.result?.created, 6)
        XCTAssertNil(model.error)
        XCTAssertFalse(model.busy)
    }

    func testAnotherRunningImportShowsTheServersMessage() async {
        StubURLProtocol.install { _ in
            .json(409, #"{"error":"Another import is still running. Wait until it finishes, then try again.","code":"import_running","task_id":"c0"}"#)
        }
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .claude, raw: ["import_token": "tok"])
        await model.confirm()
        XCTAssertEqual(model.error, "Another import is still running. Wait until it finishes, then try again.")
        XCTAssertNil(model.deletedMatches)
        XCTAssertFalse(model.busy)
    }

    func testAFailedClaudeJobSaysWhy() async {
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/claude/confirm" { return .json(202, #"{"task_id":"c2","total":2}"#) }
            return .json(200, #"{"status":"failed","error":"Import data expired — please upload the export again."}"#)
        }
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .claude, raw: ["import_token": "tok"])
        model.pollInterval = 0.05
        await model.confirm()
        XCTAssertEqual(model.error, "Import data expired — please upload the export again.")
        XCTAssertNil(model.result)
    }

    // MARK: The rebuild question after Chat → None (#625)

    private func importAskingToRebuild(answer: StubResponse = .json(202, #"{"profile_update_task_id":null}"#))
        async -> ImportModel {
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/profile-rebuild" { return answer }
            return .json(201, #"{"created":0,"skipped":0,"restored":0,"updated":4,"ask_profile_rebuild":{"token":"signed","entries":4}}"#)
        }
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .markdown, raw: ["files": []])
        await model.confirm()
        return model
    }

    func testTheResultAsksWhetherToRebuildTheProfile() async {
        let model = await importAskingToRebuild()
        let question = try? XCTUnwrap(model.result?.rebuildQuestion)
        XCTAssertEqual(question?.entries, 4)
        XCTAssertEqual(question?.lines.first,
                       "This import set 4 entries that were already in Loore to None, so AI no longer reads them.")
        XCTAssertTrue(question?.lines[1].contains("It may also not") ?? false)
        await model.answerRebuild(true)
        XCTAssertEqual(body(of: "POST /api/import/profile-rebuild")?["token"] as? String, "signed")
        XCTAssertEqual(model.rebuildAnswer, .rebuilding)
    }

    func testKeepingTheProfileSendsNothing() async {
        let model = await importAskingToRebuild()
        await model.answerRebuild(false)
        XCTAssertEqual(model.rebuildAnswer, .kept)
        XCTAssertFalse(calls.contains("POST /api/import/profile-rebuild"))
    }

    func testAYesThatStartedNothingSaysWhy() async {
        let model = await importAskingToRebuild(
            answer: .json(200, #"{"status":"skipped","message":"This question has been answered already, so no rebuild was started."}"#))
        await model.answerRebuild(true)
        XCTAssertEqual(model.rebuildAnswer,
                       .skipped("This question has been answered already, so no rebuild was started."))
    }

    func testARefusedRebuildShowsTheServersReason() async {
        let model = await importAskingToRebuild(
            answer: .json(400, #"{"error":"This question has expired. Your profile stays as it is."}"#))
        await model.answerRebuild(true)
        XCTAssertEqual(model.rebuildAnswer, .failed("This question has expired. Your profile stays as it is."))
    }

    func testAResultWithoutTheQuestionHasNone() {
        XCTAssertNil(ImportResult(["created": 2, "ask_profile_rebuild": NSNull()]).rebuildQuestion)
        XCTAssertNil(ImportResult(["created": 2]).rebuildQuestion)
        XCTAssertEqual(ProfileRebuildQuestion(["token": "t", "entries": 1])?.savedYes,
                       "Your profile will be rebuilt without this entry.")
    }

    func testDeletedContentConflictAsksThenRetriesWithTheChoice() async {
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .markdown, raw: ["files": []])
        var attempt = 0
        StubURLProtocol.install { _ in
            attempt += 1
            return attempt == 1
                ? .json(409, #"{"error":"deleted_content_matches","deleted_matches":2}"#)
                : .json(201, #"{"created":0,"skipped":2,"restored":0,"updated":0}"#)
        }
        await model.confirm()
        XCTAssertEqual(model.deletedMatches, 2)
        XCTAssertNil(model.result)
        await model.resolveDeleted("skip")
        XCTAssertEqual(body(of: "POST /api/import/confirm")?["on_deleted"] as? String, "skip")
        XCTAssertEqual(model.result?.skipped, 2)
        XCTAssertEqual(model.result?.notes, ["Everything in this archive was already imported — nothing new was added."])
    }

    func testChatGPTAnalyzeErrors() {
        let model = ImportModel(app: app)
        XCTAssertEqual(model.analyzeMessage(.server(status: 400, body: ServerErrorBody(error: "Bad file", details: "line 3")), kind: .chatgpt),
                       "Bad file: line 3")
        XCTAssertEqual(model.analyzeMessage(.server(status: 413, body: nil), kind: .chatgpt),
                       "conversations.json is too large to upload. Please contact support.")
        XCTAssertEqual(model.analyzeMessage(.server(status: 500, body: nil), kind: .chatgpt),
                       "Error analyzing ChatGPT export (HTTP 500). Please try again.")
        XCTAssertEqual(model.analyzeMessage(.transport(code: -1009, description: ""), kind: .chatgpt),
                       "Error analyzing ChatGPT export. The request did not reach the server — check your connection.")
        XCTAssertEqual(model.analyzeMessage(.server(status: 500, body: nil), kind: .markdown),
                       "Error analyzing import file. Please try again.")
    }

    func testResultStatsAndNotes() {
        let result = ImportResult(["created": 3, "skipped": 1, "updated": 2, "empty": 1])
        XCTAssertEqual(result.stats.map(\.label), ["Imported", "Updated", "Skipped", "No text"])
        XCTAssertEqual(result.notes.count, 3)
        XCTAssertEqual(ImportResult(["created": 0]).stats.map(\.label), ["Imported"])

        var conversations = ImportResult(["created": 6, "skipped": 2])
        conversations.countsMessages = true
        conversations.archiveSummary = "These numbers count messages. Your archive has 2 conversations with 8 messages."
        XCTAssertEqual(conversations.stats.map(\.label), ["Messages imported", "Messages skipped"])
        XCTAssertEqual(conversations.notes.first, conversations.archiveSummary)
    }

    /// #638: a re-import that could set its settings only on the last entry
    /// of some older items says so, in the web app's words.
    func testPartlyUpdatedNote() {
        let one = ImportResult(["created": 0, "updated": 1, "partly_updated": 1])
        XCTAssertEqual(one.partlyUpdated, 1)
        XCTAssertEqual(one.notes.last,
                       "1 item could be updated only in part: its last entry now has these settings, but Loore could "
                       + "not confirm which entries before it belong to the same document or message, so those kept "
                       + "their own. You can change them on each entry.")
        let many = ImportResult(["created": 0, "updated": 3, "partly_updated": 2])
        XCTAssertTrue(many.notes.last?.hasPrefix("2 items could be updated only in part: the last entry of each") ?? false)
        XCTAssertFalse(ImportResult(["created": 0, "updated": 1]).notes.contains { $0.contains("only in part") })
    }
}

/// Feature-page payloads and routes.
@MainActor
final class FeaturePageModelTests: XCTestCase {
    func testVersionRowsIncludingThePromptsFileDefault() throws {
        let list = try decode(VersionList.self, #"{"versions":[{"id":7,"generated_by":"user","created_at":"2026-09-28T10:00:00.123456Z","version_number":1},{"id":"default","generated_by":"default","created_at":null,"version_number":0}]}"#)
        XCTAssertEqual(list.versions.map(\.id), [.row(7), .fileDefault])
        XCTAssertEqual(VersionHistoryText.secondLine(list.versions[1]), "File default · Auto-generated (default)")
        XCTAssertEqual(try decode(VersionContent.self, #"{"artifact":{"id":1,"content":"hi"}}"#).content, "hi")
        XCTAssertEqual(try decode(VersionContent.self, #"{"prompt":{"id":"default","content":"p"}}"#).content, "p")
    }

    func testArtifactPlaceholdersAndReferencePages() throws {
        let artifacts = try decode(ArtifactList.self, #"{"artifacts":[{"id":null,"kind":"memory","title":"Memory","description":"d","content":"","created_at":null},{"id":3,"kind":"m4-x","title":"X","content":"c","created_at":"2026-09-01T00:00:00Z","generated_by":"user"}]}"#)
        XCTAssertFalse(artifacts.artifacts[0].exists)
        XCTAssertTrue(artifacts.artifacts[1].exists)
        XCTAssertEqual(ArtifactsPage.subtitle(artifacts.artifacts[1]), "A persistent document shared between you and the AI. · last updated by edited manually")
        let page = try decode(ExternalItemsPage.self, #"{"items":[{"id":1,"source":"twitter_bookmark","external_id":"20","author_handle":"jack","preview":"p","url":"https://x.com/i/status/20","fetched_at":"2026-09-12T10:49:47.176523Z","has_tts":false,"surfaced_count":0}],"total":1,"has_more":false,"counts":{"twitter_bookmark":1}}"#)
        XCTAssertEqual(page.items.first?.kind, .tweet)
        XCTAssertEqual(page.items.first?.sourceLabel, "Tweet")
        XCTAssertEqual(page.items.first?.sourceLine, "Tweet from your Twitter bookmarks")
        XCTAssertEqual(page.items.first?.sourceLinkLabel, "Twitter ↗")
        XCTAssertEqual(page.counts["twitter_bookmark"], 1)
        XCTAssertEqual(ReferenceDetailView.surfacingLine(page.items[0]), "Not yet shown by Loore in a conversation")
        XCTAssertEqual(ReferenceFooter.host("https://www.example.com/a"), "example.com")
        // The byline under the source line: no display name here, the @handle, the saved date.
        XCTAssertEqual(ReferenceDetailView.byline(page.items[0]),
                       .init(name: nil, handle: "@jack", date: LooreDateFormat.dateTime(page.items[0].fetchedAt)))
    }

    func testReferenceTitleLinkJoinsTheArrowToTheLastWord() throws {
        let url = URL(string: "https://www.example.com/essays/slow")!
        let linked = ReferenceDetailView.titleWithLink("On slow evenings", url: url)
        // The arrow carries the link; the title text before it does not.
        let runs = linked.runs.map { (String(linked[$0.range].characters), $0.link) }
        XCTAssertEqual(runs.count, 2)
        XCTAssertNil(runs[0].1)
        XCTAssertEqual(runs[1].1, url)
        // No ordinary space before the last word or the arrow: they wrap as one.
        let plain = String(linked.characters)
        XCTAssertEqual(plain, "On slow\u{00A0}evenings\u{00A0}\u{2197}")
        XCTAssertEqual(String(plain.split(separator: " ").last ?? ""), "slow\u{00A0}evenings\u{00A0}\u{2197}")
        // A one-word title and a title with no URL.
        XCTAssertEqual(String(ReferenceDetailView.titleWithLink("Evenings", url: url).characters), "Evenings\u{00A0}\u{2197}")
        let bare = ReferenceDetailView.titleWithLink("On slow evenings", url: nil)
        XCTAssertEqual(String(bare.characters), "On slow evenings")
        XCTAssertTrue(bare.runs.allSatisfy { $0.link == nil })
    }

    func testReferenceBylineRowExistsOnlyWithSomethingToShow() throws {
        let bare = try decode(ExternalItem.self, #"{"id":45,"source":"web_clip","external_id":"c","title":"T","preview":"p","url":"https://example.com/x","has_tts":false,"surfaced_count":0}"#)
        XCTAssertFalse(ReferenceDetailView.showsBylineRow(bare, voiceMode: false))
        XCTAssertTrue(ReferenceDetailView.showsBylineRow(bare, voiceMode: true))
        let dated = try decode(ExternalItem.self, #"{"id":46,"source":"web_clip","external_id":"d","title":"T","preview":"p","url":"https://example.com/x","fetched_at":"2026-10-13T08:00:00Z","has_tts":false,"surfaced_count":0}"#)
        XCTAssertTrue(ReferenceDetailView.showsBylineRow(dated, voiceMode: false))
    }

    func testReferencePageBylinePerKind() throws {
        let tweet = try decode(ExternalItem.self, #"{"id":42,"source":"community_archive","external_id":"1","author_handle":"miraokafor","author_name":"Mira Okafor","preview":"p","url":"https://x.com/miraokafor/status/1","posted_at":"2026-10-12T21:07:00Z","fetched_at":"2026-10-13T08:00:00Z","has_tts":false,"surfaced_count":1}"#)
        XCTAssertEqual(ReferenceDetailView.byline(tweet),
                       .init(name: "Mira Okafor", handle: "@miraokafor", date: LooreDateFormat.dateTime(tweet.postedAt)))
        XCTAssertEqual(ReferenceDetailView.glyph(tweet.kind), "bubble.left")

        // A page's byline is its author (or site); the domain is in the source line, not repeated.
        let page = try decode(ExternalItem.self, #"{"id":43,"source":"web_clip","external_id":"a","author_handle":"Jane Doe","title":"On slow evenings","preview":"p","url":"https://www.example.com/essays/slow","fetched_at":"2026-10-13T08:00:00Z","has_tts":false,"surfaced_count":0}"#)
        XCTAssertEqual(page.sourceLine, "Page from example.com")
        XCTAssertEqual(page.sourceLinkLabel, "Open page ↗")
        XCTAssertEqual(ReferenceDetailView.byline(page),
                       .init(name: "Jane Doe", handle: nil, date: LooreDateFormat.dateTime(page.fetchedAt)))
        XCTAssertEqual(ReferenceDetailView.glyph(page.kind), "doc.text")

        let video = try decode(ExternalItem.self, #"{"id":44,"source":"web_clip","external_id":"b","preview":"p","url":"https://www.youtube.com/watch?v=dQw4w9WgXcQ","has_tts":false,"surfaced_count":0}"#)
        XCTAssertEqual(video.sourceLine, "Video from YouTube")
        XCTAssertEqual(video.sourceLinkLabel, "YouTube ↗")
        XCTAssertEqual(ReferenceDetailView.byline(video), .init(name: nil, handle: nil, date: nil))
        XCTAssertEqual(ReferenceDetailView.glyph(video.kind), "play.circle")
    }

    func testReferenceTextUsesTheReadingSerif() {
        XCTAssertEqual(MarkdownStyle.referenceText.face, .readingSerif)
        XCTAssertEqual(MarkdownStyle.focal.face, .sans)
        // CSS line-height 1.62 over the serif's own line height, not Outfit's.
        let expected = (1.62 - LooreFont.readingLineHeight) * MarkdownStyle.referenceText.fontSize
        XCTAssertEqual(MarkdownStyle.referenceText.lineSpacing, expected, accuracy: 0.001)
        XCTAssertEqual(LooreFont.readingUIFont(17).fontDescriptor.symbolicTraits.contains(.traitItalic), false)
        XCTAssertTrue(LooreFont.readingUIFont(17, italic: true).fontDescriptor.symbolicTraits.contains(.traitItalic))
    }

    func testShareAndCommonsPayloads() throws {
        let shares = try decode(ShareList.self, #"{"shares":[{"id":8,"content":"c","share_type":"insight","status":"draft","created_at":"2026-08-22T18:04:55.963211Z"}]}"#)
        XCTAssertEqual(shares.shares.first?.status, "draft")
        let feed = try decode(CommonsPage.self, #"{"items":[{"id":1,"username":"u","permalink":null,"content":"c","created_at":"2026-08-24T19:27:25Z","reply_count":2}],"has_more":true,"page":1}"#)
        XCTAssertEqual(feed.items.first?.replyCount, 2)
        XCTAssertTrue(feed.hasMore)
    }

    func testProfileMetaLine() throws {
        let profile = try decode(LatestProfile.self, #"{"id":1,"content":"c","generated_by":"claude-opus-5.5","tokens_used":10,"source_tokens_used":120000,"source_origin_stats":{"loore":{"tokens":3000},"twitter":{"tokens":96000},"chatgpt":{"tokens":3000}},"source_data_cutoff":"2026-09-12T00:00:00Z"}"#)
        let line = ProfilePage.metaLine(profile)
        XCTAssertTrue(line.hasPrefix("Built from ~120,000 tokens of writing (94% public tweets, 3% ChatGPT imports) · claude-opus-5.5 · Data through "))
    }

    /// The page says when an edit of the person's waits to be merged into the text it shows (#619).
    /// A server that doesn't send the field: no line.
    func testProfileSaysWhenAnEditWaits() throws {
        func line(_ field: String) throws -> String? {
            ProfilePage.waitingLine(try decode(LatestProfile.self, #"{"id":1,"content":"c"\#(field)}"#))
        }
        XCTAssertEqual(try line(#","edits_waiting":true"#),
                       "Some of your edits are not in this version yet. The next update adds them.")
        XCTAssertNil(try line(#","edits_waiting":false"#))
        XCTAssertNil(try line(""))
        XCTAssertNil(try line(#","edits_waiting":null"#))
    }

    /// Review M4: a version generated while the editor is open must not be
    /// overwritten in place by text based on the older version.
    func testProfileSaveAsksWhenANewerVersionArrived() {
        XCTAssertEqual(ProfilePage.saveTarget(editingBaseId: 7, latestId: 7), .update(7))
        XCTAssertEqual(ProfilePage.saveTarget(editingBaseId: nil, latestId: nil), .create)
        XCTAssertEqual(ProfilePage.saveTarget(editingBaseId: 7, latestId: 8), .newerVersionArrived)
        XCTAssertEqual(ProfilePage.saveTarget(editingBaseId: nil, latestId: 8), .newerVersionArrived,
                       "writing the first profile while one is generated")
    }

    /// #183 review finding 1: "Save mine as a new version" updates the version
    /// the edit started from (the backend saves a new version on top of it), not
    /// the newer one; a first profile is still created.
    func testProfileSaveAsNewTargetsTheVersionTheEditStartedFrom() {
        XCTAssertEqual(ProfilePage.saveAsNewTarget(editingBaseId: 7), .update(7))
        XCTAssertEqual(ProfilePage.saveAsNewTarget(editingBaseId: nil), .create)
    }

    func testWorkspaceRoutesSwitchTheArtifactsTab() {
        let env = AppEnvironment.local
        XCTAssertEqual(AppRoute.parse("/artifacts?create=1", environment: env), .newArtifact)
        let router = Router()
        router.open(.todo, environment: env, commonsAvailable: true)
        XCTAssertEqual(router.selectedTab, .artifacts)
        XCTAssertEqual(router.workspace, .todo)
        router.open(.artifacts(kind: nil), environment: env, commonsAvailable: true)
        XCTAssertEqual(router.workspace, .artifact("memory"))
        XCTAssertEqual(router.path(for: .artifacts), [])
    }
}

/// The Commons cannot be opened as the test user locally (it lists other
/// users' public posts), so its card is rendered from a hand-made fixture.
/// With `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set, the image is written there.
@MainActor
final class CommonsRenderingTests: StubbedAppTestCase {
    func testCommonsCardsRender() throws {
        let items = [
            CommonsItem(id: 1, username: "riverwalker", content: "## Notes from the bank\n\nThe river was **high** after the rain.",
                        createdAt: Date(), replyCount: 2),
            CommonsItem(id: 2, username: "glacier", content: "Ice moves slowly; so do drafts.", createdAt: nil, replyCount: 1),
            CommonsItem(id: 3, username: "quiet", content: "Nothing to add.", createdAt: nil, replyCount: 0),
        ]
        let view = VStack(spacing: 16) {
            ForEach(items) { item in CommonsCard(item: item) {} }
        }
        .padding(24)
        .frame(width: 402)
        .background(LooreColor.bgDeep)
        .environment(app)
        .environment(\.colorScheme, .dark)
        let renderer = ImageRenderer(content: view)
        renderer.scale = 3
        let image = try XCTUnwrap(renderer.uiImage)
        XCTAssertGreaterThan(image.size.height, 300)
        if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
            try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("commons-cards.png"))
        }
    }

    func testIntentionsViewRenders() throws {
        let content = """
        # Endorsed

        ## Finish the field guide
        *active — endorsed 2026-09-01*
        Write the river chapters before winter.
        - 2026-09-20: drafted two chapters

        ## Learn Czech
        *fulfilled*

        # Inferred

        ## Walk more
        *inferred, unconfirmed*
        Mentions walks often.

        ## Old plan
        *released*
        """
        let view = IntentionsView(content: content)
            .padding(24)
            .frame(width: 402)
            .background(LooreColor.bgDeep)
            .environment(app)
            .environment(\.colorScheme, .dark)
        let renderer = ImageRenderer(content: view)
        renderer.scale = 3
        let image = try XCTUnwrap(renderer.uiImage)
        XCTAssertGreaterThan(image.size.height, 400)
        if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
            try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("intentions-view.png"))
        }
    }
}

/// The Profile page in a real window (#619): with an edit that waits the line
/// stands above the text, so the page is drawn differently. With
/// `TEST_RUNNER_LOORE_SNAPSHOT_DIR` set the images are written there (for a
/// look). Which answers have the line: `testProfileSaysWhenAnEditWaits`.
@MainActor
final class ProfileWaitingEditPageTests: StubbedAppTestCase {
    private func draw(waiting: Bool, _ style: UIUserInterfaceStyle = .dark) async throws -> Data {
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/dashboard/":
                return .json(200, #"""
                {"user":{"id":5,"username":"seowriter","approved":true},
                 "latest_profile":{"id":7,"content":"Works on a field guide to rivers and wants it finished by winter.",
                 "generated_by":"claude-opus-5.5","source_tokens_used":120000,"created_at":"2026-12-20T09:00:00Z",
                 "edits_waiting":\#(waiting)}}
                """#)
            case "/api/profile/versions": return .json(200, #"{"versions":[{"id":7,"version_number":1}]}"#)
            default: return .json(204, "")
            }
        }
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 700)
        window.overrideUserInterfaceStyle = style
        window.rootViewController = UIHostingController(rootView: ProfilePage(onSelect: { _ in })
            .environment(app)
            .environment(WorkspaceActions()))
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        let before = calls.filter { $0 == "GET /api/profile/versions" }.count
        for _ in 0..<100 where calls.filter({ $0 == "GET /api/profile/versions" }).count == before {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        try await Task.sleep(nanoseconds: 600_000_000) // the version chip's number, then a still page
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        let png = try XCTUnwrap(image.pngData())
        if let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
            let name = "profile-\(waiting ? "waiting" : "nothing-waits")-\(style == .dark ? "dark" : "light").png"
            try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name))
        }
        return png
    }

    func testThePageDrawsTheLineOfAWaitingEdit() async throws {
        let without = try await draw(waiting: false)
        let again = try await draw(waiting: false)
        XCTAssertEqual(without, again, "the same page twice: drawn the same")
        let with = try await draw(waiting: true)
        XCTAssertNotEqual(without, with)
        _ = try await draw(waiting: true, .light)
    }
}
