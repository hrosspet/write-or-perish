import Foundation

/// One share, from the share sheet's items to the outcome the sheet shows
/// (A.171). Compiled into the app as well, so the unit tests reach it.
@MainActor
final class ShareSender {
    let storage: ShareCredentialStorage
    let session: URLSession

    init(storage: ShareCredentialStorage, session: URLSession = ShareSave.makeSession()) {
        self.storage = storage
        self.session = session
    }

    /// The credential the app left, when it can still be used.
    func usableCredential(now: Date = Date()) -> ShareCredential? {
        guard let credential = storage.load() else { return nil }
        guard credential.serverURL != nil, !credential.isExpired(now: now) else {
            // Ended: the app asks for a new one when it is opened.
            storage.remove()
            return nil
        }
        return credential
    }

    func save(_ items: [NSExtensionItem]) async -> ShareOutcome {
        guard let credential = usableCredential() else { return .signedOut }
        let input = await ShareInputReader.read(items)
        return await save(input, with: credential)
    }

    func save(_ input: ShareInput, with credential: ShareCredential) async -> ShareOutcome {
        guard input != .nothing else { return .nothingToSave }
        return await send(input, credential)
    }

    private func send(_ input: ShareInput, _ credential: ShareCredential) async -> ShareOutcome {
        guard let request = ShareSave.request(for: input, credential: credential) else { return .failed }
        let outcome: ShareOutcome
        do {
            let (data, response) = try await session.data(for: request)
            outcome = ShareOutcome.of(status: (response as? HTTPURLResponse)?.statusCode ?? 0, body: data)
        } catch {
            return ShareOutcome.of(error: error)
        }
        if outcome == .signedOut {
            // Loore no longer takes it: removed, so the app asks for a new one
            // the next time it is opened.
            storage.remove()
        }
        return outcome
    }
}
