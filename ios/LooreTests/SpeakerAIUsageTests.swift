import XCTest
@testable import Loore

// The speaker icon follows the server's speech rule (`speech_allowed`): no new
// speech where the row's AI usage or the account's Default AI usage is None, model
// replies included. Speech or a recording already stored plays (Peter, 2026-12-14:
// "account ai usage None means no AI requests go out. Already created AI content
// should be able to be viewed / heard").

final class SpeakerAIUsageTests: XCTestCase {
    func testSpeechIsOffWhereAIMayNotRead() {
        // Any node, a model's reply included: the server no longer exempts replies.
        XCTAssertTrue(SpeakerButton.speechOff(target: .node(1), aiUsage: .off))
        XCTAssertTrue(SpeakerButton.speechOff(target: .node(1), aiUsage: .unknown("odd")))
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(1), aiUsage: .chat))
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(1), aiUsage: .train))
        // Profile versions follow their own AI usage when the server sends it.
        XCTAssertTrue(SpeakerButton.speechOff(target: .profile(2), aiUsage: .off))
        XCTAssertFalse(SpeakerButton.speechOff(target: .profile(2), aiUsage: .chat))
        XCTAssertFalse(SpeakerButton.speechOff(target: .profile(2), aiUsage: nil))
        // Saved references have no AI usage of their own: a row's value plays no part.
        XCTAssertFalse(SpeakerButton.speechOff(target: .item(3), aiUsage: .off))
    }

    func testTheAccountsAIUsageDecidesForEveryTarget() {
        // The account's Default AI usage; nil (not known) leaves it to the server.
        XCTAssertTrue(SpeakerButton.speechOff(target: .item(3), aiUsage: nil, accountAIUsage: .off))
        XCTAssertFalse(SpeakerButton.speechOff(target: .item(3), aiUsage: nil, accountAIUsage: .chat))
        XCTAssertFalse(SpeakerButton.speechOff(target: .item(3), aiUsage: nil, accountAIUsage: .train))
        XCTAssertFalse(SpeakerButton.speechOff(target: .item(3), aiUsage: nil, accountAIUsage: nil))
        // An account set to None makes no new speech of a Chat entry or profile either.
        XCTAssertTrue(SpeakerButton.speechOff(target: .node(1), aiUsage: .chat, accountAIUsage: .off))
        XCTAssertTrue(SpeakerButton.speechOff(target: .profile(2), aiUsage: .chat, accountAIUsage: .off))
        XCTAssertTrue(SpeakerButton.speechOff(target: .node(1), aiUsage: .off, accountAIUsage: .chat))
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(1), aiUsage: .chat, accountAIUsage: .chat))
    }

    func testStoredSpeechAndRecordingsPlay() {
        // Playing a stored file sends nothing to a provider.
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(1), aiUsage: .off, hasTTS: true))
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(1), aiUsage: .off, hasRecording: true))
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(1), aiUsage: .chat, accountAIUsage: .off, hasTTS: true))
        XCTAssertFalse(SpeakerButton.speechOff(target: .profile(2), aiUsage: .off, accountAIUsage: .off, hasTTS: true))
        XCTAssertFalse(SpeakerButton.speechOff(target: .item(3), aiUsage: nil, accountAIUsage: .off, hasTTS: true))
    }

    func testNewSpeechIsRefusedBeforeItIsAskedFor() {
        // The entry's own setting first, in the server's words.
        XCTAssertEqual(ListenFailure.newSpeechRefusal(.node(1), aiUsage: .off, accountAIUsage: .chat),
                       ListenFailure.rowRefusedMessage)
        XCTAssertEqual(ListenFailure.newSpeechRefusal(.profile(2), aiUsage: .off, accountAIUsage: .off),
                       ListenFailure.rowRefusedMessage)
        XCTAssertEqual(ListenFailure.newSpeechRefusal(.node(1), aiUsage: .chat, accountAIUsage: .off),
                       ListenFailure.accountRefusedMessage)
        XCTAssertEqual(ListenFailure.newSpeechRefusal(.item(3), aiUsage: .off, accountAIUsage: .off),
                       ListenFailure.accountRefusedMessage)
        XCTAssertNil(ListenFailure.newSpeechRefusal(.item(3), aiUsage: nil, accountAIUsage: .chat))
        XCTAssertNil(ListenFailure.newSpeechRefusal(.item(3), aiUsage: nil, accountAIUsage: nil))
        XCTAssertNil(ListenFailure.newSpeechRefusal(.node(1), aiUsage: .train, accountAIUsage: .train))
        XCTAssertNil(ListenFailure.newSpeechRefusal(.node(1), aiUsage: nil, accountAIUsage: nil))
        // The server's words (backend/utils/privacy.py SPEECH_REFUSED_ACCOUNT_MESSAGE
        // and SPEECH_REFUSED_MESSAGE).
        XCTAssertEqual(ListenFailure.accountRefusedMessage,
                       "Your Default AI usage is set to None, so no speech can be generated. "
                       + "You can change it in Account settings.")
        XCTAssertEqual(ListenFailure.referenceRefusedMessage, ListenFailure.accountRefusedMessage)
        XCTAssertEqual(ListenFailure.rowRefusedMessage,
                       "AI usage is set to none here, so no speech can be generated.")
    }

    func testARefusalTheAppCouldNotForeseeShowsTheServersWords() {
        let refused = APIError.server(status: 403, body: ServerErrorBody(error: ListenFailure.rowRefusedMessage))
        XCTAssertEqual(ListenFailure.refusalWords(refused), ListenFailure.rowRefusedMessage)
        XCTAssertNil(ListenFailure.refusalWords(APIError.server(status: 500, body: ServerErrorBody(error: "x"))))
        XCTAssertNil(ListenFailure.refusalWords(APIError.transport(code: -1, description: "offline")))
    }

    func testDownloadIsOffOnlyWhereNothingIsStored() {
        XCTAssertTrue(DownloadAudioButton.downloadOff(aiUsage: .off, hasTTS: false, hasRecording: false))
        XCTAssertFalse(DownloadAudioButton.downloadOff(aiUsage: .off, hasTTS: true, hasRecording: false))
        XCTAssertFalse(DownloadAudioButton.downloadOff(aiUsage: .off, hasTTS: false, hasRecording: true))
        XCTAssertFalse(DownloadAudioButton.downloadOff(aiUsage: .chat, hasTTS: false, hasRecording: false))
    }

    func testLLMReplyNodeDecodesItsAIUsageForTheSpeaker() throws {
        let node = try decode(NodeDetail.self, #"""
        {"id":101,"content":"A reply","node_type":"llm","llm_model":"gpt-6-luna","ai_usage":"none",
         "privacy_level":"private","user_id":9,"username":"gpt-6-luna","ancestors":[],"children":[],
         "has_tts":true,"has_original_audio":false}
        """#)
        XCTAssertEqual(node.aiUsage, .off)
        XCTAssertTrue(node.hasTTS)
        XCTAssertTrue(SpeakerButton.speechOff(target: .node(node.id), aiUsage: node.aiUsage))
        XCTAssertFalse(SpeakerButton.speechOff(target: .node(node.id), aiUsage: node.aiUsage,
                                               hasTTS: node.hasTTS, hasRecording: node.hasOriginalAudio))
    }

    func testLatestProfileReadsAnOptionalAIUsage() throws {
        let with = try decode(LatestProfile.self, #"{"id":5,"content":"p","has_tts":false,"ai_usage":"none"}"#)
        XCTAssertEqual(with.aiUsage, .off)
        let without = try decode(LatestProfile.self, #"{"id":5,"content":"p","has_tts":false}"#)
        XCTAssertNil(without.aiUsage)
    }
}
