import Foundation
import UniformTypeIdentifiers

// What the share extension was handed (A.171): the share sheet's items, each
// with attachments in one or more types. Compiled into the app as well, so
// the unit tests reach it.

enum ShareInputReader {
    /// Safari's page, read by the extension's JavaScript (the property list
    /// Safari attaches after running `LoorePage.js`), when it holds text; else
    /// the first web link among the items: an attached URL, else the first
    /// http(s) link in shared text ("Look at this https://…").
    static func read(_ items: [NSExtensionItem]) async -> ShareInput {
        let providers = items.flatMap { $0.attachments ?? [] }
        // The address the system gives for the shared item (Safari's tab),
        // not the page's word.
        var systemLink: URL?
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
            if let url = await loadURL(provider), let link = webLink(url) {
                systemLink = link
                break
            }
        }
        var pageLink: URL?
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.propertyList.identifier) {
            guard let results = await loadPreprocessingResults(provider) else { continue }
            if let page = page(fromResults: results, systemURL: systemLink) { return .page(page) }
            pageLink = pageLink ?? webLink(string: results["pageURL"])
        }
        if let systemLink { return .link(systemLink) }
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
            if let text = await loadText(provider), let link = link(in: text) { return .link(link) }
        }
        // Some apps put the link in the item's text instead of an attachment.
        for item in items {
            if let text = item.attributedContentText?.string, let link = link(in: text) { return .link(link) }
        }
        // Safari's tab, when its page gave no text and no URL came with it.
        if let pageLink { return .link(pageLink) }
        return .nothing
    }

    /// X's sites: capture.js writes a tweet's address on x.com whichever the tab was on.
    static let xHosts: Set<String> = ["x.com", "twitter.com", "mobile.x.com", "mobile.twitter.com"]

    /// Two hosts of one site: equal without a leading "www.", or both X's.
    static func sameSite(_ a: String?, _ b: String?) -> Bool {
        guard let a = a.map(siteHost), let b = b.map(siteHost), !a.isEmpty, !b.isEmpty else { return false }
        return a == b || (xHosts.contains(a) && xHosts.contains(b))
    }

    private static func siteHost(_ host: String) -> String {
        let lower = host.lowercased()
        return lower.hasPrefix("www.") ? String(lower.dropFirst(4)) : lower
    }

    /// The page in the JavaScript's results (`extension/capture.js`'s
    /// fields), when it has text and a web address.
    ///
    /// Everything in the results is the page's word: the page runs in the same
    /// JavaScript and may have replaced the built-ins the reader uses. So the
    /// page is saved under the address the system gave for the shared item
    /// (`systemURL`; without one, the tab's address the script read from
    /// `location`, which a page cannot replace). The address the reader wrote
    /// (a tweet's x.com address) is taken only on the same site, and the lock
    /// on a tweet's author only on X's.
    static func page(fromResults results: [String: Any], systemURL: URL? = nil) -> SharedPage? {
        guard let content = (results["content"] as? String)?.trimmedOrNil,
              let location = systemURL ?? webLink(string: results["pageURL"]) else { return nil }
        var url = location
        if let claimed = webLink(string: results["url"]), sameSite(claimed.host, location.host) {
            url = claimed
        }
        let onX = url.host.map { xHosts.contains(siteHost($0)) } ?? false
        return SharedPage(url: url,
                          title: (results["title"] as? String)?.trimmedOrNil,
                          content: content,
                          author: (results["author"] as? String)?.trimmedOrNil,
                          postedAt: (results["posted_at"] as? String)?.trimmedOrNil,
                          authorProtected: onX && (results["author_protected"] as? Bool ?? false))
    }

    private static func webLink(string value: Any?) -> URL? {
        guard let text = (value as? String)?.trimmedOrNil else { return nil }
        return URL(string: text).flatMap(webLink)
    }

    private static func loadPreprocessingResults(_ provider: NSItemProvider) async -> [String: Any]? {
        let item = try? await provider.loadItem(forTypeIdentifier: UTType.propertyList.identifier)
        let dictionary = (item as? NSDictionary) as? [String: Any]
        return dictionary?[NSExtensionJavaScriptPreprocessingResultsKey] as? [String: Any]
    }

    /// An http(s) URL with a host; nil for file URLs and anything else.
    static func webLink(_ url: URL) -> URL? {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = url.host, !host.isEmpty else { return nil }
        return url
    }

    /// The first http(s) link in text, without the punctuation that ends a
    /// sentence around it (as the References field reads pasted text).
    static func link(in text: String) -> URL? {
        guard let range = text.range(of: #"https?://[^\s<>"']+"#, options: [.regularExpression, .caseInsensitive])
        else { return nil }
        var found = String(text[range])
        while let last = found.last, ".,;:!?)]}'\"".contains(last) { found.removeLast() }
        return URL(string: found).flatMap(webLink)
    }

    private static func loadURL(_ provider: NSItemProvider) async -> URL? {
        let item = try? await provider.loadItem(forTypeIdentifier: UTType.url.identifier)
        if let url = item as? URL { return url }
        if let url = item as? NSURL { return url as URL }
        if let data = item as? Data { return URL(dataRepresentation: data, relativeTo: nil) }
        if let text = item as? String { return URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)) }
        return nil
    }

    private static func loadText(_ provider: NSItemProvider) async -> String? {
        let item = try? await provider.loadItem(forTypeIdentifier: UTType.plainText.identifier)
        if let text = item as? String { return text }
        if let text = item as? NSAttributedString { return text.string }
        if let data = item as? Data { return String(data: data, encoding: .utf8) }
        if let url = item as? URL { return url.absoluteString }
        return nil
    }
}
