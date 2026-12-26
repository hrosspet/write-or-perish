import SwiftUI
import XCTest
@testable import Loore

/// What was typed and hasn't reached Loore stays: when its form closes, without a connection, and on the
/// phone when the app ends. It is its account's alone, and a sign-out asks about it as about recorded
/// audio (A.246).
final class UnsavedTextTests: WritingFormTestCase {
    private var folder: URL!

    override func setUp() async throws {
        folder = FileManager.default.temporaryDirectory.appendingPathComponent("texts-\(UUID().uuidString)")
        try await super.setUp()
        try startAgain()
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: folder)
        try await super.tearDown()
    }

    /// The app is ended and started again; the phone's storage is the same.
    private func startAgain(account: Int = 5) throws {
        app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults,
                       unsavedTexts: UnsavedTextFiles(folder))
        app.writings.again = 60
        app.useForTesting(api: makeStubbedClient(environment: .local), user: nil)
        try signIn(account)
    }

    private var files: [UnsavedText] { UnsavedTextFiles(folder).all() }

    private func saved(_ place: Place) -> [[String: Any]] { bodies("POST /api/drafts/") }

    // MARK: The form closes

    func testClosedRightAfterTheLastLetterItIsSaved() async {
        for place in places {
            let model = await open(place)
            write("Typed.", in: model)
            model.chooseAIUsage(.off)
            write("Typed. The last letters", in: model)
            await close(model)
            XCTAssertEqual(server[place.name], Row(content: "Typed. The last letters", aiUsage: "none"), place.name)
            XCTAssertEqual(files, [], "Loore has it")
        }
    }

    func testClosedWithoutAConnectionTheNextFormGoesOnWithIt() async {
        for place in places {
            let model = await open(place)
            write("Typed.", in: model)
            await model.writing.suspend()
            server.isOffline = true
            write("Typed. And more.", in: model)
            model.choosePrivacy(.private)
            await close(model)
            XCTAssertEqual(files.map(\.text), ["Typed. And more."], place.name)

            let offline = await open(place)
            XCTAssertEqual(offline.content, "Typed. And more.", place.name)
            XCTAssertEqual(offline.privacy, .private)
            XCTAssertTrue(offline.draftNotChecked, "the line says that Loore couldn't be asked")
            write("Typed. And more. And here.", in: offline)
            server.isOffline = false
            await close(offline)
            XCTAssertEqual(server.texts(place.name), ["Typed. And more. And here."], "one draft, for the server it is one form")
            XCTAssertEqual(server[place.name]?.privacy, "private")
            XCTAssertEqual(files, [], place.name)
        }
    }

    func testNotOpenedAgainItIsSavedWhenTheConnectionIsBack() async {
        let model = await open(Self.reply)
        server.isOffline = true
        write("Typed.", in: model)
        await close(model)
        XCTAssertNil(server["parent_id=7"])
        await eventually("the try without a connection is over") { !model.writing.isSaving }
        server.isOffline = false
        NotificationCenter.default.post(name: NetworkStatus.cameBack, object: nil)
        await eventually("saved") { server["parent_id=7"]?.content == "Typed." }
        await eventually("not on the phone any more") { files.isEmpty }
    }

    func testItIsTriedAgainByItself() async {
        app.writings.again = 0.05
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Typed.", in: model)
        await close(model)
        server.isOffline = false
        await eventually("saved") { server[""]?.content == "Typed." }
    }

    /// A refusal stays one: it isn't asked again by itself, and the next form has the text.
    func testRefusedItIsNotTriedAgainByItself() async {
        app.writings.again = 0.05
        let model = await open(Self.newEntry)
        server.answer("POST /api/drafts/", 400)
        write("Typed.", in: model)
        await close(model)
        try? await Task.sleep(nanoseconds: 100_000_000)
        let tries = saved(Self.newEntry).count
        try? await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(saved(Self.newEntry).count, tries)
        XCTAssertEqual(files.map(\.isRefused), [true])
        server.answersAgain("POST /api/drafts/")
        let next = await open(Self.newEntry)
        XCTAssertEqual(next.content, "Typed.")
        await eventually("asked again with its form") { server[""]?.content == "Typed." }
    }

    func testDiscardedOrSentNothingOfItIsSavedLater() async {
        for sends in [false, true] {
            let model = await open(Self.newEntry)
            server.isOffline = true
            write("Typed.", in: model)
            await close(model)
            let next = await open(Self.newEntry)
            server.isOffline = false
            if sends { await next.submit() } else { next.discardDraft() }
            await arrived(next)
            await close(next)
            await app.writings.saveAll()
            XCTAssertEqual(server.texts(""), [], "sends: \(sends)")
            XCTAssertEqual(files, [])
        }
        XCTAssertEqual(sentTexts(Self.newEntry), ["Typed."])
    }

    func testAnotherPlaceHasNothingToDoWithIt() async {
        server.isOffline = true
        let model = await open(Self.reply)
        write("Typed.", in: model)
        await close(model)
        let other = await open(Self.newEntry)
        XCTAssertEqual(other.content, "")
    }

    /// Changed on another device meanwhile: two drafts, and the form goes on with its own.
    func testTheDraftWasChangedElsewhereMeanwhile() async {
        for place in places {
            server[place.name] = Row(content: "Written.")
            let model = await open(place)
            server.isOffline = true
            write("Written. Here.", in: model)
            await close(model)
            server[place.name] = Row(content: "Written. There.")
            server.isOffline = false
            let next = await open(place)
            XCTAssertEqual(next.content, "Written. Here.", place.name)
            XCTAssertEqual(next.olderDraft?.content, "Written. There.")
            await close(next)
            XCTAssertEqual(server.texts(place.name), ["Written. Here.", "Written. There."])
        }
    }

    /// An edit goes on only on the entry's text it was written on. Else it is saved and offered below.
    func testTheEntryWasChangedMeanwhile() async {
        let model = await open(Self.edit)
        server.isOffline = true
        write("An entry, changed here.", in: model)
        await close(model)
        server.isOffline = false
        server.set(["content": "An entry, changed there."], of: 9)
        let next = await open(Self.edit)
        XCTAssertEqual(next.content, "An entry, changed there.")
        XCTAssertEqual(next.olderDraft?.content, "An entry, changed here.")
        XCTAssertTrue(next.canUseOlderDraft)
        XCTAssertEqual(files, [])
        next.useOlderDraft()
        await arrived(next)
        XCTAssertEqual(next.content, "An entry, changed here.")
        XCTAssertEqual(server.texts("node_id=9"), ["An entry, changed here."], "one draft, on the entry's text of now")
        XCTAssertEqual(saved(Self.edit).last?["base_content"] as? String, "An entry, changed there.")
    }

    // MARK: The app ends

    func testItIsThereWhenTheAppIsStartedAgain() async throws {
        for place in places {
            let model = await open(place)
            server.isOffline = true
            write("Typed.", in: model)
            model.chooseAIUsage(.off)
            await model.writing.suspend()
            let kept = try XCTUnwrap(files.first)
            XCTAssertEqual([kept.text, kept.aiUsage, kept.key], ["Typed.", "none", model.writing.key])
            XCTAssertEqual(kept.account, 5)
            try startAgain()
            let next = await open(place)
            XCTAssertEqual(next.content, "Typed.", place.name)
            XCTAssertEqual(next.aiUsage, .off)
            server.isOffline = false
            await close(next)
            XCTAssertEqual(server.texts(place.name), ["Typed."], place.name)
            XCTAssertEqual(files, [])
        }
    }

    /// The app is only started, no form opened.
    func testItIsSavedWhenTheAppIsStartedAgain() async throws {
        let model = await open(Self.reply)
        server.isOffline = true
        write("Typed.", in: model)
        await model.writing.suspend()
        server.isOffline = false
        try startAgain()
        await eventually("saved") { server["parent_id=7"]?.content == "Typed." }
        XCTAssertEqual(saved(Self.reply).last?["user_id"] as? Int, 5)
        await eventually("not on the phone any more") { files.isEmpty }
    }

    /// The text of a recording goes on as that recording's, and Send makes the entry of it.
    func testTheTextOfARecordingStaysWithItsSound() async throws {
        let model = await open(Self.newEntry)
        model.dictationStarted()
        model.dictationSession("s1")
        server.isOffline = true
        model.dictationFinished(sessionId: "s1", transcript: "Said aloud.")
        await close(model)
        try startAgain()
        server.isOffline = false
        server.answer("POST /api/drafts/streaming/s1/save-as-node", 201, #"{"id":20}"#)
        let next = await open(Self.newEntry)
        XCTAssertEqual(next.content, "Said aloud.")
        XCTAssertEqual(next.streamingSessionId, "s1")
        XCTAssertEqual(shown(next), "public chat")
        await next.submit()
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/s1/save-as-node"))
    }

    /// Also a folder that is there already is in no backup, and what is in it stays.
    func testAFolderThatIsThereIsKeptOutOfBackupsToo() throws {
        let old = folder.deletingLastPathComponent().appendingPathComponent("from-before-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: old) }
        func isKeptOut() throws -> Bool? {
            // A new URL: one that was read before keeps what it read.
            try URL(fileURLWithPath: old.path).resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup
        }
        try FileManager.default.createDirectory(at: old, withIntermediateDirectories: true)
        try Data("{}".utf8).write(to: old.appendingPathComponent("a.json"))
        XCTAssertEqual(try isKeptOut(), false)
        _ = UnsavedTextFiles(old)
        XCTAssertEqual(try isKeptOut(), true)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: old.path), ["a.json"])
    }

    /// As recorded audio that waits: not in a backup, and readable once the phone was unlocked.
    func testTheFilesAreProtected() async throws {
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Typed.", in: model)
        await model.writing.suspend()
        XCTAssertEqual(try folder.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
        let file = try XCTUnwrap(try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil).first)
        XCTAssertFalse(file.lastPathComponent.contains("Typed"))
        #if !targetEnvironment(simulator)
        let protection = try FileManager.default.attributesOfItem(atPath: file.path)[.protectionKey] as? FileProtectionType
        XCTAssertEqual(protection, .completeUntilFirstUserAuthentication)
        #endif
    }

    // MARK: Whose it is

    func testSomebodyElseWhoSignsInDoesNotGetIt() async throws {
        app.writings.again = 0.05
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Mine.", in: model)
        await close(model)
        await app.signOutLocally()
        XCTAssertEqual(files.map(\.text), ["Mine."], "the server ended the sign-in: it waits for its account")

        server.isOffline = false
        try signIn(6)
        let theirs = await open(Self.newEntry)
        XCTAssertEqual(theirs.content, "")
        write("Theirs.", in: theirs)
        await close(theirs)
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(server.texts(""), ["Theirs."])
        XCTAssertEqual(files.map(\.text), ["Mine."])
        XCTAssertNil(app.unsentHere, "nothing of theirs waits")

        // The first account again.
        server[""] = nil
        try signIn(5)
        await eventually("saved") { server.texts("") == ["Mine."] }
        XCTAssertEqual(saved(Self.newEntry).last?["user_id"] as? Int, 5)
    }

    /// One question for audio and text. Nothing happens before its answer.
    func testSigningOutAsksFirst() async {
        StubURLProtocol.install { [server = server!] in
            $0.url?.path == "/auth/logout" ? .json(200, "{}") : server.respond($0)
        }
        let model = await open(Self.newEntry)
        var asked = false
        let question = Binding(get: { asked }, set: { asked = $0 })
        XCTAssertNil(app.logoutQuestion)
        server.isOffline = true
        write("Typed.", in: model)
        XCTAssertEqual(app.unsentHere, .text, "also a letter typed just now")
        XCTAssertEqual(app.logoutQuestion, .logOut(.text))
        XCTAssertNil(app.requestSignOut(question: question))
        XCTAssertTrue(asked)
        XCTAssertEqual(app.signOutAsksAbout, .text)
        XCTAssertEqual(app.phase, .signedIn)
        XCTAssertEqual(SignOutQuestion.signOut(.text).message, "Some text you wrote hasn't reached Loore yet. "
            + "Signing out deletes it from this phone. If you stay signed in, it is saved when you're back online.")

        await app.signOut()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertEqual(files, [], "confirmed: deleted")
        XCTAssertFalse(app.writings.holdsUnsaved(account: nil))
    }

    /// With a connection it is saved before the sign-out ends the session.
    func testSigningOutSavesItFirstWhereThatWorks() async {
        let model = await open(Self.newEntry)
        write("Typed.", in: model)
        XCTAssertEqual(app.unsentHere, .text)
        await app.signOut()
        XCTAssertEqual(server.texts(""), ["Typed."])
        XCTAssertEqual(files, [])
    }

    /// Where the account isn't known, the sign-out deletes what this phone has of every account.
    func testWithoutAnAccountTheSignOutTakesAll() async throws {
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Typed.", in: model)
        await close(model)
        app.writings.reset(account: 6)
        XCTAssertEqual(files.count, 1, "another account's is left")
        XCTAssertTrue(app.writings.holdsUnsaved(account: 5))
        app.writings.reset(account: nil)
        XCTAssertEqual(files, [])
    }

    /// The account is deleted: it stays while that can be taken back, as recorded audio does (#777).
    func testADeletedAccountsTextStaysWhileTheAccountCanBeRestored() async throws {
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Typed.", in: model)
        await model.writing.suspend()
        let end = Date().addingTimeInterval(30 * 86_400)
        await app.accountDeletionScheduled(deleteOn: end)
        XCTAssertEqual(files.map(\.text), ["Typed."])

        // Another account, then its last day.
        func texts(at now: Date) -> Writings {
            let texts = Writings(files: UnsavedTextFiles(folder), recordingSettings: RecordingSettings(), now: { now })
            texts.signedIn(account: 6, api: app.api)
            return texts
        }
        _ = texts(at: end.addingTimeInterval(-60))
        XCTAssertEqual(files.count, 1)
        _ = texts(at: end.addingTimeInterval(60))
        XCTAssertEqual(files, [])
    }

    func testRestoredItsTextIsSaved() async throws {
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Typed.", in: model)
        await model.writing.suspend()
        await app.accountDeletionScheduled(deleteOn: Date().addingTimeInterval(30 * 86_400))
        server.isOffline = false
        try startAgain()
        await eventually("saved") { server.texts("") == ["Typed."] }
        await eventually("not on the phone any more") { files.isEmpty }
    }

    /// An account whose deletion has begun can't come back.
    func testATextOfAnAccountThatIsGoneIsRemoved() async {
        let model = await open(Self.newEntry)
        server.isOffline = true
        write("Typed.", in: model)
        await model.writing.suspend()
        await app.signOutLocally(deleted: DeletedAccount(account: 5, deleteOn: nil, restorable: false))
        XCTAssertEqual(files, [])
    }
}
