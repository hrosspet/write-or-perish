import XCTest
@testable import Loore

// Three parts of the web's Account page on the iPhone (A.193): Sign out
// everywhere (AccountPage.signOutEverywhere.test.js), "Delete all my content"
// (AccountPage.deletion.test.js, DataDeletionBanner.test.js) and Background
// tasks (AccountPage.providers.test.js), against a stubbed backend.

private func jsonText(_ body: [String: Any]) -> String {
    String(data: try! JSONSerialization.data(withJSONObject: body), encoding: .utf8)!
}

/// 2026-10-09 12:00 UTC.
private let partsNow = Date(timeIntervalSince1970: 1_791_547_200)

private let partsBaseUser: [String: Any] = ["id": 5, "username": "seowriter", "approved": true,
                                            "terms_up_to_date": true]

/// The user as `GET /api/dashboard/` and `PUT /api/dashboard/user` answer it, with `fields`.
private func dashboard(_ fields: [String: Any] = [:]) -> String {
    var user = partsBaseUser
    user.merge(fields) { _, new in new }
    return jsonText(["user": user])
}

@MainActor
class AccountPartsTestCase: StubbedAppTestCase {
    func signIn(_ fields: [String: Any] = [:]) throws {
        var user = partsBaseUser
        user.merge(fields) { _, new in new }
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, jsonText(user)))
    }

    /// Waits for work the code started without awaiting it (a 401's sign-out,
    /// the user read again in the background): at most `timeout` seconds,
    /// checked every 20 ms. 10 s by default: 2 s was too short on the CI's
    /// simulator, which runs the suite about three times slower than a Mac
    /// (the combined train of 14 December).
    func waitUntil(timeout: TimeInterval = 10, _ condition: @escaping () -> Bool) async {
        for _ in 0..<Int(timeout / 0.02) {
            if condition() { return }
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
    }

    /// How long a 401's sign-out may take: it ends only once WebKit has
    /// cleared the web views' data (`AuthService.clearLocalSession`), which
    /// on the CI's simulator takes from under a second to minutes. On 18
    /// December a sign-out another test awaits directly took 297 s, and 10 s
    /// lost the race in both runs. Only a sign-out that never ends reaches this.
    static let signOutCeiling: TimeInterval = 600

    func request(_ call: String) -> URLRequest? {
        StubURLProtocol.requests.last { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" == call }
    }
}

// MARK: - Sign out everywhere

@MainActor
final class SignOutEverywhereTests: AccountPartsTestCase {
    private static let call = "POST /auth/sign-out-everywhere"

    func testTheRowAndTheQuestionSayTheWebsWords() {
        XCTAssertEqual(AccountModel.signOutEverywhereHelper,
                       "Signs you out on every browser and phone, this one too. Logout in More signs out only this phone.")
        XCTAssertEqual(SignOutEverywhereDialog.paragraphs, [
            "Every browser and phone signed in to this account is signed out, this one too. To use Loore there "
                + "again, sign in again.",
            "The Chrome clipper's token keeps working. You can revoke it on the References page.",
        ])
        XCTAssertEqual(APIPath.signOutEverywhere, "/auth/sign-out-everywhere")
    }

    func testTheButtonAsksFirstAndCancelChangesNothing() throws {
        try signIn()
        let model = AccountModel(app: app)
        model.askSignOutEverywhere()
        XCTAssertTrue(model.signOutEverywhereAsked)
        XCTAssertTrue(calls.isEmpty, "asking sends nothing")
        model.closeSignOutEverywhere()
        XCTAssertFalse(model.signOutEverywhereAsked)
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(app.phase, .signedIn)
    }

    func testConfirmingPostsJSONAndSignsThisPhoneOutAsALogoutDoes() async throws {
        try signIn()
        app.auth.injectSessionCookie("signed-in")
        XCTAssertTrue(app.auth.hasAuthCookies)
        StubURLProtocol.install { _ in .json(200, #"{"redirect":"https://loore.org"}"#) }
        let model = AccountModel(app: app)
        model.askSignOutEverywhere()
        await model.signOutEverywhere()
        XCTAssertEqual(calls, [Self.call])
        let sent = request(Self.call)
        XCTAssertEqual(sent?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(sent?.httpBody.flatMap { String(data: $0, encoding: .utf8) }, "{}", "the web's body")
        XCTAssertEqual(app.phase, .signedOut, "the sign-in screen")
        XCTAssertNil(app.user)
        XCTAssertFalse(app.auth.hasAuthCookies, "the stored session is cleared")
        XCTAssertFalse(model.signOutEverywhereAsked)
        XCTAssertFalse(model.signOutEverywhereBusy)
        // Answers still in flight from the ended session change nothing.
        app.handle(.unauthorized())
        XCTAssertEqual(app.phase, .signedOut)
    }

    func testARefusalStaysInTheQuestionWithTheServersWords() async throws {
        try signIn()
        StubURLProtocol.install { _ in .json(415, #"{"error":"Expected a JSON request."}"#) }
        let model = AccountModel(app: app)
        model.askSignOutEverywhere()
        await model.signOutEverywhere()
        XCTAssertEqual(model.signOutEverywhereError, "Expected a JSON request.")
        XCTAssertTrue(model.signOutEverywhereAsked)
        XCTAssertFalse(model.signOutEverywhereBusy)
        XCTAssertEqual(app.phase, .signedIn, "the account is as it was")
        XCTAssertNotNil(app.user)
        model.askSignOutEverywhere()
        XCTAssertNil(model.signOutEverywhereError, "asked again, the old refusal is gone")
    }

    func testNoAnswerOrARedirectShowsTheWebsLineAndSignsNothingOut() async throws {
        try signIn()
        StubURLProtocol.install { _ in StubResponse(status: 200, failWith: URLError(.notConnectedToInternet)) }
        let model = AccountModel(app: app)
        model.askSignOutEverywhere()
        await model.signOutEverywhere()
        XCTAssertEqual(model.signOutEverywhereError, "Could not sign out everywhere. Please try again.")
        XCTAssertEqual(app.phase, .signedIn)

        StubURLProtocol.install { _ in
            StubResponse(status: 302, headers: ["Location": "https://loore.org/"], chunks: [])
        }
        await model.signOutEverywhere()
        XCTAssertEqual(model.signOutEverywhereError, "Could not sign out everywhere. Please try again.",
                       "the server answers JSON; a redirect is not its answer")
        XCTAssertEqual(app.phase, .signedIn)
    }

    func testA401SignsOutTheAppsUsualWay() async throws {
        try signIn()
        StubURLProtocol.install { _ in .json(401, #"{"error":"Unauthorized"}"#) }
        let model = AccountModel(app: app)
        await model.signOutEverywhere()
        await waitUntil(timeout: Self.signOutCeiling) { [self] in app.phase == .signedOut }
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertNil(app.user)
    }
}

// MARK: - Background tasks

@MainActor
final class BackgroundTasksTests: AccountPartsTestCase {
    func testTheUserCarriesTheAnswerAndTheProvider() throws {
        let user = try decode(CurrentUser.self,
                              #"{"id":1,"username":"a","profile_both_providers":false,"profile_provider":"openai"}"#)
        XCTAssertEqual(user.profileBothProviders, false)
        XCTAssertEqual(user.profileProvider, "openai")
        let older = try decode(CurrentUser.self, #"{"id":1,"username":"a"}"#)
        XCTAssertNil(older.profileBothProviders, "not answered")
        XCTAssertNil(older.profileProvider)
    }

    func testBeforeAnAnswerNothingIsSelected() throws {
        try signIn(["profile_both_providers": NSNull(), "profile_provider": "anthropic"])
        let model = AccountModel(app: app)
        XCTAssertEqual(model.backgroundTasksChoice, "", "\"Not answered yet\": no answer is not a no")
        XCTAssertEqual(model.backgroundTasksOptions.map { $0.0 }, ["both", "one"])
        XCTAssertEqual(model.backgroundTasksOptions.map { $0.1 }, ["Anthropic and OpenAI", "Anthropic only"])
        XCTAssertEqual(AccountModel.backgroundTasksHelper(app.user),
                       "Loore does some work in the background, such as building your profile from your writing. "
                        + "In our tests, using both gave the best results. With both, your writing can be read by "
                        + "OpenAI's and Anthropic's models. With Anthropic only, all of it stays with Anthropic, as "
                        + "it does until you answer.")
    }

    func testOnlyAnAnthropicAccountIsToldWhatStillUsesOpenAI() throws {
        let sentence = "Two things use OpenAI whichever you choose: turning recordings into text and reading text aloud. If you keep to Anthropic, Glean uses Anthropic's Haiku, and search by meaning is off, because search data is computed by OpenAI."
        try signIn(["profile_both_providers": false, "profile_provider": "anthropic"])
        XCTAssertEqual(AccountModel.backgroundTasksNote(app.user), sentence)
        XCTAssertEqual(AccountModel.openAIPathsNote, sentence)
        try signIn(["profile_both_providers": false, "profile_provider": "openai"])
        XCTAssertNil(AccountModel.backgroundTasksNote(app.user))
    }

    func testAnOpenAIUserIsOfferedOpenAIOnly() throws {
        try signIn(["profile_both_providers": false, "profile_provider": "openai"])
        let model = AccountModel(app: app)
        XCTAssertEqual(model.backgroundTasksChoice, "one")
        XCTAssertEqual(model.backgroundTasksOptions.map { $0.1 }, ["Anthropic and OpenAI", "OpenAI only"])
        XCTAssertTrue(AccountModel.backgroundTasksHelper(app.user).hasSuffix(
            "With OpenAI only, all of it stays with OpenAI."), "answered: no \"until you answer\"")
        try signIn(["profile_both_providers": true])
        XCTAssertEqual(AccountModel(app: app).backgroundTasksChoice, "both")
        XCTAssertEqual(AccountModel(app: app).backgroundTasksOptions.map { $0.1 }.last,
                       "your default model's provider only", "the web's words without a provider")
    }

    func testChangingItSavesTheAnswer() async throws {
        try signIn(["profile_both_providers": NSNull(), "profile_provider": "anthropic"])
        StubURLProtocol.install { _ in
            .json(200, dashboard(["profile_both_providers": true, "profile_provider": "anthropic"]))
        }
        let model = AccountModel(app: app)
        await model.saveBackgroundTasks(both: true)
        XCTAssertEqual(calls, ["PUT /api/dashboard/user"])
        XCTAssertEqual(body(of: "PUT /api/dashboard/user")?["profile_both_providers"] as? Bool, true)
        XCTAssertEqual(body(of: "PUT /api/dashboard/user")?.count, 1, "only the answer is sent")
        XCTAssertEqual(model.backgroundTasksChoice, "both")
        XCTAssertNil(model.backgroundTasksError)
        XCTAssertFalse(model.isSaving("profile_both_providers"))
    }

    func testAFailedSaveSaysSoAndShowsTheAnswerStillSaved() async throws {
        try signIn(["profile_both_providers": true, "profile_provider": "anthropic"])
        StubURLProtocol.install { _ in .json(500, #"{"error":"Internal error"}"#) }
        let model = AccountModel(app: app)
        await model.saveBackgroundTasks(both: false)
        XCTAssertEqual(model.backgroundTasksError, "Couldn't save your answer. Please try again.")
        XCTAssertEqual(model.backgroundTasksChoice, "both", "a no that did not reach the server must not look given")
        XCTAssertEqual(app.user?.profileBothProviders, true)
        XCTAssertFalse(model.isSaving("profile_both_providers"))
    }
}

// MARK: - Delete all my content

/// `data_deletion` with nothing asked, and with a deletion of the user's own waiting.
private let noDeletion: [String: Any] = ["status": NSNull(), "grace_days": 30, "x_connected": false]
private let waitingDeletion: [String: Any] = [
    "status": "scheduled", "grace_days": 30, "purge_at": "2026-10-20T08:00:00Z", "restorable": true,
    "source": "self", "new_writing": false, "x_connected": false]

@MainActor
final class DeleteContentTests: AccountPartsTestCase {
    private static let delete = "DELETE /api/account/data"
    private static let restore = "POST /api/account/data/restore"
    private static let read = "GET /api/account/data"
    private static let dashboardCall = "GET /api/dashboard/"

    private let steps = "on X, open Settings and privacy, then Security and account access, Apps and sessions, "
        + "Connected apps, choose Loore and revoke its permissions."

    private func model() -> DeleteContentModel {
        let model = DeleteContentModel(app: app)
        model.now = { partsNow }
        return model
    }

    private func date(_ iso: String) -> String { AccountDeletion.formatDate(LooreDate.parse(iso)) }
    private var newDate: String { AccountDeletion.formatDate(AccountDeletion.dateAfter(days: 30, from: partsNow)) }

    private static var none: [String: Any] { noDeletion }
    private static var waiting: [String: Any] { waitingDeletion }

    /// The server: `deleteAnswer` for the deletion, `waiting` read back
    /// afterwards, and the restore's answer.
    private func installServer(deleteStatus: Int = 202, deleteAnswer: [String: Any] = waitingDeletion,
                               restoreStatus: Int = 200, restoreAnswer: [String: Any] = noDeletion,
                               after: [String: Any] = waitingDeletion) {
        StubURLProtocol.install { request in
            switch "\(request.httpMethod ?? "") \(request.url?.path(percentEncoded: true) ?? "")" {
            case Self.delete: return .json(deleteStatus, jsonText(deleteAnswer))
            case Self.restore: return .json(restoreStatus, jsonText(restoreAnswer))
            case Self.read: return .json(200, jsonText(after))
            case Self.dashboardCall: return .json(200, dashboard(["data_deletion": after]))
            default: return .json(404, #"{"error":"unexpected"}"#)
            }
        }
    }

    // MARK: The section

    func testTheSectionDescribesTheDeletionInTheWebsWords() throws {
        try signIn(["data_deletion": Self.none])
        let model = model()
        XCTAssertTrue(model.isAvailable)
        XCTAssertEqual(model.section, .available)
        XCTAssertNil(model.doneText)
        XCTAssertEqual(model.descriptionText,
                       "Deletes everything you have written or recorded in Loore, and what Loore made from it: the AI's "
                        + "replies, your profile, intentions and other documents, saved references and imports. Your "
                        + "account, username and settings stay. You can restore your content safely within 30 days. "
                        + "After that it is deleted forever.")
        try signIn()
        XCTAssertFalse(DeleteContentModel(app: app).isAvailable, "a server that sends no state offers nothing")
    }

    func testEachStateSaysWhatTheWebSays() throws {
        try signIn(["data_deletion": Self.waiting])
        XCTAssertEqual(model().section, .restorable(until: LooreDate.parse("2026-10-20T08:00:00Z"), newWriting: false))
        XCTAssertEqual(DeleteContentModel.deletedLead, "Your content is deleted.")
        XCTAssertEqual(DeleteContentModel.restorableText(until: LooreDate.parse("2026-10-20T08:00:00Z")),
                       "You can restore it safely until \(date("2026-10-20T08:00:00Z")). After that it is deleted "
                        + "forever. What you write from now on stays.")

        var notRestorable = Self.waiting
        notRestorable["restorable"] = false
        try signIn(["data_deletion": notRestorable])
        XCTAssertEqual(model().section, .scheduled(on: LooreDate.parse("2026-10-20T08:00:00Z")))
        XCTAssertEqual(DeleteContentModel.scheduledText(on: LooreDate.parse("2026-10-20T08:00:00Z")),
                       "Your content will be deleted forever on \(date("2026-10-20T08:00:00Z")).")

        try signIn(["data_deletion": ["status": "running", "x_connected": false]])
        XCTAssertEqual(model().section, .running)
        XCTAssertEqual(DeleteContentModel.runningText,
                       "Your content is being deleted forever now. This can take a few minutes.")

        try signIn(["data_deletion": ["status": "failed", "x_connected": false]])
        XCTAssertEqual(model().section, .failed)
        XCTAssertEqual(DeleteContentModel.failedText,
                       "Deleting your content did not finish. We have been told and will complete it.")

        try signIn(["data_deletion": ["status": "done", "finished_at": "2026-10-01T08:00:00Z",
                                      "x_connection_removed": true, "x_connected": false]])
        XCTAssertEqual(model().section, .available, "after a deletion that ended, it can be asked again")
        XCTAssertEqual(model().doneText,
                       "Your content was deleted forever on \(date("2026-10-01T08:00:00Z")). Loore no longer keeps "
                        + "your X connection and asked X to remove its access. If X still lists Loore, remove it "
                        + "yourself: " + steps)
    }

    // MARK: The dialog and its confirmation

    func testTheDialogSaysWhatGoesWhatStaysAndWhen() throws {
        try signIn(["data_deletion": Self.none])
        let model = model()
        XCTAssertFalse(model.again)
        XCTAssertEqual(model.dialogParagraphs, [
            "Loore will delete all the content in your account: your entries and recordings, the AI's replies to "
                + "you, your profile, intentions, memory and other documents, your todo list, drafts, shares, saved "
                + "references and imports.",
            "Your account stays. You can still sign in, and your username and settings are kept. If other people "
                + "replied to your entries, their replies stay and your entry shows as deleted. Loore keeps a record "
                + "of what your AI use cost, without your name.",
            "It disappears at once, for you and for everyone else. If you change your mind, you can restore your "
                + "content safely within 30 days, until \(newDate), on the Account page. After that it is deleted "
                + "forever. What you write from now on stays.",
        ])
        XCTAssertEqual(model.confirmTitle, "Delete all my content")
        XCTAssertEqual(model.confirmSubtitle, "You can restore it until \(newDate).")
    }

    func testTheDialogTellsAUserWithXConnectedThatLooreRemovesItsAccess() throws {
        var connected = Self.none
        connected["x_connected"] = true
        try signIn(["data_deletion": connected])
        XCTAssertEqual(model().dialogParagraphs.last,
                       "Loore also forgets your X connection for bookmarks and removes its access on X, at once. A "
                        + "restore brings back your saved bookmarks, not the connection: you can connect X again on the "
                        + "References page. If X still lists Loore afterwards, remove it yourself: " + steps)
    }

    func testNothingIsSentUntilTheUsernameIsTyped() async throws {
        try signIn(["data_deletion": Self.none])
        installServer()
        let model = model()
        XCTAssertFalse(model.canConfirm)
        var closed = await model.requestDeletion()
        XCTAssertFalse(closed)
        model.typed = "seowrite"
        XCTAssertFalse(model.canConfirm)
        closed = await model.requestDeletion()
        XCTAssertFalse(closed)
        XCTAssertTrue(calls.isEmpty, "nothing is sent until the username matches")
        model.typed = "  SeoWriter "
        XCTAssertTrue(model.canConfirm, "case and surrounding spaces do not matter, as on the web")
        model.dialogOpened()
        XCTAssertEqual(model.typed, "", "the dialog opens empty")
        XCTAssertFalse(model.canConfirm)
    }

    func testAnAccountWithoutAUsernameCannotConfirm() throws {
        try signIn(["username": "", "data_deletion": Self.none])
        let model = model()
        model.typed = ""
        XCTAssertFalse(model.canConfirm, "an empty field never matches")
    }

    func testConfirmingSendsTheUsernameAndShowsTheWaitingDeletion() async throws {
        try signIn(["data_deletion": Self.none])
        installServer()
        let model = model()
        let logReloads = app.signals.logChanged
        model.typed = " seowriter "
        let closed = await model.requestDeletion()
        XCTAssertTrue(closed)
        XCTAssertEqual(calls.first, Self.delete)
        XCTAssertEqual(request(Self.delete)?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(body(of: Self.delete)?["confirm"] as? String, "seowriter", "trimmed, as on the web")
        XCTAssertEqual(app.user?.dataDeletion?.status, "scheduled")
        XCTAssertEqual(model.section, .restorable(until: LooreDate.parse("2026-10-20T08:00:00Z"), newWriting: false))
        XCTAssertNil(model.message, "the first deletion: the section says it")
        XCTAssertNil(model.error)
        XCTAssertFalse(model.busy)
        XCTAssertEqual(app.signals.logChanged, logReloads + 1, "the Log reads its list again")
        await waitUntil { [self] in calls.contains(Self.dashboardCall) }
        XCTAssertTrue(calls.contains(Self.dashboardCall), "the user is read again (web reloadUser)")
        XCTAssertEqual(app.phase, .signedIn, "the account stays")
    }

    /// Written since a waiting deletion: the button comes back below Restore and
    /// the dialog states the one new date (AccountPage.deletion.test.js).
    func testAskedAgainTheDialogStatesTheOneNewDate() async throws {
        var since = Self.waiting
        since["new_writing"] = true
        try signIn(["data_deletion": since])
        let model = model()
        XCTAssertEqual(model.section, .restorable(until: LooreDate.parse("2026-10-20T08:00:00Z"), newWriting: true))
        XCTAssertEqual(model.deleteAgainText,
                       "Since your content was deleted, you have written or saved more. It stays, unless you delete "
                        + "all your content again. Then everything is deleted forever on one date, 30 days after you "
                        + "ask again, and you can restore all of it until then.")
        XCTAssertTrue(model.again)
        XCTAssertTrue(model.dialogParagraphs[0].hasPrefix(
            "Loore will also delete all the content added to your account since your content was deleted: your entries"))
        XCTAssertEqual(model.dialogParagraphs[2],
                       "It disappears at once, for you and for everyone else. The deletion of your earlier content "
                        + "moves to the same date: everything is then deleted forever on \(newDate), instead of "
                        + "\(date("2026-10-20T08:00:00Z")). Until then you can restore all of it safely, on the "
                        + "Account page. What you write from now on stays.")
        XCTAssertEqual(model.confirmSubtitle, "You can restore all of it until \(newDate).")

        var moved = Self.waiting
        moved["purge_at"] = "2026-11-08T12:00:00Z"
        installServer(deleteStatus: 200, deleteAnswer: moved, after: moved)
        model.typed = "seowriter"
        let closed = await model.requestDeletion()
        XCTAssertTrue(closed)
        XCTAssertEqual(model.message, AccountModel.Message(
            kind: .success,
            text: "What you wrote since is deleted too. You can restore all of it until \(date("2026-11-08T12:00:00Z")).")
        )
        await waitUntil { [self] in calls.contains(Self.dashboardCall) }
    }

    func testTheDialogLeavesOutTheOldDateWhenItIsTheSameDay() throws {
        var since = Self.waiting
        since["new_writing"] = true
        since["purge_at"] = "2026-11-08T12:00:00Z"
        try signIn(["data_deletion": since])
        XCTAssertFalse(model().dialogParagraphs[2].contains("instead of"))
    }

    func testARefusalShowsTheServersWordsAndChangesNothing() async throws {
        try signIn(["data_deletion": Self.none])
        installServer(deleteStatus: 403, deleteAnswer: ["error": "This account cannot be deleted here.",
                                                         "code": "purge_refused"])
        let model = model()
        model.typed = "seowriter"
        let closed = await model.requestDeletion()
        XCTAssertFalse(closed, "the dialog stays")
        XCTAssertEqual(model.error, "This account cannot be deleted here.")
        XCTAssertNil(app.user?.dataDeletion?.status, "the state is as it was")
        XCTAssertEqual(calls, [Self.delete])
        XCTAssertFalse(model.busy)
    }

    func testIfTheDeletionStartedMeanwhileTheDialogSaysSoAndTheUserIsReadAgain() async throws {
        var since = Self.waiting
        since["new_writing"] = true
        try signIn(["data_deletion": since])
        let message = "Your earlier content is being deleted forever now. What you wrote since then was not deleted. "
            + "You can delete it when this has finished."
        installServer(deleteStatus: 409, deleteAnswer: ["error": message, "code": "already_running"],
                      after: ["status": "running", "grace_days": 30, "x_connected": false])
        let model = model()
        model.typed = "seowriter"
        let closed = await model.requestDeletion()
        XCTAssertFalse(closed)
        XCTAssertEqual(model.error, message)
        await waitUntil { [self] in app.user?.dataDeletion?.status == "running" }
        XCTAssertEqual(model.section, .running, "the section shows the running deletion")
    }

    func testNoAnswerShowsTheWebsLine() async throws {
        try signIn(["data_deletion": Self.none])
        StubURLProtocol.install { _ in StubResponse(status: 200, failWith: URLError(.notConnectedToInternet)) }
        let model = model()
        model.typed = "seowriter"
        let closed = await model.requestDeletion()
        XCTAssertFalse(closed)
        XCTAssertEqual(model.error, "Could not delete your content. Please try again.")
        model.dialogOpened()
        XCTAssertNil(model.error)
    }

    func testA401SignsOutTheAppsUsualWay() async throws {
        try signIn(["data_deletion": Self.none])
        StubURLProtocol.install { _ in .json(401, #"{"error":"Unauthorized"}"#) }
        let model = model()
        model.typed = "seowriter"
        _ = await model.requestDeletion()
        await waitUntil(timeout: Self.signOutCeiling) { [self] in app.phase == .signedOut }
        XCTAssertEqual(app.phase, .signedOut)
    }

    // MARK: Restore and the page's state

    func testRestoringBringsTheContentBack() async throws {
        try signIn(["data_deletion": Self.waiting])
        installServer(after: Self.none)
        let model = model()
        let referencesReloads = app.signals.referencesChanged
        await model.restore()
        XCTAssertEqual(calls.first, Self.restore)
        XCTAssertTrue(calls.contains(Self.dashboardCall), "the user is read again")
        XCTAssertEqual(model.message, AccountModel.Message(kind: .success, text: "Your content is restored."))
        XCTAssertEqual(model.section, .available)
        XCTAssertFalse(model.restoring)
        XCTAssertEqual(app.signals.referencesChanged, referencesReloads + 1)
    }

    func testAFailedRestoreSaysWhy() async throws {
        try signIn(["data_deletion": Self.waiting])
        installServer(restoreStatus: 409, restoreAnswer: [
            "error": "Your content is being deleted now and can no longer be restored.", "code": "already_running"])
        let model = model()
        await model.restore()
        XCTAssertEqual(model.message, AccountModel.Message(
            kind: .error, text: "Your content is being deleted now and can no longer be restored."))
        XCTAssertEqual(app.user?.dataDeletion?.status, "scheduled")
        XCTAssertEqual(calls, [Self.restore, Self.read], "a refused restore reads the state again")
        StubURLProtocol.install { _ in StubResponse(status: 200, failWith: URLError(.timedOut)) }
        await model.restore()
        XCTAssertEqual(model.message?.text, "Could not restore your content. Please try again.")
    }

    func testThePageReadsTheStateAgainOnOpening() async throws {
        try signIn(["data_deletion": Self.waiting])
        var since = Self.waiting
        since["new_writing"] = true
        installServer(after: since)
        let model = model()
        await model.refresh()
        XCTAssertEqual(calls, [Self.read])
        XCTAssertEqual(model.section, .restorable(until: LooreDate.parse("2026-10-20T08:00:00Z"), newWriting: true))
    }

    func testTheStatusDecodesWhatTheServerSends() throws {
        let status = try decode(DataDeletionStatus.self, jsonText([
            "status": "done", "grace_days": 14, "purge_at": "2026-10-20T08:00:00Z", "requested_at": "2026-10-06T08:00:00Z",
            "finished_at": "2026-10-20T09:00:00Z", "restorable": false, "new_writing": false, "x_connected": false,
            "x_connection_removed": true, "source": "self"]))
        XCTAssertEqual(status.days, 14)
        XCTAssertEqual(status.finishedAt, LooreDate.parse("2026-10-20T09:00:00Z"))
        XCTAssertTrue(status.xConnectionRemoved)
        XCTAssertFalse(status.isPending)
        XCTAssertEqual(try decode(DataDeletionStatus.self, "{}").days, 30, "the web's `grace_days || 30`")
    }

    // MARK: The status bar on every other page (DataDeletionBanner)

    func testTheStatusBarShowsWhileADeletionWaitsOrRunsExceptOnAccount() throws {
        let waiting = try decode(DataDeletionStatus.self, jsonText(Self.waiting))
        XCTAssertTrue(DataDeletionNotice.shows(waiting, route: nil), "a tab's first page")
        XCTAssertTrue(DataDeletionNotice.shows(waiting, route: .log))
        XCTAssertFalse(DataDeletionNotice.shows(waiting, route: .account(anchor: nil)), "Account says the same")
        XCTAssertFalse(DataDeletionNotice.shows(try decode(DataDeletionStatus.self, jsonText(Self.none)), route: nil))
        XCTAssertFalse(DataDeletionNotice.shows(nil, route: nil))

        XCTAssertEqual(DataDeletionNotice.label(waiting, now: partsNow), "CONTENT DELETED")
        XCTAssertEqual(DataDeletionNotice.text(waiting, now: partsNow),
                       "You can restore your content safely until \(date("2026-10-20T08:00:00Z")). After that it is "
                        + "deleted forever.")
        var notRestorable = Self.waiting
        notRestorable["restorable"] = false
        XCTAssertEqual(DataDeletionNotice.text(try decode(DataDeletionStatus.self, jsonText(notRestorable)), now: partsNow),
                       "Your content will be deleted forever on \(date("2026-10-20T08:00:00Z")).")
        let running = try decode(DataDeletionStatus.self, #"{"status":"running"}"#)
        XCTAssertTrue(DataDeletionNotice.shows(running, route: nil))
        XCTAssertEqual(DataDeletionNotice.label(running, now: partsNow), "DELETING YOUR CONTENT")
        XCTAssertEqual(DataDeletionNotice.text(running, now: partsNow), "Your content is being deleted forever now.")
        XCTAssertTrue(DataDeletionNotice.readsAgain(running, now: partsNow), "it may have finished")
        XCTAssertFalse(DataDeletionNotice.readsAgain(waiting, now: partsNow))
    }

    // MARK: Review of PR 904: the date, a refused restore, open threads

    /// After the deletion's date neither the bar nor the section offers a restore,
    /// even if the app read the state before the date and stayed in memory.
    func testPastItsDateNoRestoreIsOffered() throws {
        let waiting = try decode(DataDeletionStatus.self, jsonText(Self.waiting))
        let before = LooreDate.parse("2026-10-20T07:59:00Z")!
        let after = LooreDate.parse("2026-10-20T08:00:00Z")!
        XCTAssertTrue(waiting.restorable(at: before))
        XCTAssertFalse(waiting.isDue(at: before))
        XCTAssertFalse(waiting.restorable(at: after), "from the date on, never")
        XCTAssertTrue(waiting.isDue(at: after))

        XCTAssertTrue(DataDeletionNotice.offersRestore(waiting, now: before))
        XCTAssertFalse(DataDeletionNotice.offersRestore(waiting, now: after))
        XCTAssertEqual(DataDeletionNotice.label(waiting, now: after), "DELETING YOUR CONTENT")
        XCTAssertEqual(DataDeletionNotice.text(waiting, now: after), "Your content is being deleted forever now.")
        XCTAssertTrue(DataDeletionNotice.readsAgain(waiting, now: after), "the bar reads the state again when it shows")
        XCTAssertTrue(DataDeletionNotice.shows(waiting, route: nil), "still pending until the server says more")

        var since = Self.waiting
        since["new_writing"] = true
        try signIn(["data_deletion": since])
        let model = model()
        model.now = { after }
        XCTAssertEqual(model.section, .running, "no Restore, and no second Delete, past the date")
        XCTAssertFalse(model.again)
        model.now = { before }
        XCTAssertEqual(model.section, .restorable(until: after, newWriting: true))
    }

    func testARefusedRestoreReadsTheStateAgainAndSaysThereIsNothingToRestore() async throws {
        try signIn(["data_deletion": Self.waiting])
        installServer(restoreStatus: 404, restoreAnswer: ["error": "There is nothing to restore.", "code": "not_scheduled"],
                      after: ["status": "done", "finished_at": "2026-10-20T09:00:00Z", "x_connected": false])
        let model = model()
        await model.restore()
        XCTAssertEqual(calls, [Self.restore, Self.read], "the state is read again, nothing else")
        XCTAssertEqual(model.message, AccountModel.Message(kind: .error, text: "There is nothing to restore."))
        XCTAssertEqual(model.section, .available, "the section shows what the server has")
        XCTAssertNotNil(model.doneText)
        XCTAssertFalse(DataDeletionNotice.shows(app.user?.dataDeletion, route: nil), "and the bar is gone")

        // The web's words for each case when the server sends none.
        XCTAssertEqual(ContentDeletion.failureText(APIError.server(status: 404, body: ServerErrorBody(code: "not_scheduled"))),
                       "There is nothing to restore.")
        XCTAssertEqual(ContentDeletion.failureText(APIError.server(status: 500, body: nil)),
                       "Could not restore your content. Please try again.")
        XCTAssertEqual(ContentDeletion.failureText(URLError(.timedOut)),
                       "Could not restore your content. Please try again.")
    }

    func testComingBackReadsAPendingDeletionAgain() async throws {
        try signIn(["data_deletion": Self.waiting])
        installServer(after: ["status": "running", "grace_days": 30, "x_connected": false])
        await app.refreshDataDeletionIfPending()
        XCTAssertEqual(calls, [Self.read])
        XCTAssertEqual(app.user?.dataDeletion?.status, "running")

        try signIn(["data_deletion": Self.none])
        installServer()
        await app.refreshDataDeletionIfPending()
        XCTAssertTrue(calls.isEmpty, "nothing pending: nothing is read")
    }

    /// No signal reloads a thread page: thread and reference pages left open in
    /// the tabs close after a deletion or a restore; the page in front stays.
    func testThreadPagesOpenInOtherTabsCloseAfterADeletionOrARestore() throws {
        try signIn(["data_deletion": Self.none])
        let router = app.router
        router.paths = [
            .log: [.thread(id: 1, awaitLLM: nil)],
            .reflect: [.thread(id: 2, awaitLLM: nil), .reference(id: 3)],
            .more: [.references(anchor: nil), .thread(id: 4, awaitLLM: nil), .account(anchor: nil)],
        ]
        router.selectedTab = .more
        app.contentChanged()
        XCTAssertEqual(router.path(for: .log), [])
        XCTAssertEqual(router.path(for: .reflect), [])
        XCTAssertEqual(router.path(for: .more), [.references(anchor: nil), .account(anchor: nil)],
                       "other pages stay, and Account in front")

        router.paths = [.log: [.thread(id: 5, awaitLLM: nil)], .reflect: [.thread(id: 6, awaitLLM: nil)]]
        router.selectedTab = .log
        app.contentChanged()
        XCTAssertEqual(router.path(for: .log), [.thread(id: 5, awaitLLM: nil)], "the page whose bar restored stays")
        XCTAssertEqual(router.path(for: .reflect), [])
    }
}
