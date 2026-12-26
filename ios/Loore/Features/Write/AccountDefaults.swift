import Foundation

/// The account's Default privacy and Default AI usage, which a new entry starts with.
/// They can change on another device, so the app reads them again when it comes back to
/// the front and when a new entry's form opens (A.254; `AppState.refreshAccountDefaults`;
/// web `utils/accountDefaults.js`).
enum AccountDefaults {
    /// Openings of a new entry's form or of Voice read the account at most once in this
    /// time; a return to the app always does.
    static let readEvery: TimeInterval = 30

    /// Whether it may be read at `now`, having been read at `last`; a clock set back
    /// doesn't hold it up.
    static func isDue(last: Date?, now: Date) -> Bool {
        guard let last else { return true }
        return now < last || now.timeIntervalSince(last) >= readEvery
    }

    /// What an open form shows of the settings nobody has picked in it, now that these are
    /// the account's: these. A form that holds something had `shown` with it, and takes of
    /// these only what is stricter; it never becomes more open by itself.
    static func followed(_ defaults: ChosenSettings, shown: ChosenSettings, isHeld: Bool) -> ChosenSettings {
        isHeld ? defaults.stricter(than: shown).after(shown) : defaults
    }
}

extension NodeFormModel {
    /// The form holds something to send: text, a recording that runs or whose text has
    /// come, an audio file.
    var isHeld: Bool {
        !content.jsTrimmed.isEmpty || isRecording || isRecoveringAudio || streamingSessionId != nil || uploadedFile != nil
    }
}
