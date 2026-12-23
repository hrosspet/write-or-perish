import ActivityKit
import AppIntents
import Foundation

// Compiled into both the app and the LooreLiveActivity extension, as
// VoiceActivity.swift is. A live call and a voice turn never run at once, so
// this is its own activity, with its own buttons.

/// A live call on the lock screen and in the Dynamic Island: the state in a
/// word, and "Mute", "End", and, while another app has the sound, "Continue".
/// No words of the conversation, and no clock (docs/LIVE-CALL.md, "iPhone").
struct CallActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        enum Phase: String, Codable, Hashable {
            case connecting, listening, thinking, speaking, reconnecting, noMicrophone, held, ending
        }

        var phase: Phase
        var muted = false
    }
}

/// What a call's lock-screen button asks for.
enum CallActivityCommand: String, Sendable {
    case mute, end, continue_ = "continue"
}

@available(iOS 18.0, *)
struct MuteCallIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Mute the Call"
    static let isDiscoverable = false

    func perform() async throws -> some IntentResult {
        await CallActivityCommands.run(.mute)
        return .result()
    }
}

@available(iOS 18.0, *)
struct EndCallIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "End the Call"
    static let isDiscoverable = false

    func perform() async throws -> some IntentResult {
        await CallActivityCommands.run(.end)
        return .result()
    }
}

/// The microphone may have to start again, which iOS allows from the
/// background only for this kind of intent.
@available(iOS 18.0, *)
struct ContinueCallIntent: AudioRecordingIntent, LiveActivityIntent {
    static let title: LocalizedStringResource = "Continue the Call"
    static let isDiscoverable = false

    func perform() async throws -> some IntentResult {
        await CallActivityCommands.run(.continue_)
        return .result()
    }
}
