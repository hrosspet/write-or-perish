import Foundation

/// The JSON error body the backend uses: `{"error": …}` plus, on some routes,
/// `message`, `code`, `reason`, `details` and route-specific extras
/// (`char_cap`, `missing_chunks`, `supported_models`, …) kept in `extra`.
struct ServerErrorBody: Equatable, Sendable {
    var error: String?
    var message: String?
    var code: String?
    var reason: String?
    var details: String?
    var extra: [String: JSONValue]

    init(error: String? = nil, message: String? = nil, code: String? = nil,
         reason: String? = nil, details: String? = nil, extra: [String: JSONValue] = [:]) {
        self.error = error
        self.message = message
        self.code = code
        self.reason = reason
        self.details = details
        self.extra = extra
    }

    /// Parses a JSON object body; nil when the body is not a JSON object.
    init?(data: Data) {
        guard let object = try? JSONDecoder().decode([String: JSONValue].self, from: data) else { return nil }
        error = object["error"]?.stringValue
        message = object["message"]?.stringValue
        code = object["code"]?.stringValue
        reason = object["reason"]?.stringValue
        details = object["details"]?.stringValue
        extra = object
    }
}

/// Every failure the API client reports (design doc §3 "APIClient").
enum APIError: Error, Equatable, Sendable {
    /// 401: signed out. The app signs out when it sees this. Carries the
    /// account when the server said the sign-in's account is deleted (#777).
    case unauthorized(DeletedAccount? = nil)
    /// 403 with the approval message: a waitlisted user called a gated API
    /// (or, payments on, an account the admin blocked: `notActiveCode`).
    case notApproved(message: String)
    /// 402 `monthly_spend_limit_reached`.
    case spendCap(message: String)
    /// 402 `subscription_required` (#438): payments are on and this account
    /// has no AI replies. The message says why and names no way to buy.
    case subscriptionRequired(message: String)
    /// Any other non-2xx answer. `body` is nil when the body was not JSON
    /// (Flask's HTML 404/403 pages, B §8.9).
    case server(status: Int, body: ServerErrorBody?)
    /// No HTTP answer: offline, timeout, TLS, cancelled.
    case transport(code: Int, description: String)
    /// A 2xx answer that did not decode into the expected type.
    case decoding(String)

    static let notApprovedPrefix = "Your account is not approved"
    /// 403 `code` for an account the admin blocked while payments are on (#697).
    static let notActiveCode = "account_not_active"
    static let spendCapCode = "monthly_spend_limit_reached"
    static let defaultSpendCapMessage =
        "You've reached your monthly usage limit for the free alpha. It resets at the start of next month."
    /// While payments are on (#438) the limit is not the free alpha's. Without
    /// the day the server sent; with it, `SpendCap.paidCapMessage`.
    static let paidSpendCapMessage =
        "You've reached your monthly usage limit. It resets at the start of next month."
    static let subscriptionRequiredCode = "subscription_required"
    /// 402 for an account that was never let in (#438); kept as `.server`.
    static let noSubscriptionCode = "no_subscription"
    /// 402 for an account that has not started its free period (#849, first
    /// letters): only its letter and its first reflection are open until it
    /// starts it; kept as `.server`.
    static let freePeriodNotStartedCode = "free_period_not_started"
    static let defaultSubscriptionMessage =
        "Loore doesn't reply on an account without a subscription. Your writing is saved."

    /// Set from the signed-in user's `payments_enabled` (AppState). Off: every
    /// text is what it was before payments.
    static var paymentsEnabled = false

    /// The spend-cap text when the server sent none. A cap only the first
    /// payment lifts (#438) says so instead of a reset.
    static var spendCapFallbackMessage: String {
        if let message = SpendCap.freePeriodMessage { return message }
        if SpendCap.liftsWithPayment { return SpendCap.untilPaymentMessage }
        return paymentsEnabled ? SpendCap.paidCapMessage() : defaultSpendCapMessage
    }

    /// Maps a non-2xx HTTP answer. Checks `Content-Type` before reading the body.
    static func from(status: Int, contentType: String?, data: Data) -> APIError {
        let isJSON = (contentType ?? "").lowercased().contains("json")
        let body = isJSON ? ServerErrorBody(data: data) : nil
        switch status {
        case 401:
            return .unauthorized(DeletedAccount(body: body))
        case 402 where body?.error == spendCapCode:
            // Which cap it is (#438), before the caller's toast reads it.
            SpendCap.liftsWithPayment = body?.extra["lifts_with_payment"]?.boolValue == true
            if let day = body?.extra["lifts_on"]?.stringValue.flatMap(LooreDate.parse) { SpendCap.liftsOn = day }
            // A free period's ceiling: its sentence is the message (web api.js).
            SpendCap.freePeriodMessage = SpendCap.freePeriodMessage(
                withFounder: body?.extra["lifts_with_founder"]?.boolValue == true, message: body?.message)
            return .spendCap(message: body?.message ?? spendCapFallbackMessage)
        case 402 where body?.error == subscriptionRequiredCode:
            return .subscriptionRequired(message: body?.message ?? defaultSubscriptionMessage)
        case 403:
            if let text = body?.error,
               text.hasPrefix(notApprovedPrefix) || body?.code == notActiveCode {
                return .notApproved(message: text)
            }
            return .server(status: status, body: body)
        default:
            return .server(status: status, body: body)
        }
    }

    static func from(transport error: Error) -> APIError {
        if let apiError = error as? APIError { return apiError }
        let ns = error as NSError
        return .transport(code: ns.code, description: ns.localizedDescription)
    }

    var status: Int? {
        switch self {
        case .unauthorized: return 401
        case .notApproved: return 403
        case .spendCap, .subscriptionRequired: return 402
        case .server(let status, _): return status
        case .transport, .decoding: return nil
        }
    }

    var body: ServerErrorBody? {
        if case .server(_, let body) = self { return body }
        return nil
    }

    /// Server `error` text (or `message`) when there is one.
    var serverMessage: String? {
        switch self {
        case .notApproved(let message), .spendCap(let message), .subscriptionRequired(let message): return message
        case .server(_, let body):
            // The free period's refusal names its state in `error` and says
            // it in `message` (#849).
            if body?.error == Self.freePeriodNotStartedCode { return body?.message ?? body?.error }
            return body?.error ?? body?.message
        default: return nil
        }
    }

    var code: String? { body?.code }
    var reason: String? { body?.reason }

    var isNotFound: Bool { status == 404 }
    /// Loore itself answered, always in JSON (web `answeredByLoore`). Without
    /// an answer, with one from a proxy in front of it (502, 503, 504, a page
    /// instead of JSON) or with one that can't be read, nobody knows whether
    /// the request was carried out.
    var answeredByLoore: Bool {
        switch self {
        case .server(let status, let body): return body != nil && ![502, 503, 504].contains(status)
        case .transport, .decoding: return false
        case .unauthorized, .notApproved, .spendCap, .subscriptionRequired: return true
        }
    }
    var isNoSubscription: Bool { status == 402 && body?.error == Self.noSubscriptionCode }
    var isFreePeriodNotStarted: Bool { status == 402 && body?.error == Self.freePeriodNotStartedCode }
    var isCancelled: Bool {
        if case .transport(let code, _) = self { return code == NSURLErrorCancelled }
        return false
    }
    var isOffline: Bool {
        if case .transport(let code, _) = self {
            return [NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost,
                    NSURLErrorCannotConnectToHost, NSURLErrorCannotFindHost,
                    NSURLErrorTimedOut, NSURLErrorDataNotAllowed].contains(code)
        }
        return false
    }

    /// No answer, or a server that can't answer now: a 5xx without a code of Loore's own, which
    /// would come with its reason.
    var isNotReached: Bool {
        if case .transport = self { return true }
        return code == nil && (status ?? 0) >= 500
    }

    /// Text for a toast or inline error: the server's words, else `fallback`.
    func userMessage(fallback: String) -> String {
        serverMessage ?? fallback
    }
}

extension APIError: LocalizedError {
    var errorDescription: String? {
        switch self {
        case .unauthorized: return "You are signed out."
        case .notApproved(let m), .spendCap(let m), .subscriptionRequired(let m): return m
        case .server(let status, let body): return body?.error ?? body?.message ?? "Server error (\(status))."
        case .transport(_, let d): return d
        case .decoding(let d): return "Unexpected answer from the server (\(d))."
        }
    }
}
