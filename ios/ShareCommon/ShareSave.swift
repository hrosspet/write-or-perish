import Foundation

// What the share extension sends and what it says afterwards (A.171).
// Compiled into the app as well, so the unit tests reach it.

/// A page as Safari showed it, read by the extension's JavaScript
/// (`LoorePage.js`: the Chrome clipper's reader, `extension/capture.js`).
struct SharedPage: Equatable, Sendable {
    var url: URL
    var title: String?
    /// Markdown of the readable part, as the person saw it (signed in, past a paywall).
    var content: String
    var author: String?
    var postedAt: String?
    /// A lock seen next to a tweet's author (only ever true; absent is unknown).
    var authorProtected: Bool = false
}

/// What the person shared.
enum ShareInput: Equatable, Sendable {
    /// From Safari: the page itself (its link is the fallback).
    case page(SharedPage)
    /// A link from any app (or found in shared text).
    case link(URL)
    /// Nothing with a web link in it.
    case nothing

    var link: URL? {
        switch self {
        case .page(let page): return page.url
        case .link(let url): return url
        case .nothing: return nil
        }
    }
}

enum ShareSave {
    static let clipPath = "/api/external/clip"
    static let saveLinkPath = "/api/external/save-link"
    /// The server reads a link within about 20 seconds; the request waits a little longer.
    static let timeout: TimeInterval = 45

    /// `POST /api/external/clip` for Safari's page (the text as the person saw
    /// it, as the Chrome clipper sends it), `POST /api/external/save-link` for a
    /// link; nil when there is nothing to send or the credential names no
    /// usable server.
    static func request(for input: ShareInput, credential: ShareCredential) -> URLRequest? {
        guard let server = credential.serverURL else { return nil }
        let path: String
        let body: [String: Any]
        switch input {
        case .page(let page):
            path = clipPath
            var fields: [String: Any] = ["url": page.url.absoluteString, "content": page.content]
            if let title = page.title?.trimmedOrNil { fields["title"] = title }
            if let author = page.author?.trimmedOrNil { fields["author"] = author }
            if let posted = page.postedAt?.trimmedOrNil { fields["posted_at"] = posted }
            if page.authorProtected { fields["author_protected"] = true }
            body = fields
        case .link(let url):
            path = saveLinkPath
            body = ["url": url.absoluteString]
        case .nothing:
            return nil
        }
        guard let url = URL(string: path, relativeTo: server)?.absoluteURL,
              let data = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = data
        request.timeoutInterval = timeout
        request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        request.httpShouldHandleCookies = false
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("Bearer \(credential.token)", forHTTPHeaderField: "Authorization")
        request.setValue(TimeZone.current.identifier, forHTTPHeaderField: "X-Timezone")
        return request
    }

    /// A URL session for the extension: no cookies, no cache, nothing on disk.
    static func makeSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieAcceptPolicy = .never
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        config.timeoutIntervalForRequest = timeout
        config.timeoutIntervalForResource = timeout + 15
        return URLSession(configuration: config)
    }
}

/// The save routes' answer as a token gets it (no id, no title, no reference).
struct ShareSaveAnswer: Decodable, Equatable {
    var created: Bool?
    var updated: Bool?
    var source: String?
    var textMissing: Bool?
    var error: String?
    var message: String?
    var code: String?

    enum CodingKeys: String, CodingKey {
        case created, updated, source, error, message, code
        case textMissing = "text_missing"
    }

    init(created: Bool? = nil, updated: Bool? = nil, source: String? = nil, textMissing: Bool? = nil,
         error: String? = nil, message: String? = nil, code: String? = nil) {
        self.created = created
        self.updated = updated
        self.source = source
        self.textMissing = textMissing
        self.error = error
        self.message = message
        self.code = code
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        created = try? c.decodeIfPresent(Bool.self, forKey: .created)
        updated = try? c.decodeIfPresent(Bool.self, forKey: .updated)
        source = try? c.decodeIfPresent(String.self, forKey: .source)
        textMissing = try? c.decodeIfPresent(Bool.self, forKey: .textMissing)
        error = try? c.decodeIfPresent(String.self, forKey: .error)
        message = try? c.decodeIfPresent(String.self, forKey: .message)
        code = try? c.decodeIfPresent(String.self, forKey: .code)
    }

    static func parse(_ data: Data) -> ShareSaveAnswer? {
        try? JSONDecoder().decode(ShareSaveAnswer.self, from: data)
    }
}

/// How a share ended, and the one sentence the sheet says.
enum ShareOutcome: Equatable, Sendable {
    case saved(textMissing: Bool, tweet: Bool)
    case alreadySaved(textFilledIn: Bool, textMissing: Bool, tweet: Bool)
    /// No credential, or Loore refused it (signed out, ended, account not active).
    case signedOut
    /// Payments on and no subscription: the account's state, said on the app.
    case noSubscription
    /// Loore refused the link or a limit was reached: its own words.
    case refused(String)
    case unreachable
    case failed
    case nothingToSave

    static let tweetSources: Set<String> = ["twitter_bookmark", "twitter_like", "community_archive", "read_pick"]
    /// Loore's answer to a token while the account has External references
    /// off (A.177, backend api_tokens.REFERENCES_OFF_CODE / _MESSAGE).
    static let externalReferencesOffCode = "external_references_off"
    static let externalReferencesOffSentence =
        "External references are switched off in your Loore account. Turn them on in Account to save pages."

    var isSaved: Bool {
        switch self {
        case .saved, .alreadySaved: return true
        default: return false
        }
    }

    /// The person can do something about it in the app.
    var offersOpenLoore: Bool {
        switch self {
        case .signedOut, .noSubscription: return true
        default: return false
        }
    }

    /// The sheet's headline.
    var headline: String {
        switch self {
        case .saved: return "Saved to References"
        case .alreadySaved: return "Already in your References"
        default: return "Not saved"
        }
    }

    /// The sentence under it; nil when the headline says it all.
    var sentence: String? {
        switch self {
        case .saved(let textMissing, let tweet):
            return textMissing ? Self.couldNotRead(tweet: tweet) : nil
        case .alreadySaved(let filledIn, let textMissing, let tweet):
            if textMissing { return Self.couldNotRead(tweet: tweet) }
            return filledIn ? "The text is in now." : nil
        case .signedOut:
            return "Loore on this iPhone isn't signed in for sharing. Open Loore, sign in if it asks, then share again."
        case .noSubscription:
            return "Loore can't save this while the account has no subscription. Open Loore to see why."
        case .refused(let words):
            return words
        case .unreachable:
            return "Loore could not be reached. Check the connection and share again."
        case .failed:
            return "Loore could not save this just now. Share again in a moment."
        case .nothingToSave:
            return "There is no web link in what you shared. Loore saves pages and links."
        }
    }

    static func couldNotRead(tweet: Bool) -> String {
        "Loore could not read this \(tweet ? "tweet" : "page"), so it kept the link. Open it in References to paste the text."
    }

    /// The outcome of an HTTP answer.
    static func of(status: Int, body: Data) -> ShareOutcome {
        let answer = ShareSaveAnswer.parse(body)
        switch status {
        case 200..<300:
            let tweet = tweetSources.contains(answer?.source ?? "")
            let textMissing = answer?.textMissing ?? false
            if answer?.created == false {
                return .alreadySaved(textFilledIn: answer?.updated ?? false, textMissing: textMissing, tweet: tweet)
            }
            return .saved(textMissing: textMissing, tweet: tweet)
        case 403 where answer?.code == externalReferencesOffCode:
            // The account has External references off (A.177): Loore's own
            // sentence, and the token is kept, so turning them on is enough.
            return .refused(sentence(from: answer?.error) ?? externalReferencesOffSentence)
        case 401, 403:
            return .signedOut
        case 402:
            return .noSubscription
        case 400, 413, 429, 503:
            if let words = sentence(from: answer?.error) { return .refused(words) }
            return status == 503 ? .failed : .refused("Loore could not save this link.")
        default:
            return .failed
        }
    }

    /// The outcome of a request that got no answer.
    static func of(error: Error) -> ShareOutcome {
        let code = (error as? URLError)?.code
        switch code {
        case .notConnectedToInternet?, .networkConnectionLost?, .timedOut?, .cannotFindHost?,
             .cannotConnectToHost?, .dnsLookupFailed?, .internationalRoamingOff?, .dataNotAllowed?,
             .secureConnectionFailed?:
            return .unreachable
        default:
            return .failed
        }
    }

    /// The server's own words as a sentence (codes like "invalid_token" are not words).
    static func sentence(from text: String?) -> String? {
        guard let text = text?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty,
              text.contains(" ") else { return nil }
        return text.last.map { ".!?".contains($0) } == true ? text : text + "."
    }
}

extension String {
    /// Trimmed, or nil when nothing is left.
    var trimmedOrNil: String? {
        let trimmed = trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}
