import Foundation

/// What a live call needs of the API client beyond `data(for:)`, which throws
/// away an `entry_id` the server names on a 402/403 (`APIError.spendCap`, …
/// drop everything but the message): a refused turn may still have kept the
/// words, and the call has to know which entry. Raises the same events the
/// rest of the app does (sign-out, the spend-cap banner, …).
extension APIClient {
    func answer(for request: APIRequest) async throws -> (Data, HTTPURLResponse) {
        let urlRequest = urlRequest(for: request)
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch {
            throw APIError.from(transport: error)
        }
        guard let http = response as? HTTPURLResponse else {
            throw APIError.transport(code: -1, description: "Not an HTTP response")
        }
        noteSetCookie(http)
        if !(200..<300).contains(http.statusCode) {
            raiseEvent(APIError.from(status: http.statusCode, contentType: http.value(forHTTPHeaderField: "Content-Type"),
                                     data: data))
        }
        return (data, http)
    }

    /// The same events `data(for:)` raises, without throwing.
    private func raiseEvent(_ error: APIError) {
        switch error {
        case .unauthorized(let deleted): emitEvent(.unauthorized(deleted))
        case .spendCap(let message): emitEvent(.spendCapped(message: message))
        case .subscriptionRequired(let message): emitEvent(.subscriptionRequired(message: message))
        case .notApproved: emitEvent(.notApproved)
        case _ where error.isNoSubscription: emitEvent(.notLetIn)
        case _ where error.isFreePeriodNotStarted: emitEvent(.freePeriodNotStarted)
        default: break
        }
    }
}
