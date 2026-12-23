import Foundation
import Security

// The share sheet's sign-in (A.171). Compiled into the app and into the
// LooreShare extension: the app writes it, the extension reads it.
//
// The extension cannot use the app's cookies. While the app is signed in it
// asks Loore for a token that can only save a reference
// (`POST /api/external/share-token`) and keeps it, with the server that issued
// it, in a Keychain group the two share. Only the app and its extension,
// signed by the same team, can read that group.

/// What the share extension needs to save for the person.
struct ShareCredential: Codable, Equatable, Sendable {
    /// `loore_…`: accepted by `/api/external/clip` and `/api/external/save-link` only.
    var token: String
    /// The backend origin that issued it ("https://loore.org"). The extension
    /// sends the token there and nowhere else.
    var server: String
    /// The account it saves for.
    var account: Int
    /// When Loore stops taking it (30 days after it was made, as an app sign-in).
    var expiresAt: Date?

    var serverURL: URL? {
        guard let url = URL(string: server), let scheme = url.scheme?.lowercased(),
              scheme == "https" || scheme == "http", url.host != nil else { return nil }
        return url
    }

    func isExpired(now: Date = Date()) -> Bool {
        guard let expiresAt else { return false }
        return now >= expiresAt
    }

    static func encode(_ credential: ShareCredential) -> Data? {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .secondsSince1970
        return try? encoder.encode(credential)
    }

    static func decode(_ data: Data) -> ShareCredential? {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .secondsSince1970
        return try? decoder.decode(ShareCredential.self, from: data)
    }
}

/// Where the credential is kept: the shared Keychain group, or a fake in tests.
protocol ShareCredentialStorage: AnyObject {
    func load() -> ShareCredential?
    @discardableResult func save(_ credential: ShareCredential) -> Bool
    func remove()
}

/// One generic-password item in the Keychain group the app and the share
/// extension share, readable after the first unlock and never moved to
/// another device (as the app's own sign-in, `KeychainStore`).
final class ShareKeychain: ShareCredentialStorage {
    static let service = "org.loore.app.share"
    static let itemAccount = "share-credential"
    /// Info.plist key that names the group (`share-extension.yml` sets it).
    static let groupInfoKey = "LooreShareKeychainGroup"

    /// The full group ("TEAMID.org.loore.app.share"), or nil when this build
    /// has no share extension (project.yml's include switched off), or the
    /// build setting did not expand (an unsigned build).
    let accessGroup: String?

    init(accessGroup: String? = ShareKeychain.configuredGroup()) {
        self.accessGroup = accessGroup
    }

    /// This build has Loore in the share sheet: `share-extension.yml`, which
    /// adds the extension, writes the key (whether or not its team prefix
    /// expanded). References' "+" sheet then shows how to share to Loore.
    static func buildHasShareExtension(bundle: Bundle = .main) -> Bool {
        bundle.object(forInfoDictionaryKey: groupInfoKey) != nil
    }

    static func configuredGroup(bundle: Bundle = .main) -> String? {
        guard let value = bundle.object(forInfoDictionaryKey: groupInfoKey) as? String else { return nil }
        return usableGroup(value)
    }

    /// A group name the Keychain can use: it starts with a team id (ten
    /// capital letters or digits) and has no unexpanded `$(…)`. An unsigned
    /// build expands the team prefix to nothing, and then there is no group.
    static func usableGroup(_ value: String) -> String? {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.contains("$("), let dot = trimmed.firstIndex(of: "."),
              trimmed.index(after: dot) < trimmed.endIndex else { return nil }
        let team = trimmed[..<dot]
        guard team.count == 10,
              team.allSatisfy({ ("A"..."Z").contains($0) || ("0"..."9").contains($0) }) else { return nil }
        return trimmed
    }

    private var baseQuery: [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Self.service,
            kSecAttrAccount as String: Self.itemAccount,
        ]
        if let accessGroup { query[kSecAttrAccessGroup as String] = accessGroup }
        return query
    }

    func load() -> ShareCredential? {
        var query = baseQuery
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { return nil }
        return ShareCredential.decode(data)
    }

    /// Writes only into the named group: without one the item would land in
    /// the app's own group, where the extension cannot read it.
    @discardableResult
    func save(_ credential: ShareCredential) -> Bool {
        guard accessGroup != nil, let data = ShareCredential.encode(credential) else { return false }
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let status = SecItemUpdate(baseQuery as CFDictionary, attributes as CFDictionary)
        if status == errSecSuccess { return true }
        guard status == errSecItemNotFound else { return false }
        var add = baseQuery
        add.merge(attributes) { _, new in new }
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }

    func remove() {
        SecItemDelete(baseQuery as CFDictionary)
    }
}
