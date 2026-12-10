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
        var pageLink: URL?
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.propertyList.identifier) {
            guard let results = await loadPreprocessingResults(provider) else { continue }
            if let page = page(fromResults: results) { return .page(page) }
            pageLink = pageLink ?? (results["pageURL"] as? String).flatMap(URL.init(string:)).flatMap(webLink)
        }
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
            if let url = await loadURL(provider), let link = webLink(url) { return .link(link) }
        }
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

    /// The page in the JavaScript's results (`extension/capture.js`'s
    /// fields), when it has a web address and text.
    static func page(fromResults results: [String: Any]) -> SharedPage? {
        guard let content = (results["content"] as? String)?.trimmedOrNil,
              let address = (results["url"] as? String) ?? (results["pageURL"] as? String),
              let url = URL(string: address).flatMap(webLink) else { return nil }
        return SharedPage(url: url,
                          title: (results["title"] as? String)?.trimmedOrNil,
                          content: content,
                          author: (results["author"] as? String)?.trimmedOrNil,
                          postedAt: (results["posted_at"] as? String)?.trimmedOrNil,
                          authorProtected: results["author_protected"] as? Bool ?? false)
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
