import Foundation
import UniformTypeIdentifiers

// What the share extension was handed (A.171): the share sheet's items, each
// with attachments in one or more types. Compiled into the app as well, so
// the unit tests reach it.

enum ShareInputReader {
    /// The first web link among the items: an attached URL, else the first
    /// http(s) link in shared text ("Look at this https://…").
    static func read(_ items: [NSExtensionItem]) async -> ShareInput {
        let providers = items.flatMap { $0.attachments ?? [] }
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
        return .nothing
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
