import XCTest
@testable import Loore

/// Choices the phone remembers (the public-reply "don't show again", the reply
/// switches) stay with the account that made them.
@MainActor
final class DeviceChoicesTests: StubbedAppTestCase {
    private func user(id: Int, name: String) throws -> CurrentUser {
        try decode(CurrentUser.self, """
        {"id":\(id),"username":"\(name)","approved":true,"terms_up_to_date":true,"plan":"alpha",
         "default_privacy_level":"private","default_ai_usage":"chat","timezone":"\(TimeZone.current.identifier)"}
        """)
    }

    private func makeChoices() {
        defaults.set("true", forKey: DefaultsKey.publicReplyAck)
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(false, forKey: DefaultsKey.autoGenerate)
    }

    private var choicesLeft: [String] {
        DeviceChoices.keys.filter { defaults.object(forKey: $0) != nil }
    }

    /// A new top-level entry, as the Log's "+" opens it with craft mode on.
    private func newEntryForm() -> NodeFormModel {
        NodeFormModel(config: WriteNewEntrySheet.config(craftMode: true), app: app, defaults: defaults)
    }

    func testADifferentAccountStartsFromItsOwnDefaults() async throws {
        app.didLoad(try user(id: 5, name: "ann"))
        makeChoices()
        defaults.set("light", forKey: DefaultsKey.theme)
        XCTAssertFalse(newEntryForm().useAgenticPrompt)

        await app.signOutLocally()
        app.didLoad(try user(id: 6, name: "ben"))

        XCTAssertEqual(choicesLeft, [])
        let form = newEntryForm()
        XCTAssertTrue(form.useAgenticPrompt)
        XCTAssertTrue(form.useAutoGenerate)
        XCTAssertEqual(form.privacy, .private)
        XCTAssertEqual(form.aiUsage, .chat)
        XCTAssertEqual(defaults.string(forKey: DefaultsKey.theme), "light", "not an account's choice")
    }

    func testTheSameAccountKeepsItsChoicesOverASignOut() async throws {
        app.didLoad(try user(id: 5, name: "ann"))
        makeChoices()

        await app.signOutLocally()
        XCTAssertEqual(choicesLeft, DeviceChoices.keys)
        app.didLoad(try user(id: 5, name: "ann"))

        XCTAssertEqual(choicesLeft, DeviceChoices.keys)
        XCTAssertFalse(newEntryForm().useAgenticPrompt)
    }

    // Choices stored by a build that did not record their owner.

    func testChoicesWithoutARecordedOwnerStayWithTheSignedInAccount() throws {
        makeChoices()
        app.didLoad(try user(id: 5, name: "ann"))
        XCTAssertEqual(choicesLeft, DeviceChoices.keys)
        XCTAssertEqual(defaults.integer(forKey: DeviceChoices.ownerKey), 5)
    }

    func testChoicesWithoutARecordedOwnerAreRemovedWhenTheAppOpensSignedOut() async {
        makeChoices()
        let signedOut = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults)
        await signedOut.start()
        XCTAssertEqual(signedOut.phase, .signedOut)
        XCTAssertEqual(choicesLeft, [])
    }

    func testChoicesWithARecordedOwnerStayWhenTheAppOpensSignedOut() async {
        makeChoices()
        defaults.set(5, forKey: DeviceChoices.ownerKey)
        let signedOut = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults)
        await signedOut.start()
        XCTAssertEqual(choicesLeft, DeviceChoices.keys)
    }

    // A new entry's last privacy level and AI usage are no longer kept (Peter,
    // 2026-12-14: a new entry starts from the account's defaults); what an
    // earlier build left on the phone goes at the next launch, and the other
    // choices stay (the web's `RETIRED_KEYS`).

    private func retire() {
        defaults.set("public", forKey: "loore_last_privacy_level")
        defaults.set("train", forKey: "loore_last_ai_usage")
    }

    private var retiredLeft: [String] {
        DeviceChoices.retiredKeys.filter { defaults.object(forKey: $0) != nil }
    }

    func testTheRetiredValuesAreRemovedAtLaunch() async {
        defaults.set(5, forKey: DeviceChoices.ownerKey)
        makeChoices()
        retire()
        let launched = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults)
        await launched.start()
        XCTAssertEqual(retiredLeft, [])
        XCTAssertEqual(choicesLeft, DeviceChoices.keys)
    }

    func testRemovingTheRetiredValuesLeavesTheOtherChoices() {
        makeChoices()
        retire()
        DeviceChoices.removeRetired(defaults: defaults)
        XCTAssertEqual(retiredLeft, [])
        XCTAssertEqual(choicesLeft, DeviceChoices.keys)
        XCTAssertEqual(DeviceChoices.retiredKeys, ["loore_last_privacy_level", "loore_last_ai_usage"],
                       "the web's names, which earlier builds wrote")
    }
}
