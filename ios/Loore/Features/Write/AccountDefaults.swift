import Foundation

/// The account's Default privacy and Default AI usage, which a new entry starts with, can
/// change on another device. So the app reads them again when it comes back to the front
/// and when a new entry's form opens (A.254; `AppState.refreshAccountDefaults`; web
/// `utils/accountDefaults.js`).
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
}
