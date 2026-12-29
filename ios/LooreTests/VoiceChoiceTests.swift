import XCTest
@testable import Loore

// "Loore's voice" on Account: the name of the voice in use, and the way to the
// web page where it is heard and changed (web `/account/voice`). The app has no
// list of its own.

@MainActor
final class VoiceChoiceTests: StubbedAppTestCase {
    private static func offer(current: String?) -> String {
        """
        {"current":\(current.map { "\"\($0)\"" } ?? "null"),"default":"seraphina","voices":[
          {"id":"seraphina","name":"Seraphina","sex":"woman","home":"German","kind":"standard","sample":null,"volume":1},
          {"id":"ada","name":"Ada","sex":"woman","home":"British English","kind":"standard","sample":"/api/voices/ada.mp3?v=abc","volume":1}]}
        """
    }

    private func serve(_ answer: @escaping () -> StubResponse) {
        StubURLProtocol.install { request in
            request.url?.path(percentEncoded: true) == "/api/voices" ? answer() : .json(404, "{}")
        }
    }

    func testTheRowNamesTheChosenVoiceElseTheDefault() async {
        let model = AccountModel(app: app)
        XCTAssertNil(model.voiceName, "no row before the server has answered")
        serve { .json(200, Self.offer(current: nil)) }
        await model.loadVoice()
        XCTAssertEqual(model.voiceName, "Seraphina")
        serve { .json(200, Self.offer(current: "ada")) }
        await model.loadVoice()
        XCTAssertEqual(model.voiceName, "Ada", "chosen on the web page meanwhile")
        serve { .json(200, Self.offer(current: "taken-away")) }
        await model.loadVoice()
        XCTAssertEqual(model.voiceName, "Seraphina", "a voice no longer offered: the default reads")
    }

    func testWithoutAChoiceOnTheServerThereIsNoRow() async {
        let model = AccountModel(app: app)
        serve { .json(200, Self.offer(current: "ada")) }
        await model.loadVoice()
        serve { .json(500, "{}") }
        await model.loadVoice()
        XCTAssertEqual(model.voiceName, "Ada", "no answer changes nothing")
        serve { .json(404, #"{"error":"not found"}"#) }
        await model.loadVoice()
        XCTAssertNil(model.voiceName)
    }

    func testTheRowOpensTheWebPageWithTheAppsSignIn() {
        let router = Router()
        router.selectedTab = .more
        router.open(.account(anchor: nil), environment: .local, commonsAvailable: false)
        router.open(.voiceChoice, environment: .local, commonsAvailable: false)
        XCTAssertEqual(router.presentedWeb?.url, AppEnvironment.local.frontendURL(path: "/account/voice"))
        XCTAssertEqual(router.presentedWeb?.kind, .authenticated)
        XCTAssertEqual(router.presentedWeb?.title, "Loore's voice")
        XCTAssertEqual(router.path(for: .more), [.account(anchor: nil)], "Account stays underneath")
        XCTAssertEqual(AppRoute.parse("/account/voice", environment: .local), .voiceChoice, "a link to it too")
    }
}
