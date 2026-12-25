import Foundation

/// The `send_key` a writing form sends with a new entry (#1008, web `utils/sendKey.js`,
/// `docs/SEND-ONCE.md`). On a weak connection an entry can be saved while its answer is lost.
/// The form still holds the text; Send pressed again has the same key, and the server answers
/// with the entry that is there.
///
/// The key is made at the first press of Send. The form keeps it (one that opens with the draft
/// takes the draft's key), and the phone keeps a copy per place, as for drafts (one for new
/// entries, one per entry replied to), because the draft comes back too when the app was ended
/// and is opened again. The copy goes with the draft: it
/// is forgotten once the entry is saved, when the person empties the box or discards the draft,
/// and when a form opens and the server has no draft. What they write then is new, also with
/// the same words.
enum SendKeys {
    /// The key for a press of Send under `parentId` (nil: a new entry): the form's own, else the
    /// phone's copy, else a new one. The phone has it before the entry leaves.
    static func key(parentId: Int?, own: String?, defaults: UserDefaults) -> String {
        let name = name(parentId)
        let copy = defaults.string(forKey: name)
        let key = own ?? copy ?? UUID().uuidString.lowercased()
        if key != copy { defaults.set(key, forKey: name) }
        return key
    }

    /// The phone's copy, if there is one.
    static func copy(parentId: Int?, defaults: UserDefaults) -> String? {
        defaults.string(forKey: name(parentId))
    }

    /// Forgets the phone's copy.
    static func forget(parentId: Int?, defaults: UserDefaults) {
        defaults.removeObject(forKey: name(parentId))
    }

    static func name(_ parentId: Int?) -> String { "loore_send_key:" + (parentId.map(String.init) ?? "new") }
}

/// Who a new entry's draft is to be shared with ("Circles" in the form): kept on the phone per place,
/// like the draft's key, and gone with it (web `utils/draftReaders.js`). A form that opens with the
/// draft takes both: with the text alone it would show "Only me", and Send would save the text a
/// second time instead of finding the entry the first press shared. Only for the account that chose.
struct DraftReaders: Codable, Equatable {
    var user: Int
    var circleIds: [Int]
    var namesText: String
    var threadOnly: Bool
    var sharePath: Bool
    /// Only when it was chosen by hand: another AI usage would be another entry for the same people.
    var aiUsage: String?

    static let prefix = "loore_draft_readers:"
    static func name(_ parentId: Int?) -> String { prefix + (parentId.map(String.init) ?? "new") }

    static func copy(parentId: Int?, user: Int?, defaults: UserDefaults) -> DraftReaders? {
        guard let data = defaults.data(forKey: name(parentId)),
              let kept = try? JSONDecoder().decode(DraftReaders.self, from: data) else { return nil }
        if kept.user == user { return kept }
        keep(nil, parentId: parentId, defaults: defaults)
        return nil
    }

    /// nil forgets.
    static func keep(_ readers: DraftReaders?, parentId: Int?, defaults: UserDefaults) {
        if let data = readers.flatMap({ try? JSONEncoder().encode($0) }) {
            defaults.set(data, forKey: name(parentId))
        } else {
            defaults.removeObject(forKey: name(parentId))
        }
    }
}

/// The automatic reply to a new entry, where the app itself asks for it once the entry is saved:
/// once for each press of Send (web `utils/askOnce.js`). Two forms can get the entry of the same
/// press (the page left and opened again while Send is under way, Send again), and the second one
/// gets the first one's request. The key alone doesn't say it: a changed text has the same key and
/// is an entry of its own. A request that failed, or that didn't come to be, can be made again.
@MainActor
enum ReplyOnce {
    private static var asked: [String: Task<Int?, Error>] = [:]

    static func ask(_ sendKey: String?, under entry: Int,
                    _ ask: @escaping @MainActor () async throws -> Int?) async throws -> Int? {
        guard let sendKey else { return try await ask() }
        let press = "\(sendKey) \(entry)"
        let request = asked[press] ?? Task { try await ask() }
        asked[press] = request
        do {
            let reply = try await request.value
            if reply == nil { asked[press] = nil }
            return reply
        } catch {
            asked[press] = nil
            throw error
        }
    }
}
