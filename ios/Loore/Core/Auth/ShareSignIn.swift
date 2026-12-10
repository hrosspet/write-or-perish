import Foundation
import os

/// `POST /api/external/share-token`: the share sheet's token, shown only here.
struct ShareTokenAnswer: Decodable, Sendable {
    var token: String
    var expiresAt: Date?

    enum CodingKeys: String, CodingKey {
        case token
        case expiresAt = "expires_at"
    }
}

/// The app's side of the share sheet's sign-in (A.171).
///
/// The share extension cannot use the app's cookies. While the app is signed
/// in, it asks Loore for a token that can only save a reference and keeps it,
/// with the server and the account, where the extension reads it
/// (`ShareKeychain`, a Keychain group the two share). It holds one when the
/// app is signed in and approved, and none otherwise:
/// - after a sign-in, at launch and when the app comes back: `ensure` asks for
///   one when none is held for this account and server, when the extension
///   found it refused (and removed it), or when it ends within a day;
/// - Logout: `end` asks Loore to end it, then forgets it;
/// - a sign-in Loore refused, a deletion, no sign-in at launch: `forget`.
///
/// A sign-out while Loore is still answering a request for a token: `end`
/// and `forget` start a new generation, and the answer of a request from an
/// earlier one is not kept but ended at once (`end` waits for it, so the
/// session can still end it). The server also ends every token a sign-in
/// asked for when that sign-in signs out, whatever the app did with it.
///
/// A build without the share extension (project.yml's include switched off)
/// names no Keychain group, and this does nothing.
@MainActor
final class ShareSignIn {
    static let path = APIPath.shareToken
    /// A token that ends within this is replaced when the app is opened.
    static let renewBefore: TimeInterval = 24 * 60 * 60

    let storage: ShareCredentialStorage
    let enabled: Bool
    /// The request for a token under way, if any (one at a time).
    private var asking: Task<Void, Never>?
    /// Raised by every sign-out (`end`, `forget`): an answer to a request made
    /// before it is not kept.
    private var generation = 0
    private let log = Logger(subsystem: "org.loore.app", category: "share")

    init(storage: ShareCredentialStorage = ShareKeychain(),
         enabled: Bool = ShareKeychain.configuredGroup() != nil) {
        self.storage = storage
        self.enabled = enabled
    }

    /// The origin a credential is kept under ("https://loore.org").
    static func origin(_ environment: AppEnvironment) -> String {
        var text = environment.backendOrigin.absoluteString
        while text.hasSuffix("/") { text.removeLast() }
        return text
    }

    /// Whether the held credential serves `account` on `environment` for at least another day.
    func holdsCurrent(account: Int, environment: AppEnvironment, now: Date = Date()) -> Bool {
        guard let held = storage.load() else { return false }
        return held.account == account && held.server == Self.origin(environment)
            && !held.isExpired(now: now.addingTimeInterval(Self.renewBefore))
    }

    /// Signed in as `account`: make sure the share sheet holds a token for it.
    /// One request at a time; a failure leaves things as they were (the next
    /// launch or return to the app tries again). The answer goes past the
    /// client's events: a refusal here signs nothing out by itself.
    ///
    /// The token is kept only when, once Loore has answered, no sign-out came
    /// in between and `isCurrent` (the app: still signed in as `account` on the
    /// same server) holds; otherwise it is ended at once and nothing is kept.
    func ensure(api: APIClient, account: Int, now: Date = Date(),
                isCurrent: @escaping @MainActor () -> Bool = { true }) async {
        guard enabled, asking == nil,
              !holdsCurrent(account: account, environment: api.environment, now: now) else { return }
        let started = generation
        let task = Task { @MainActor in
            await self.ask(api: api, account: account, generation: started, isCurrent: isCurrent)
        }
        asking = task
        await task.value
        if asking == task { asking = nil }
    }

    private func ask(api: APIClient, account: Int, generation started: Int,
                     isCurrent: @MainActor () -> Bool) async {
        let replaced = storage.load()
        let request = api.urlRequest(for: .json(.post, Self.path, .object([:])))
        let answer: ShareTokenAnswer
        do {
            let (data, response) = try await api.session.data(for: request)
            // A sign-in from before A.171 gets its sign-in id in a new session
            // cookie with this answer: the Keychain copy keeps it, as after
            // any answer that sets a cookie (the client's own path does this).
            if let http = response as? HTTPURLResponse { api.noteSetCookie(http) }
            guard let http = response as? HTTPURLResponse, http.statusCode == 201 else {
                log.info("share token not issued: status \((response as? HTTPURLResponse)?.statusCode ?? -1)")
                return
            }
            answer = try api.decoder.decode(ShareTokenAnswer.self, from: data)
        } catch {
            log.info("share token request failed")
            return
        }
        // Signed out, or another account or server, while Loore answered.
        guard generation == started, isCurrent() else {
            log.info("share token arrived after a sign-out: ended")
            await revoke(answer.token, api: api)
            return
        }
        let credential = ShareCredential(token: answer.token, server: Self.origin(api.environment),
                                         account: account, expiresAt: answer.expiresAt)
        guard storage.save(credential) else {
            log.error("share token could not be stored")
            await revoke(answer.token, api: api)
            return
        }
        // An older token of the same account on this server, replaced now.
        if let replaced, replaced.account == account, replaced.server == credential.server,
           replaced.token != credential.token {
            await revoke(replaced.token, api: api)
        }
    }

    /// Logout: Loore ends the token now (with the session, before it ends),
    /// and it is forgotten here first, so the extension stops using it at once.
    /// A request for a token still under way is waited for: its answer is
    /// ended too, while the session still works.
    func end(api: APIClient) async {
        generation += 1
        if let asking { await asking.value }
        guard let held = storage.load() else { return }
        storage.remove()
        guard held.server == Self.origin(api.environment) else { return }
        await revoke(held.token, api: api)
    }

    /// Forget the token without asking Loore: the sign-in is over already. A
    /// request under way keeps nothing of its answer.
    func forget() {
        generation += 1
        storage.remove()
    }

    private func revoke(_ token: String, api: APIClient) async {
        var request = api.urlRequest(for: .json(.delete, Self.path, .object(["token": .string(token)])))
        request.timeoutInterval = 10
        _ = try? await api.session.data(for: request)
    }
}

/// In-memory `ShareCredentialStorage` for tests and previews.
final class InMemoryShareCredentialStorage: ShareCredentialStorage {
    private(set) var credential: ShareCredential?
    /// False: `save` fails, as the Keychain does without the group's entitlement.
    var accepts = true

    init(_ credential: ShareCredential? = nil) { self.credential = credential }

    func load() -> ShareCredential? { credential }

    @discardableResult
    func save(_ credential: ShareCredential) -> Bool {
        guard accepts else { return false }
        self.credential = credential
        return true
    }

    func remove() { credential = nil }
}
