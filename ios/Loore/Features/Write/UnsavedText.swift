import Foundation

/// A text the person wrote that hasn't reached Loore, as it waits on the phone (docs/DRAFTS.md).
struct UnsavedText: Codable, Equatable {
    var account: Int
    /// An account's number is somebody else's on another server.
    var server: String
    var nodeId: Int?
    var parentId: Int?
    var text: String
    var privacy: String?
    var aiUsage: String?
    var clearsUnchosen: Bool
    var base: String?
    var sessionId: String?
    var key: String
    var revision: Int
    var version: String?
    var savedId: Int?
    var changedAt: Date
    var isRefused: Bool
    /// Its account is deleted: when nothing can bring it back any more (#777).
    var removedAt: Date?
    /// A new entry: what it was written under (`Writing.under`).
    var underPrivacy: String?
    var underAIUsage: String?
}

/// What a new entry's text was written under on this phone, by the version of its draft: the two
/// settings and no text (A.254, docs/DRAFTS.md).
struct WrittenUnder: Codable, Equatable {
    var version: String?
    var privacy: String?
    var aiUsage: String?

    init(version: String?, _ under: ChosenSettings) {
        (self.version, privacy, aiUsage) = (version, under.privacy?.rawString, under.aiUsage?.rawString)
    }

    /// Without what this version of the app doesn't know.
    var under: ChosenSettings {
        var its = ChosenSettings(privacy: privacy.map(PrivacyLevel.init(rawString:)), aiUsage: aiUsage.map(AIUsage.init(rawString:)))
        if case .unknown = its.privacy { its.privacy = nil }
        if case .unknown = its.aiUsage { its.aiUsage = nil }
        return its
    }
}

/// One file for each, with the protection of recorded audio that waits (`ChunkUploader`): it can be
/// read once the phone was unlocked after a start, and is in no backup. And one for each account,
/// with what its texts for a new entry were written under.
struct UnsavedTextFiles {
    let folder: URL

    static var defaultFolder: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("UnsavedTexts", isDirectory: true)
    }

    init(_ folder: URL) {
        self.folder = folder
        try? FileManager.default.createDirectory(
            at: folder, withIntermediateDirectories: true,
            attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        // At every start, so for a folder that is there already too.
        PrivateFiles.keepOutOfBackups(folder)
    }

    func write(_ text: UnsavedText) {
        guard let data = try? JSONEncoder().encode(text) else { return }
        try? data.write(to: file(text.key), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    func remove(_ key: String) { try? FileManager.default.removeItem(at: file(key)) }

    /// Those that can be read now. Others stay as they are.
    func all() -> [UnsavedText] {
        files().compactMap { file in
            (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(UnsavedText.self, from: $0) }
        }
    }

    private struct Notes: Codable {
        var server: String
        var notes: [WrittenUnder]
        /// As for a text.
        var removedAt: Date?
    }

    /// Those of the account that is signed in: it isn't deleted (any more). One that can't be read is
    /// none: such a text opens as one from elsewhere does.
    func notes(of account: Int, at server: String) -> [WrittenUnder] {
        guard let kept = notes(in: file(notesName(account))), kept.server == server else { return [] }
        if kept.removedAt != nil { write(kept.notes, of: account, at: server) }
        return kept.notes
    }

    private func notes(in file: URL) -> Notes? {
        (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(Notes.self, from: $0) }
    }

    func write(_ notes: [WrittenUnder], of account: Int, at server: String) {
        if notes.isEmpty { removeNotes(of: account) } else { write(Notes(server: server, notes: notes), account) }
    }

    private func write(_ notes: Notes, _ account: Int) {
        guard let data = try? JSONEncoder().encode(notes) else { return }
        try? data.write(to: file(notesName(account)), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// `account` is deleted: its notes go when its texts do.
    func endNotes(of account: Int, at end: Date) {
        guard var kept = notes(in: file(notesName(account))) else { return }
        kept.removedAt = end
        write(kept, account)
    }

    /// Never those of the account that is `signedIn`.
    func removeEndedNotes(except signedIn: Int?, now: Date) {
        let theirs = signedIn.map { file(notesName($0)).lastPathComponent }
        for file in files() where file.lastPathComponent.hasPrefix(Self.notesName) && file.lastPathComponent != theirs {
            if let end = notes(in: file)?.removedAt, end <= now { try? FileManager.default.removeItem(at: file) }
        }
    }

    func removeNotes(of account: Int) { remove(notesName(account)) }

    private static let notesName = "written-under-"
    private func notesName(_ account: Int) -> String { Self.notesName + "\(account)" }

    func removeAll() { files().forEach { try? FileManager.default.removeItem(at: $0) } }

    private func files() -> [URL] {
        (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
    }

    private func file(_ key: String) -> URL { folder.appendingPathComponent(key + ".json") }
}
