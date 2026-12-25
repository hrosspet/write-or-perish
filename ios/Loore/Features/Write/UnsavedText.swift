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
}

/// One file for each, with the protection of recorded audio that waits (`ChunkUploader`): it can be
/// read once the phone was unlocked after a start, and is in no backup.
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
        var folder = folder
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? folder.setResourceValues(values)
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

    func removeAll() { files().forEach { try? FileManager.default.removeItem(at: $0) } }

    private func files() -> [URL] {
        (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
    }

    private func file(_ key: String) -> URL { folder.appendingPathComponent(key + ".json") }
}
