import Foundation

/// Choices this phone remembers for the account that made them: the "don't
/// show again" answer of the public-reply question and the Agentic Reply /
/// Auto-generate switches. They stay with that account: when a different
/// account signs in here they are removed, and its forms start from its own
/// defaults. The same account signing in again (after a sign-out or an ended
/// session) finds its choices as it left them. Not included: theme, craft mode,
/// the Voice / Text choice of the home cards, the thinking cue and the recording
/// device key, which say nothing about an account. The web does the same
/// (`utils/deviceChoices.js`).
enum DeviceChoices {
    static let keys = [
        DefaultsKey.publicReplyAck, DefaultsKey.agenticReply, DefaultsKey.autoGenerate,
    ]
    /// The id of the account the choices belong to.
    static let ownerKey = "loore_choices_owner"

    /// Kept by earlier builds and read no more: a new entry's last privacy level
    /// and AI usage. A new entry starts from the account's defaults (Peter,
    /// 2026-12-14; the web's `RETIRED_KEYS`), so what a phone still holds under
    /// these keys is removed at launch (`removeRetired`).
    static let retiredKeys = ["loore_last_privacy_level", "loore_last_ai_usage"]

    private static func clear(_ defaults: UserDefaults) {
        for key in keys { defaults.removeObject(forKey: key) }
        // The people another account's unsent drafts were to be shared with.
        for key in defaults.dictionaryRepresentation().keys where key.hasPrefix(DraftReaders.prefix) {
            defaults.removeObject(forKey: key)
        }
    }

    /// Removes the retired keys; the other choices stay. Called at each launch.
    static func removeRetired(defaults: UserDefaults) {
        for key in retiredKeys { defaults.removeObject(forKey: key) }
    }

    /// `userId` is signed in. Choices of another account are removed. Choices
    /// stored before the owner was recorded are kept: they were made in this
    /// phone's current sign-in.
    static func signedIn(userId: Int, defaults: UserDefaults) {
        if let owner = defaults.object(forKey: ownerKey) as? Int, owner != userId {
            clear(defaults)
        }
        defaults.set(userId, forKey: ownerKey)
    }

    /// The app opened with nobody signed in. Choices whose owner was never
    /// recorded (stored by a build before this) cannot be matched to the next
    /// sign-in, so they are removed.
    static func signedOutAtLaunch(defaults: UserDefaults) {
        if defaults.object(forKey: ownerKey) == nil { clear(defaults) }
    }
}
